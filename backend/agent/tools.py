"""Read-only tools the LLM may call. Writes live in agent.actions and are never bound to the model.

Company id, meeting date, transcript, roster and the store are injected from the graph state at
call time (InjectedState / InjectedStore), so they never appear in the schema the model sees.
Tools raise ToolException with a short message; build the graph's ToolNode with
`handle_tool_errors=True` so the model gets that message back instead of the run failing.
"""
import asyncio
import functools
import json
import logging
from datetime import datetime, timezone
from typing import Annotated, Any

from langchain_core.tools import StructuredTool, ToolException
from langgraph.prebuilt import InjectedState, InjectedStore
from langgraph.store.base import PutOp
from pydantic import BaseModel, Field

import access
import analytics
import telemetry
from agent import deterministic as det
from agent import documents
from agent.llm import describe_exc
from agent.memory import decisions_ns, fallback_count, knowledge_ns, lessons_ns, put_texts, task_vectors_ns
from firebase_config import db

log = logging.getLogger(__name__)

KNOWLEDGE_MIN_SCORE = 0.55
TASK_MEANING_MIN_SCORE = 0.65   # cosine similarity above which two differently worded tasks may be the same work
TASK_VECTORS_MAX = 5000         # cached task embeddings read in one query

Short = Annotated[str, Field(max_length=120)]
Quote = Annotated[str, Field(max_length=500)]

CompanyId = Annotated[str, InjectedState("company_id")]
MeetingDate = Annotated[str, InjectedState("meeting_date")]
Transcript = Annotated[str, InjectedState("transcript")]
Roster = Annotated[list, InjectedState("roster")]
TeamManagerId = Annotated[str | None, InjectedState("team_manager_id")]   # absent or None: an owner's meeting, the whole company
Store = Annotated[Any, InjectedStore()]


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)


def _guard(fn):
    """Turn any failure into a ToolException the model can read."""
    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        try:
            return await fn(*args, **kwargs)
        except ToolException:
            raise
        except Exception as exc:
            raise ToolException(f"{fn.__name__} failed: {type(exc).__name__}: {str(exc)[:200]}") from exc
    return wrapper


def _require(value, what: str):
    if not value:
        raise ToolException(f"No {what} in the agent state")
    return value


def _meeting_dt(meeting_date: str) -> datetime:
    try:
        return datetime.fromisoformat(_require(meeting_date, "meeting date"))
    except ValueError as exc:
        raise ToolException(f"Invalid meeting date: {meeting_date!r}") from exc


async def _firestore_tasks(company_id: str, owner_uids: list[str] | None = None, viewer: dict | None = None) -> list[dict]:
    """The company's tasks (as dicts with `id`), optionally only those owned by `owner_uids`.
    With a `viewer` (a user profile; used by the MCP server, where a person rather than the agent asks), only the
    tasks that user may see under access.can_view_task."""
    def load():
        query = db.collection("tasks").where("companyId", "==", _require(company_id, "company id"))
        if owner_uids:
            query = query.where("owner_uid", "in", owner_uids)
        tasks = [{"id": d.id, **d.to_dict()} for d in query.stream()]
        if viewer is not None:
            reports, mine = access.direct_report_uids(viewer), access.assignee_matcher(viewer)
            tasks = [t for t in tasks if access.can_view_task(viewer, t, reports, mine)]
        return tasks
    return await asyncio.to_thread(load)


def _is_open(task: dict) -> bool:
    return task.get("status") != "done" and task.get("validated") != "rejected"


# ── lookup_company_knowledge ───────────────────────────────────────────────────

class LookupKnowledgeArgs(BaseModel):
    terms: list[Short] = Field(min_length=1, max_length=10,
                               description="Company-specific words to look up: acronyms, project, client or product names")
    company_id: CompanyId
    store: Store


async def _knowledge_entry(store, company_id: str, key: str, item=None) -> dict | None:
    """The entry stored under `key`, following one alias hop."""
    item = item or await store.aget(knowledge_ns(company_id), key)
    if item is not None and item.value.get("alias_of"):
        item = await store.aget(knowledge_ns(company_id), item.value["alias_of"])
    if item is None:
        return None
    v = item.value
    return {"key": item.key, "term": v.get("term", item.key), "kind": v.get("kind", "other"),
            "meaning": v.get("meaning", v.get("text", "")), "source": v.get("source", "")}


def _passes(score) -> bool:
    return score is None or score >= KNOWLEDGE_MIN_SCORE


