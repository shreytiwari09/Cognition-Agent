"""The follow-up agent: a second, small LangGraph graph.

gather -> decide <-> tools -> plan_ready (or finalize) -> approval -> send

* `gather` (no LLM) picks the overdue or stale tasks that were not followed up in the last FOLLOWUP_COOLDOWN_DAYS.
  With none, the graph ends there and the model is never called.
* `decide` is the agent: cheap tier, two read tools plus `submit_followups`, a small budget. For each task it picks
  nudge (the assignee), escalate (their manager) or wait, and drafts the message.
* `approval` interrupts. Nothing is posted before a manager resumes the graph with their decisions.
* `send` posts the approved messages to the company chat and stamps the tasks.

The node helpers (events, spans, the LLM call) are the meeting graph's own, imported from agent.graph.
"""
import asyncio
import copy
import json
import logging
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

from firebase_admin import firestore as admin_firestore
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool, ToolException
from langgraph.config import get_stream_writer
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import InjectedState, ToolNode
from langgraph.types import interrupt
from pydantic import BaseModel, Field, ValidationError

import access
import analytics
from agent import prompts
from agent import tools as tools_module
from agent.llm import describe_exc
from agent.graph import chat_call, count_of, errors_text, for_model, tool_error_text, usage_of, instrumented
from agent.memory import get_checkpointer, get_store
from agent.schemas import FOLLOWUP_MESSAGE_MAX, FOLLOWUP_REASON_MAX, FollowupApproveRequest, FollowupPlan
from agent.state import FollowupState
from agent.tools import READ_TOOLS
from firebase_config import db

log = logging.getLogger(__name__)

FOLLOWUP_COOLDOWN_DAYS = 7
MAX_CANDIDATES = 15
MAX_ROUNDS = 3
MAX_TOOL_CALLS = 6
RECURSION_LIMIT = 30
SUBMIT_NAME = "submit_followups"
CHAT_SENDER = {"senderId": "cognition-agent", "senderName": "Cognition Agent", "senderRole": "agent"}
UNASSIGNED = ("", "unassigned", "unknown")


def run_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}


def _submit_followups(**_kwargs) -> str:   # never executed: the graph reads the arguments from the model's tool call
    return "Follow-ups submitted"


SUBMIT_FOLLOWUPS = StructuredTool.from_function(
    func=_submit_followups, name=SUBMIT_NAME, args_schema=FollowupPlan,
    description="Submit the follow-up drafts, one per candidate task. Call this exactly once, when you are done.")



class FollowupWorkloadArgs(BaseModel):
    uids: list[Annotated[str, Field(max_length=128)]] = Field(
        min_length=1, max_length=10, description="uids of the assignees listed in the candidates")
    company_id: tools_module.CompanyId
    candidates: Annotated[list, InjectedState("candidates")]


@tools_module._guard
async def get_member_workload(uids: list[str], company_id: str, candidates: list[dict]) -> str:
    """The shared workload tool, limited to the people the candidate tasks are assigned to, so the agent cannot
    read anyone else's workload (a manager's run covers only their own team)."""
    allowed = {c["owner_uid"] for c in candidates if c.get("owner_uid")}
    wanted = [u for u in dict.fromkeys(uids) if u in allowed]
    if not wanted:
        raise ToolException("Only the assignees of the candidate tasks can be looked up; none of these uids is one.")
    return await tools_module.get_member_workload(wanted, company_id)


FOLLOWUP_READ_TOOLS = [
    next(t for t in READ_TOOLS if t.name == "lookup_company_knowledge"),
    tools_module._tool(get_member_workload, FollowupWorkloadArgs,
                       "How many open and overdue tasks an assignee of a candidate task already has."),
]
TOOL_NODE = ToolNode(FOLLOWUP_READ_TOOLS, handle_tool_errors=tool_error_text)


# ── candidates (no LLM) ────────────────────────────────────────────────────────

def _aware(value) -> datetime | None:
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    return (value if value.tzinfo else value.replace(tzinfo=timezone.utc)) if isinstance(value, datetime) else None


def _roster(company_id: str) -> list[dict]:
    return [{"uid": d.id, **d.to_dict()} for d in db.collection("users").where("companyId", "==", company_id).stream()]


