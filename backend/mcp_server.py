"""The agent's tools as an MCP server, so a manager can ask Claude Desktop / Claude Code / Cursor things like
"what's overdue on my team?" or "what does BMS mean here?".

Mounted by main.py at /mcp (streamable HTTP). Every request must carry `Authorization: Bearer mos_ext_...`, the same
per-user token the Chrome extension uses (web app -> Connect extension). The token resolves to a user; that user's
company scopes every tool and their role limits what they see. No tool takes a company id.

Design notes
- Stateless HTTP: each request is its own transport, so the user resolved for *this* request is the one the tool
  sees (a contextvar set by the ASGI auth wrapper). A stateful session would keep the first request's context.
- The session manager runs once per instance, so `gateway.run()` builds a fresh server each time the app starts.
- The read tools are the plain functions in agent/tools.py (also behind the LangGraph agent); this module only adds
  identity, scoping, name resolution and the one write, `propose_task`, which can only create a *pending* task.
"""
import asyncio
import contextlib
import functools
import json
import logging
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Annotated

from fastapi import HTTPException
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import Field, StringConstraints
from starlette.responses import JSONResponse
from starlette.routing import Route

import access
import analytics
import telemetry
from agent import deterministic as det
from agent import tools
from agent.llm import describe_exc, scrub_secrets
from agent.memory import get_store
from firebase_config import db
from routes.extension import STAFF, resolve_extension_token
from routes.meetings import _company_team

log = logging.getLogger(__name__)

SERVER_NAME = "cognition-agent"
MAX_OVERDUE = 50
UNASSIGNED = "unassigned"

_user: ContextVar[dict | None] = ContextVar("mcp_user", default=None)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Term = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
Terms = Annotated[list[Term], Field(min_length=1, max_length=10, description="1 to 10 items")]
Names = Annotated[list[Name], Field(min_length=1, max_length=10, description="1 to 10 full or first names")]


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _current_user() -> dict:
    user = _user.get()
    if not user:
        raise ToolError("Not authenticated")
    return user


async def _roster(company_id: str) -> list[dict]:
    return await asyncio.to_thread(_company_team, company_id)


def _member(name: str, roster: list[dict]) -> dict:
    member = det.resolve_owner(name, roster)
    if not member:
        raise ToolError(f"No unique team member matches {name!r}. Use a full name as it appears on the team.")
    return member


def _tool(fn):
    """Run a tool inside a trace span and turn every failure into a short, secret-free MCP tool error."""
    @functools.wraps(fn)
    async def wrapper(**kwargs):
        try:
            with telemetry.tool_span(f"mcp.{fn.__name__}", args=kwargs) as span:
                span.set_attribute("cognition.company_id", _current_user()["companyId"])   # the company, never the person's email
                result = await fn(**kwargs)
                span.set_attribute("cognition.tool.result_chars", len(result))
                return result
        except ToolError:
            raise
        except Exception as exc:
            # The detail (scrubbed) goes to the log only; the client gets a generic message
            cause = exc.__cause__ or exc
            log.error("MCP tool %s failed: %s", fn.__name__, scrub_secrets(f"{type(cause).__name__}: {cause}")[:500])
            raise ToolError(f"{fn.__name__} failed. Try again, and if it keeps failing tell the administrator.") from None
    return wrapper


# ── Tools ──────────────────────────────────────────────────────────────────────

async def lookup_company_knowledge(terms: Terms) -> str:
    user = _current_user()
    return await tools.lookup_company_knowledge(terms, user["companyId"], get_store(), viewer=user)


async def search_past_decisions(query: Annotated[str, Field(min_length=1, max_length=500)],
                                limit: Annotated[int, Field(ge=1, le=10)] = 5) -> str:
    user = _current_user()
    return await tools.search_past_decisions(query, user["companyId"], get_store(), limit, viewer=user)


async def search_open_tasks(queries: Terms, owner_name: Name | None = None) -> str:
    user = _current_user()
    owner_uid = _member(owner_name, await _roster(user["companyId"]))["uid"] if owner_name else None
    return await tools.search_open_tasks(queries, user["companyId"], owner_uid, viewer=user, store=get_store())