def _is_acronym(term: str) -> bool:
    """A short all-capitals word such as PSR or BMS. Two different acronyms look alike to an embedding model, so an
    acronym is only ever matched exactly: a near miss would give PSR the meaning of BMS."""
    t = term.strip()
    return 2 <= len(t) <= 8 and " " not in t and t == t.upper() and any(c.isalpha() for c in t)


@_guard
async def lookup_company_knowledge(terms: list[str], company_id: str, store, viewer: dict | None = None) -> str:
    """Glossary entries, lessons and passages of uploaded documents for each term. With a `viewer` (the MCP server),
    documents are only searched for owners and managers, the people who may read them."""
    out = {}
    chunks = None
    with_documents = viewer is None or viewer.get("role") in ("pm", "manager")
    for term in terms:
        entries, lessons, match = [], [], None
        exact = await _knowledge_entry(store, company_id, det.normalize_term(term))
        if exact:
            entries, match = [exact], "exact"
        else:
            hits = [] if _is_acronym(term) else await store.asearch(knowledge_ns(company_id), query=term, limit=3)
            for hit in hits:
                entry = await _knowledge_entry(store, company_id, hit.key, hit) if _passes(hit.score) else None
                if entry and all(entry["key"] != e["key"] for e in entries):
                    entries.append(entry)
            match = "semantic" if entries else None
            lessons = [{"text": h.value.get("text", "")}
                       for h in await store.asearch(lessons_ns(company_id), query=term, limit=2) if _passes(h.score)]
        passages = []
        if with_documents:
            try:
                if chunks is None:
                    chunks = await documents.all_chunks(store, company_id)
                if chunks:
                    passages = await documents.find_passages(store, company_id, term, chunks)
            except Exception as exc:   # the glossary answer still stands
                log.warning("Document search failed: %s", describe_exc(exc)[:300])
        out[term] = {"found": bool(entries or passages), "match": match or ("document" if passages else None),
                     "lessons": lessons,
                     "entries": [{k: e[k] for k in ("term", "kind", "meaning", "source")} for e in entries]}
        if passages:
            out[term]["documents"] = passages
    return _json(out)


# ── search_past_decisions ──────────────────────────────────────────────────────

class SearchDecisionsArgs(BaseModel):
    query: Quote = Field(description="What to look for among decisions and risks from earlier meetings")
    limit: int = Field(5, ge=1, le=10)
    company_id: CompanyId
    store: Store


# At most DECISION_PAGE * DECISION_MAX_PAGES = 500 ranked hits are scanned for a viewer. A decision further down than that is
# not found: a search is meant to surface the few best matches, and the cap bounds the Firestore meeting lookups one call can cost.
DECISION_PAGE, DECISION_MAX_PAGES = 50, 10


async def _visible_decisions(store, company_id: str, query: str, limit: int, viewer: dict) -> list:
    """The best `limit` decision hits from meetings `viewer` may see. Pages through the ranked results (so other
    teams' decisions that outrank them cannot hide visible ones) and looks up only the meetings the hits come from."""
    allowed: dict[str, bool] = {}

    async def may_see(meeting_id) -> bool:
        if not meeting_id:
            return False
        if meeting_id not in allowed:
            def load():
                snap = db.collection("meetings").document(meeting_id).get()
                return bool(snap.exists and access.meeting_view(viewer, snap.to_dict()))
            allowed[meeting_id] = await asyncio.to_thread(load)
        return allowed[meeting_id]

    out = []
    for page in range(DECISION_MAX_PAGES):
        hits = await store.asearch(decisions_ns(company_id), query=query, limit=DECISION_PAGE, offset=page * DECISION_PAGE)
        for hit in hits:
            if await may_see(hit.value.get("meeting_id")):
                out.append(hit)
                if len(out) == limit:
                    return out
        if len(hits) < DECISION_PAGE:
            break
    return out


@_guard
async def search_past_decisions(query: str, company_id: str, store, limit: int = 5, viewer: dict | None = None) -> str:
    if viewer is None or viewer.get("role") == "pm":   # the agent, or an owner: everything in the company's namespace
        hits = await store.asearch(decisions_ns(company_id), query=query, limit=limit)
    else:
        hits = await _visible_decisions(store, company_id, query, limit, viewer)
    return _json([{"text": h.value.get("text", ""), "type": h.value.get("type"),
                   "meeting_title": h.value.get("meeting_title"), "date": h.value.get("date"),
                   "score": round(h.score, 3) if h.score is not None else None} for h in hits])