def _escalation_target(roster: list[dict], owner_uid: str | None) -> dict | None:
    """The assignee's manager, else (so small teams still work) the company's owner. Never the assignee."""
    by_uid = {m["uid"]: m for m in roster}
    manager = by_uid.get((by_uid.get(owner_uid) or {}).get("managerId"))
    if manager is None:
        manager = next((m for m in roster if m.get("role") == "pm" and m["uid"] != owner_uid), None)
    return manager if manager and manager["uid"] != owner_uid else None


def find_candidates(company_id: str, scope_uid: str | None = None, now: datetime | None = None) -> list[dict]:
    """The company's tasks that are overdue or stale, open, approved, not followed up in the last
    FOLLOWUP_COOLDOWN_DAYS and assigned to someone: at most MAX_CANDIDATES, most overdue first.
    With `scope_uid` (a manager) only tasks that manager may manage."""
    now = now or datetime.now(timezone.utc)
    today = now.date()
    roster = _roster(company_id)
    by_uid = {m["uid"]: m for m in roster}
    scope = {"uid": scope_uid, "role": "manager", "companyId": company_id} if scope_uid else None
    reports = {m["uid"] for m in roster if m.get("managerId") == scope_uid} if scope_uid else set()
    cooldown = now - timedelta(days=FOLLOWUP_COOLDOWN_DAYS)

    found = []
    for snap in db.collection("tasks").where("companyId", "==", company_id).stream():
        task = {"id": snap.id, **snap.to_dict()}
        if analytics.is_done(task) or task.get("validated") == "rejected":
            continue
        if not (analytics.is_overdue(task, today) or analytics.is_stale(task, now)):
            continue
        last = _aware(task.get("lastFollowupAt"))
        if last and last > cooldown:
            continue
        owner = by_uid.get(task.get("owner_uid"))
        name = (owner or {}).get("name") or (task.get("assigned_to") or "").strip().title()
        if not task.get("owner_uid") and name.lower() in UNASSIGNED:
            continue   # nobody to nudge
        if scope and not access.can_manage_task(scope, task, reports):
            continue
        due = analytics.deadline_of(task)
        touched = _aware(task.get("statusUpdatedAt")) or _aware(task.get("createdAt"))
        manager = _escalation_target(roster, task.get("owner_uid"))
        found.append({
            "task_id": task["id"], "title": task.get("title", ""), "assignee_name": name, "owner_uid": task.get("owner_uid"),
            "manager_uid": manager["uid"] if manager else None, "manager_name": manager.get("name") if manager else None,
            "days_overdue": max(0, (today - due).days) if due and analytics.is_overdue(task, today) else 0,
            "days_since_update": max(0, (now - touched).days) if touched else 0,
            "progress": task.get("progress", 0), "status": task.get("status", "pending"),
            "deadline": due.isoformat() if due else None,
            "last_followup": last.date().isoformat() if last else None,
        })
    found.sort(key=lambda c: (-c["days_overdue"], -c["days_since_update"], c["task_id"]))
    return found[:MAX_CANDIDATES]


# ── 1. gather ──────────────────────────────────────────────────────────────────

@instrumented("gather")
async def gather(state: FollowupState, config: RunnableConfig, emit):
    candidates = await asyncio.to_thread(find_candidates, state["company_id"], state.get("scope_uid"))
    summary = f"{count_of(len(candidates), 'task')} to follow up" if candidates else "Nothing overdue or stale needs a follow-up"
    return {"candidates": candidates}, summary


# ── 2-5. decide (the agent), tools, plan_ready, finalize ───────────────────────

def _initial_messages(state: FollowupState) -> list:
    return [SystemMessage(prompts.followup_system(MAX_ROUNDS, MAX_TOOL_CALLS)),
            HumanMessage(prompts.followup_user(state["candidates"], datetime.now(timezone.utc).date().isoformat()))]


def _budget_left(state: FollowupState) -> bool:
    return state.get("rounds", 0) < MAX_ROUNDS