async def get_member_workload(names: Names) -> str:
    user = _current_user()
    roster = await _roster(user["companyId"])
    members = {name: _member(name, roster) for name in names}
    if user["role"] == "employee" and any(m["uid"] != user["uid"] for m in members.values()):
        raise ToolError("You can only see your own workload.")
    # Owners see everyone; a manager sees themselves and their direct reports. For anyone else say so, instead of a silent 0.
    allowed = None if user["role"] == "pm" else {user["uid"]} | await asyncio.to_thread(access.direct_report_uids, user)
    visible = {m["uid"] for m in members.values() if allowed is None or m["uid"] in allowed}
    workload = json.loads(await tools.get_member_workload(sorted(visible), user["companyId"], viewer=user)) if visible else {}
    return _json({name: ({"name": m["name"], **workload[m["uid"]]} if m["uid"] in visible
                         else {"name": m["name"], "visible": False, "note": "Not visible to you: this person is outside your team."})
                  for name, m in members.items()})


async def list_overdue_tasks() -> str:
    user = _current_user()
    today = datetime.now(timezone.utc).date()

    def load():
        return [{"id": s.id, **s.to_dict()} for s in access.visible_tasks(user)]

    late = []
    for task in await asyncio.to_thread(load):
        if tools._is_open(task) and analytics.is_overdue(task, today):
            due = analytics.deadline_of(task)
            late.append((due, task))
    late.sort(key=lambda pair: (pair[0] is None, pair[0] or today))   # most overdue first
    return _json({"total": len(late), "shown": min(len(late), MAX_OVERDUE), "tasks": [
        {"task_id": t["id"], "title": t.get("title"), "assigned_to": t.get("assigned_to"), "owner_uid": t.get("owner_uid"),
         "deadline": due.isoformat() if due else t.get("deadline"), "days_overdue": (today - due).days if due else None,
         "status": t.get("status"), "progress": t.get("progress", 0), "validated": t.get("validated"),
         "meeting_id": t.get("meeting_id")} for due, t in late[:MAX_OVERDUE]]})


async def propose_task(title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)],
                       description: Annotated[str, Field(max_length=1000)],
                       owner_name: Name,
                       deadline_text: Annotated[str, Field(max_length=80)],
                       meeting_id: Annotated[str, Field(max_length=128)] | None = None) -> str:
    user = _current_user()
    if user["role"] not in STAFF:
        raise ToolError("Only managers and owners can propose tasks.")
    company_id, roster = user["companyId"], await _roster(user["companyId"])
    owner = None if owner_name.strip().lower() in (UNASSIGNED, *det.UNSPECIFIED) else _member(owner_name, roster)
    now = datetime.now(timezone.utc)
    deadline_date = det.resolve_deadline(deadline_text, now)
    team_manager_id = user["uid"] if user["role"] == "manager" else None

    def write() -> tuple[str, list[dict]]:
        nonlocal team_manager_id
        if meeting_id:
            snap = db.collection("meetings").document(meeting_id).get()
            meeting = snap.to_dict() if snap.exists else None
            view = access.meeting_view(user, meeting) if meeting else None
            if view is None:
                raise ToolError("Meeting not found.")
            if view != access.FULL:   # merely attending is not enough to attach work to a meeting
                raise ToolError("Only the meeting's manager or the owner can attach a task to it.")
            team_manager_id = meeting.get("teamManagerId")
        existing = [{"id": s.id, **s.to_dict()} for s in db.collection("tasks").where("companyId", "==", company_id).stream()]
        similar = det.find_similar_tasks(title, [t for t in existing if tools._is_open(t)], limit=3)
        task_id = uuid.uuid4().hex[:12]
        db.collection("tasks").document(task_id).set({
            "meeting_id": meeting_id, "title": title.strip(), "description": description.strip(),
            "assigned_to": (owner["name"] if owner else UNASSIGNED).strip().lower(),
            "owner_uid": owner["uid"] if owner else None,
            "deadline": deadline_date or deadline_text.strip() or "not specified",
            "deadline_text": deadline_text.strip() or "not specified", "deadline_date": deadline_date,
            "status": "pending", "confidence": None, "confidence_breakdown": {},
            "needs_review": True, "review_reason": "Proposed via MCP; needs manager approval",
            "followup_days": None, "escalate_to": None, "escalated_to": None, "evidence_quote": "", "speaker": "",
            "companyId": company_id, "teamManagerId": team_manager_id, "acceptance": "pending",
            "source": "mcp", "createdAt": now, "createdBy": user["uid"], "validated": "pending",
        })
        return task_id, similar

    task_id, similar = await asyncio.to_thread(write)
    return _json({"task_id": task_id, "validated": "pending", "needs_review": True,
                  "owner": owner["name"] if owner else None, "deadline_date": deadline_date,
                  "possible_duplicates": [{"task_id": t["id"], "title": t.get("title"), "score": score} for t, score in similar],
                  "note": "Created as pending. A manager must approve it in the web app before it counts."})