# ── search_open_tasks ──────────────────────────────────────────────────────────

class SearchOpenTasksArgs(BaseModel):
    queries: list[Short] = Field(min_length=1, max_length=10, description="Task titles or topics to check for duplicates")
    owner_uid: str | None = Field(None, max_length=128, description="Only consider tasks owned by this member uid")
    company_id: CompanyId
    team_manager_id: TeamManagerId = None
    store: Store = None   # without one only the wording is matched


async def _meaning_scores(store, company_id: str, queries: list[str], tasks: list[dict]) -> dict[str, dict[str, float]]:
    """query -> {task id: similarity in meaning}. Each task's embedding is kept in the store and made again only when
    its wording changes. Returns {} when embeddings are not available, so that only the wording match counts."""
    ns = task_vectors_ns(company_id)
    texts = {t["id"]: f"{t.get('title') or ''}\n{t.get('description') or ''}".strip()[:2000] for t in tasks}
    texts = {task_id: text for task_id, text in texts.items() if text}   # Gemini refuses to embed an empty text
    if not texts:
        return {}
    try:
        cached = {r.key: r.value.get("text") for r in await store.asearch(ns, limit=TASK_VECTORS_MAX)}
        before = fallback_count()
        stale = [task_id for task_id, text in texts.items() if cached.get(task_id) != text]
        if stale:
            await put_texts(store, [PutOp(ns, task_id, {"text": texts[task_id]}) for task_id in stale])
            if fallback_count() != before:   # quota: a stand-in vector must not stay cached
                await store.abatch([PutOp(ns, task_id, None) for task_id in stale])
                return {}
        out = {}
        for query in queries:
            hits = await store.asearch(ns, query=query, limit=len(cached.keys() | texts.keys()))
            out[query] = {h.key: h.score for h in hits if h.key in texts and h.score is not None}
        return out if fallback_count() == before else {}
    except Exception as exc:
        log.warning("Matching tasks by meaning failed: %s", describe_exc(exc)[:300])
        return {}


@_guard
async def search_open_tasks(queries: list[str], company_id: str, owner_uid: str | None = None, viewer: dict | None = None,
                            team_manager_id: str | None = None, store=None) -> str:
    """Open tasks that match each query by wording or by meaning. In a manager's meeting only that team's tasks (and
    legacy ones) are searched."""
    tasks = [t for t in await _firestore_tasks(company_id, [owner_uid] if owner_uid else None, viewer)
             if _is_open(t) and det.in_team_scope(t, team_manager_id)]
    meaning = await _meaning_scores(store, company_id, queries, tasks) if store is not None else {}

    def best(query: str) -> list[tuple[dict, float]]:
        scores = {t["id"]: score for t, score in det.find_similar_tasks(query, tasks, limit=len(tasks))}
        for task_id, score in meaning.get(query, {}).items():
            if score >= TASK_MEANING_MIN_SCORE:
                scores[task_id] = max(scores.get(task_id, 0.0), round(score, 3))
        found = sorted((t for t in tasks if t["id"] in scores), key=lambda t: scores[t["id"]], reverse=True)
        return [(t, scores[t["id"]]) for t in found[:3]]

    return _json({q: [{"task_id": t["id"], "title": t.get("title"), "assigned_to": t.get("assigned_to"),
                       "owner_uid": t.get("owner_uid"), "deadline": t.get("deadline"), "status": t.get("status"),
                       "progress": t.get("progress", 0), "meeting_id": t.get("meeting_id"), "score": score}
                      for t, score in best(q)] for q in queries})


# ── search_roster ──────────────────────────────────────────────────────────────

class SearchRosterArgs(BaseModel):
    names: list[Short] = Field(min_length=1, max_length=10, description="Names as spoken in the meeting")
    roster: Roster


def _same_first_name_start(a: str, b: str) -> bool:
    a, b = (a.strip().lower().split() or [""])[0], (b.strip().lower().split() or [""])[0]
    prefix = 0
    while prefix < min(len(a), len(b)) and a[prefix] == b[prefix]:
        prefix += 1
    return prefix >= min(3, len(a), len(b)) > 0