def _plan_from_args(args: dict) -> FollowupPlan:
    """Validate submit_followups arguments, shortening an overlong message or reason instead of rejecting the plan."""
    args = copy.deepcopy(args)
    for draft in args.get("drafts") or []:
        if not isinstance(draft, dict):
            continue
        for key, limit in (("message", FOLLOWUP_MESSAGE_MAX), ("reason", FOLLOWUP_REASON_MAX)):
            if isinstance(draft.get(key), str) and len(draft[key]) > limit:
                draft[key] = draft[key][:limit - 1].rstrip() + "…"
    return FollowupPlan.model_validate(args)


def _drafts_from_plan(plan: FollowupPlan, candidates: list[dict], emit) -> list[dict]:
    """Guardrails over what the model drafted: unknown or repeated task ids are dropped, an escalation without anyone
    to escalate to becomes a wait, and a nudge or escalation without a message is not allowed."""
    by_id = {c["task_id"]: c for c in candidates}
    drafts, seen = [], set()
    for d in plan.drafts:
        c = by_id.get(d.task_id)
        if c is None:
            emit({"type": "warning", "message": f"Dropped a follow-up for an unknown task ({d.task_id[:40]})."})
            continue
        if d.task_id in seen:
            emit({"type": "warning", "message": f"Dropped a second follow-up for '{c['title']}'."})
            continue
        seen.add(d.task_id)
        action, message, reason = d.action, d.message.strip(), d.reason.strip()
        if action == "escalate" and not c["manager_uid"]:
            action, reason = "wait", f"{reason} (No manager on record to escalate to.)"[:FOLLOWUP_REASON_MAX]
        if action != "wait" and not message:
            action, reason = "wait", "The agent wrote no message for this task."
        drafts.append({
            "id": f"d{len(drafts)}", "task_id": c["task_id"], "task_title": c["title"], "assignee_uid": c["owner_uid"],
            "assignee_name": c["assignee_name"], "action": action, "message": "" if action == "wait" else message,
            "reason": reason, "days_overdue": c["days_overdue"]})
    return drafts


@instrumented("decide")
async def decide(state: FollowupState, config: RunnableConfig, emit):
    history = list(state.get("messages") or [])
    new = [] if history else _initial_messages(state)
    ai: AIMessage = await chat_call("cheap", for_model(history + new), config,
                                build=lambda m: m.bind_tools(FOLLOWUP_READ_TOOLS + [SUBMIT_FOLLOWUPS]))
    if any(not tc.get("id") for tc in ai.tool_calls):   # ToolNode and the history need an id on every call
        ai = ai.model_copy(update={"tool_calls": [{**tc, "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}"} for tc in ai.tool_calls]})

    rounds, used = state.get("rounds", 0) + 1, state.get("tool_calls_used", 0)
    read_calls = [tc for tc in ai.tool_calls if tc["name"] != SUBMIT_NAME]
    submitted = len(read_calls) < len(ai.tool_calls)
    used += len(read_calls)
    if submitted:
        summary = f"Round {rounds}: submitted the follow-ups"
    elif not read_calls:
        summary = f"Round {rounds}: stopped without submitting"
    elif used > MAX_TOOL_CALLS:
        summary = f"Round {rounds}: tool budget exceeded ({used} > {MAX_TOOL_CALLS})"
    else:
        for tc in read_calls:
            emit({"type": "tool_call", "call_id": tc["id"], "tool": tc["name"], "args": tc["args"]})
        summary = f"Round {rounds}: {count_of(len(read_calls), 'tool call')} ({', '.join(tc['name'] for tc in read_calls)})"
    return {"messages": new + [ai], "rounds": rounds, "tool_calls_used": used, "usage": usage_of(ai)}, summary


@instrumented("tools")
async def tools(state: FollowupState, config: RunnableConfig, emit):
    out = await TOOL_NODE.ainvoke(state, config)
    results = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    for m in results:
        emit({"type": "tool_result", "call_id": m.tool_call_id, "tool": m.name,
              "ok": m.status != "error", "summary": str(m.content)[:300]})
    failed = sum(1 for m in results if m.status == "error")
    return {"messages": out["messages"], "usage": {"tool_calls": len(results)}}, \
        f"Ran {count_of(len(results), 'tool')}" + (f", {failed} failed" if failed else "")