TOOLS = [
    (lookup_company_knowledge,
     "Look up company-specific terms (acronyms, project, client or product names) in this company's knowledge base and, "
     "for owners and managers, its uploaded documents, plus lessons learned from past corrections. "
     "Use it when a term is unfamiliar."),
    (search_past_decisions,
     "Search decisions and risks recorded in past meetings you are allowed to see. Returns the closest matches."),
    (search_open_tasks,
     "Find open tasks that match the given titles or topics in wording or meaning, optionally only those owned by one "
     "team member (by name). "
     "You only see tasks you are allowed to see."),
    (get_member_workload,
     "How many open and overdue tasks each named team member has, with a few task titles."),
    (list_overdue_tasks,
     "List tasks past their deadline and not done that you are allowed to see, most overdue first. "
     "A manager sees their team, an owner sees everyone, an employee sees their own."),
    (propose_task,
     "Propose a new task from a conversation. It is created as PENDING and needs a manager to approve it in the web "
     "app; it is never approved automatically. Owner must be a team member's name (or 'unassigned'). "
     "Deadline is free text such as 'next Friday'. Only managers and owners may use it."),
]


def build_server() -> MCPServer:
    server = MCPServer(SERVER_NAME, instructions=(
        "Cognition MeetingOS: tasks, decisions and company terms from this team's meetings. "
        "Results are limited to the signed-in user's company and permissions."))
    for fn, description in TOOLS:
        server.tool(name=fn.__name__, description=description)(_tool(fn))
    return server


# ── ASGI wrapper: auth + lifecycle ─────────────────────────────────────────────

class Gateway:
    """The /mcp ASGI app. `run()` starts a fresh MCP server for the app's lifetime; requests are authenticated
    with the extension-token logic before they reach MCP."""

    def __init__(self) -> None:
        self._server: MCPServer | None = None

    @contextlib.asynccontextmanager
    async def run(self):
        server = build_server()
        # Bearer-token auth is not browser-ambient, so DNS-rebinding protection (a localhost-only Host allowlist) is off
        server.streamable_http_app(stateless_http=True, json_response=True,
                                   transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))
        async with server.session_manager.run():
            self._server = server
            try:
                yield
            finally:
                self._server = None

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        try:
            auth = headers.get("authorization") or ""
            if auth[:7].lower() != "bearer ":   # the scheme name is case-insensitive (RFC 7235)
                raise HTTPException(status_code=401, detail="Send the extension token as 'Authorization: Bearer mos_ext_...'")
            user = await asyncio.to_thread(resolve_extension_token, "Bearer " + auth[7:], None, throttle_last_used=True)
        except HTTPException as exc:
            await JSONResponse({"detail": exc.detail}, status_code=401,
                               headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            return
        except Exception as exc:
            log.error("MCP auth lookup failed: %s", describe_exc(exc))
            await JSONResponse({"detail": "Authentication is unavailable"}, status_code=503)(scope, receive, send)
            return
        server = self._server
        if server is None:
            await JSONResponse({"detail": "MCP server is not running"}, status_code=503)(scope, receive, send)
            return
        token = _user.set(user)
        try:
            await server.session_manager.handle_request(scope, receive, send)
        finally:
            _user.reset(token)


gateway = Gateway()


def mount(app) -> None:
    """Serve the gateway at /mcp (and /mcp/) on a FastAPI app. Its lifespan must also enter `gateway.run()`."""
    app.router.routes.extend([Route("/mcp", endpoint=gateway), Route("/mcp/", endpoint=gateway)])