@_guard
async def search_roster(names: list[str], roster: list[dict]) -> str:
    def brief(m: dict) -> dict:
        return {"uid": m["uid"], "name": m.get("name"), "role": m.get("role"), "jobTitle": m.get("jobTitle")}

    out = {}
    for name in names:
        member = det.resolve_owner(name, roster)
        candidates = [] if member else [m for m in roster if _same_first_name_start(name, m.get("name") or "")][:3]
        out[name] = {"match": brief(member) if member else None, "candidates": [brief(m) for m in candidates]}
    return _json(out)


# ── get_member_workload ────────────────────────────────────────────────────────

class WorkloadArgs(BaseModel):
    uids: list[Annotated[str, Field(max_length=128)]] = Field(min_length=1, max_length=10, description="Member uids from the roster")
    company_id: CompanyId


@_guard
async def get_member_workload(uids: list[str], company_id: str, viewer: dict | None = None) -> str:
    today = datetime.now(timezone.utc).date()
    tasks = [t for t in await _firestore_tasks(company_id, uids, viewer) if _is_open(t)]
    out = {}
    for uid in uids:
        mine = [t for t in tasks if t.get("owner_uid") == uid]
        out[uid] = {"open": len(mine),
                    "overdue": sum(1 for t in mine if analytics.is_overdue(t, today)),
                    "titles": [t.get("title") for t in mine[:5]]}
    return _json(out)


# ── resolve_deadline ───────────────────────────────────────────────────────────

class ResolveDeadlineArgs(BaseModel):
    texts: list[Short] = Field(min_length=1, max_length=10, description="Deadlines as spoken, e.g. 'by next Friday'")
    meeting_date: MeetingDate


@_guard
async def resolve_deadline(texts: list[str], meeting_date: str) -> str:
    base = _meeting_dt(meeting_date)
    return _json({t: det.resolve_deadline(t, base) for t in texts})


# ── verify_quote ───────────────────────────────────────────────────────────────

class VerifyQuoteArgs(BaseModel):
    quotes: list[Quote] = Field(min_length=1, max_length=10, description="Quotes to check against the transcript")
    transcript: Transcript


@_guard
async def verify_quote(quotes: list[str], transcript: str) -> str:
    _require(transcript, "transcript")
    return _json({q: det.quote_in_transcript(q, transcript) for q in quotes})


def _model_args(args_schema) -> set[str]:
    """The arguments the model fills in: every schema field that is not injected from the graph state or store."""
    return {name for name, field in args_schema.model_fields.items()
            if not any(isinstance(m, (InjectedState, InjectedStore)) for m in field.metadata)}


def _traced(fn, args_schema):
    """Run a tool inside an `agent.tool.<name>` span. Only the model's own arguments are recorded (never the
    injected transcript, roster or store), truncated by tool_span."""
    shown = _model_args(args_schema)

    @functools.wraps(fn)
    async def wrapper(*args, **kwargs):
        with telemetry.tool_span(fn.__name__, args={k: v for k, v in kwargs.items() if k in shown}) as span:
            result = await fn(*args, **kwargs)
            span.set_attribute("cognition.tool.result_chars", len(result))
            return result
    return wrapper


def _tool(fn, args_schema, description: str) -> StructuredTool:
    return StructuredTool.from_function(coroutine=_traced(fn, args_schema), name=fn.__name__, description=description,
                                        args_schema=args_schema)


READ_TOOLS = [
    _tool(lookup_company_knowledge, LookupKnowledgeArgs,
          "Look up company-specific terms (acronyms, projects, clients, who owns what) in the company's knowledge base, "
          "its uploaded documents (a passage comes with its file name) and the lessons learned from past corrections. "
          "Call this for any term you do not recognise."),
    _tool(search_past_decisions, SearchDecisionsArgs,
          "Search decisions and risks recorded in earlier meetings."),
    _tool(search_open_tasks, SearchOpenTasksArgs,
          "Find open tasks that match the given titles or topics in wording or meaning, to avoid duplicates or to "
          "update an existing task."),
    _tool(search_roster, SearchRosterArgs,
          "Match names from the meeting to company members. When there is no match, returns similar-looking candidates."),
    _tool(get_member_workload, WorkloadArgs,
          "How many open and overdue tasks each member already has."),
    _tool(resolve_deadline, ResolveDeadlineArgs,
          "Convert spoken deadlines ('by Friday', 'end of month') into ISO dates relative to the meeting date."),
    _tool(verify_quote, VerifyQuoteArgs,
          "Check that quotes really appear in the transcript. Use before relying on an evidence quote."),
]