@instrumented("plan_ready")
async def plan_ready(state: FollowupState, config: RunnableConfig, emit):
    ai = next(m for m in reversed(state["messages"]) if isinstance(m, AIMessage))
    call = next(tc for tc in ai.tool_calls if tc["name"] == SUBMIT_NAME)

    def replies(text: str, status: str) -> list[ToolMessage]:
        return [ToolMessage(content=text if tc is call else "Not run: call submit_followups on its own once you have what you need.",
                            tool_call_id=tc["id"], name=tc["name"], status=status if tc is call else "error")
                for tc in ai.tool_calls]

    try:
        plan = _plan_from_args(call["args"])
    except (ValidationError, TypeError) as exc:
        problem = errors_text(exc)
        if _budget_left(state):   # let the model fix it; otherwise finalize handles it (and drops this unanswered call)
            return {"messages": replies(f"Rejected: {problem}. Fix it and call submit_followups again.", "error")}, f"Rejected: {problem[:120]}"
        return {}, "Rejected and no rounds left"
    drafts = _drafts_from_plan(plan, state["candidates"], emit)
    return {"plan": plan.model_dump(), "drafts": drafts, "messages": replies("Accepted", "success")}, \
        f"{count_of(len(drafts), 'draft')}"


def _plan_from_text(text: str) -> FollowupPlan | None:
    """Last resort: the model answered with the plan as JSON text (optionally in a code fence or wrapped in prose)."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        data = json.loads(text[start:end + 1])
        return _plan_from_args(data.get("args", data) if isinstance(data, dict) else {})
    except (ValueError, ValidationError, AttributeError, TypeError):
        return None


@instrumented("finalize")
async def finalize(state: FollowupState, config: RunnableConfig, emit):
    """Fallback when the agent ran out of budget or stopped without submitting: the choice is forced to submit_followups."""
    history = list(state.get("messages") or []) or _initial_messages(state)
    answered = {m.tool_call_id for m in history if isinstance(m, ToolMessage)}
    last = history[-1]
    if isinstance(last, AIMessage) and any(tc["id"] not in answered for tc in last.tool_calls):
        history = history[:-1]
    messages = for_model(history) + [HumanMessage(prompts.followup_finalize_instruction())]
    ai: AIMessage = await chat_call("cheap", messages, config,
                                build=lambda m: m.bind_tools(FOLLOWUP_READ_TOOLS + [SUBMIT_FOLLOWUPS], tool_choice=SUBMIT_NAME))
    plan = None
    for tc in ai.tool_calls:
        if tc["name"] == SUBMIT_NAME:
            try:
                plan = _plan_from_args(tc["args"])
                break
            except (ValidationError, TypeError):
                continue
    if plan is None:
        plan = _plan_from_text(str(ai.text))
    if plan is None:
        plan = FollowupPlan(drafts=[])
        emit({"type": "warning", "message": "The agent could not produce any follow-ups this time."})
    else:
        emit({"type": "warning", "message": "The agent did not finish its own plan; these follow-ups are partial, please review them."})
    drafts = _drafts_from_plan(plan, state["candidates"], emit)
    return {"plan": plan.model_dump(), "drafts": drafts, "usage": usage_of(ai)}, f"{count_of(len(drafts), 'draft')} (partial)"


# ── 6. approval (human in the loop) ────────────────────────────────────────────

async def approval(state: FollowupState, config: RunnableConfig):
    """Interrupts with the drafts. On resume LangGraph re-runs this node from the top, so the started and
    awaiting_approval events are emitted only when the interrupt actually fires (the first pass)."""
    emit = get_stream_writer()
    drafts = state["drafts"]
    try:
        answer = interrupt({"type": "followup_approval", "drafts": drafts})
    except GraphInterrupt:
        emit({"type": "node", "node": "approval", "status": "started"})
        emit({"type": "awaiting_approval", "drafts": drafts})
        raise

    started = time.perf_counter()
    raw = answer.get("decisions") if isinstance(answer, dict) else answer
    request = FollowupApproveRequest.model_validate(
        {"decisions": [d.model_dump() if hasattr(d, "model_dump") else d for d in raw or []]})
    approvals = approvals_for(drafts, request.decisions)
    tally = {k: sum(1 for a in approvals if a["decision"] == k) for k in ("approve", "edit", "reject")}
    emit({"type": "node", "node": "approval", "status": "finished",
          "summary": f"{tally['approve']} approved, {tally['edit']} edited, {tally['reject']} rejected"})
    return {"approvals": approvals, "usage": {"latency_ms_by_node": {"approval": round((time.perf_counter() - started) * 1000)}}}


def approvals_for(drafts: list[dict], decisions) -> list[dict]:
    """One approval per draft from the reviewer's decisions (objects or dicts). A draft nobody decided on counts as rejected."""
    by_id = {}
    for d in decisions:
        d = d.model_dump() if hasattr(d, "model_dump") else d
        by_id.setdefault(d["draft_id"], d)
    return [{"draft_id": draft["id"], "decision": (by_id.get(draft["id"]) or {}).get("decision", "reject"),
             "message": (by_id.get(draft["id"]) or {}).get("message")} for draft in drafts]


# ── 7. send (writes, after approval) ───────────────────────────────────────────

class SendFailed(Exception):
    """Some approved messages could not be posted. The ones that were posted stay posted (and are counted on the run)."""


def chat_text(message: str, recipient: str) -> str:
    """The message with an @mention of its recipient at the front, unless it already has one."""
    message = message.strip()
    return message if f"@{recipient}".lower() in message.lower() else f"@{recipient} {message}"


def _message_ref(company_id: str, run_id: str, draft_id: str):
    # The id is fixed per run and draft, so a repeated send finds its own message instead of posting another
    return db.collection("companies").document(company_id).collection("messages").document(f"followup_{run_id}_{draft_id}")


def _post(company_id: str, run_id: str, draft: dict, candidate: dict, text: str, now: datetime) -> tuple[bool, str | None]:
    """Post one message and stamp its task in a single batch. Returns (posted, why not). A message that this run
    already posted counts as posted and is not written again."""
    message_ref = _message_ref(company_id, run_id, draft["id"])
    if message_ref.get().exists:
        return True, None
    task_ref = db.collection("tasks").document(draft["task_id"])
    snap = task_ref.get()
    task = snap.to_dict() if snap.exists else None
    if task is None or task.get("companyId") != company_id:
        return False, "the task no longer exists"
    if analytics.is_done(task) or task.get("validated") == "rejected":
        return False, "the task is already closed"
    last = _aware(task.get("lastFollowupAt"))
    if last and last > now - timedelta(days=FOLLOWUP_COOLDOWN_DAYS):
        return False, f"it was followed up on {last.date().isoformat()}, inside the {FOLLOWUP_COOLDOWN_DAYS}-day pause"
    updates = {"lastFollowupAt": now}
    if draft["action"] == "escalate":
        updates["escalated_to"] = candidate["manager_name"]
    batch = db.batch()
    batch.set(message_ref, {**CHAT_SENDER, "text": text, "createdAt": admin_firestore.SERVER_TIMESTAMP, "taskId": draft["task_id"]})
    batch.update(task_ref, updates)
    batch.commit()
    return True, None


def _record_posted(company_id: str, run_id: str, posted: int) -> None:
    """Keep the run's `posted` count current, so it is right even when a later message fails. Best effort."""
    if not run_id:
        return
    try:
        db.collection("companies").document(company_id).collection("followupRuns").document(run_id).update({"posted": posted})
    except Exception as exc:
        log.debug("Could not record the posted count of run %s: %s", run_id, describe_exc(exc))


def send_approved(company_id: str, run_id: str, drafts: list[dict], candidates: list[dict], approvals: list[dict]) -> dict:
    """Post the approved and edited messages of `drafts` (sync: Firestore). One message failing does not stop the others.
    Returns {"posted", "skipped", "failed", "notes"}, notes being what to tell the reviewer."""
    by_task = {c["task_id"]: c for c in candidates}
    decisions = {a["draft_id"]: a for a in approvals}
    now = datetime.now(timezone.utc)
    result = {"posted": 0, "skipped": 0, "failed": 0, "notes": []}
    for draft in drafts:
        decision = decisions.get(draft["id"], {})
        if draft["action"] == "wait" or decision.get("decision") not in ("approve", "edit"):
            continue
        message = (decision.get("message") if decision["decision"] == "edit" else draft["message"]) or ""
        candidate = by_task.get(draft["task_id"])
        title = draft["task_title"]
        if not message.strip():
            result["notes"].append(f"'{title}' was not posted: the edited message was empty.")
            result["skipped"] += 1
            continue
        if candidate is None:
            result["notes"].append(f"'{title}' was not posted: its details are missing.")
            result["failed"] += 1
            continue
        recipient = candidate["manager_name"] if draft["action"] == "escalate" else candidate["assignee_name"]
        try:
            ok, why = _post(company_id, run_id, draft, candidate, chat_text(message, recipient), now)
        except Exception as exc:
            log.warning("Could not post the follow-up for task %s: %s", draft["task_id"], describe_exc(exc))
            result["notes"].append(f"'{title}' could not be posted ({type(exc).__name__}).")
            result["failed"] += 1
            continue
        if ok:
            result["posted"] += 1
            _record_posted(company_id, run_id, result["posted"])
        else:
            result["notes"].append(f"'{title}' was not posted: {why}.")
            result["skipped"] += 1
    return result


def failure_text(result: dict, total: int) -> str:
    return f"{result['failed']} of {total} approved messages could not be posted ({result['posted']} were). Approve again to retry the rest."


@instrumented("send")
async def send(state: FollowupState, config: RunnableConfig, emit):
    result = await asyncio.to_thread(send_approved, state["company_id"], state.get("run_id", ""), state["drafts"],
                                     state["candidates"], state.get("approvals", []))
    for note in result["notes"]:
        emit({"type": "warning", "message": note})
    if result["failed"]:
        raise SendFailed(failure_text(result, result["posted"] + result["failed"]))
    return {"posted": result["posted"]}, f"Posted {result['posted']}" + (f", skipped {result['skipped']}" if result["skipped"] else "")


# ── graph ──────────────────────────────────────────────────────────────────────

def _after_gather(state: FollowupState) -> str:
    return "decide" if state.get("candidates") else END


def _after_decide(state: FollowupState) -> str:
    calls = state["messages"][-1].tool_calls
    if any(tc["name"] == SUBMIT_NAME for tc in calls):
        return "plan_ready"
    if calls and state.get("tool_calls_used", 0) <= MAX_TOOL_CALLS:
        return "tools"
    return "finalize"


def _after_tools(state: FollowupState) -> str:
    return "decide" if _budget_left(state) else "finalize"


def _after_drafts(state: FollowupState) -> str:
    """Approval only when at least one draft would post something: all-wait runs have nothing to approve."""
    return "approval" if any(d["action"] != "wait" for d in state.get("drafts", [])) else END


def _after_plan_ready(state: FollowupState) -> str:
    if state.get("plan") is not None:
        return _after_drafts(state)
    return "decide" if _budget_left(state) else "finalize"


def build_followup_graph(*, checkpointer=None, store=None):
    """Compile the graph. Defaults to the process-wide checkpointer and store from agent.memory."""
    graph = StateGraph(FollowupState)
    for node in (gather, decide, tools, plan_ready, finalize, approval, send):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "gather")
    graph.add_conditional_edges("gather", _after_gather, ["decide", END])
    graph.add_conditional_edges("decide", _after_decide, ["plan_ready", "tools", "finalize"])
    graph.add_conditional_edges("tools", _after_tools, ["decide", "finalize"])
    graph.add_conditional_edges("plan_ready", _after_plan_ready, ["approval", "decide", "finalize", END])
    graph.add_conditional_edges("finalize", _after_drafts, ["approval", END])
    graph.add_edge("approval", "send")
    graph.add_edge("send", END)
    return graph.compile(checkpointer=get_checkpointer() if checkpointer is None else checkpointer,
                         store=get_store() if store is None else store)


_graph, _graph_memory = None, None


def get_followup_graph():
    """The shared compiled graph, rebuilt when the process-wide checkpointer or store was replaced (app startup or
    shutdown), so it never holds a closed one."""
    global _graph, _graph_memory
    memory = (get_checkpointer(), get_store())
    if _graph is None or _graph_memory != memory:
        _graph, _graph_memory = build_followup_graph(), memory
    return _graph


def reset_followup_graph() -> None:
    global _graph, _graph_memory
    _graph = _graph_memory = None
