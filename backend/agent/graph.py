"""The meeting agent as a LangGraph graph.

guard -> extract -> planner <-> tools -> plan_ready (or finalize) -> score -> approval -> execute -> learn -> summarize

* `planner` is the agent: the LLM decides which read tools to call (in parallel, batched), within a
  step budget, and ends by calling `submit_plan`. It has no write tools.
* `score` is where the output guardrails live: every owner, date, quote and task reference the model
  produced is re-checked in plain Python.
* `approval` interrupts the graph. Nothing is written before a human resumes it with their decisions.
* Nodes push UI events with the stream writer (`{"type": "node" | "tool_call" | ...}`, no seq/ts: the run
  service stamps those). Token streaming of `summarize` comes from `stream_mode="messages"`.
"""
import asyncio
import copy
import json
import logging
import time
import uuid
from datetime import date, datetime
from functools import wraps

from firebase_admin import firestore as admin_firestore
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.tools import StructuredTool
from langgraph.config import get_stream_writer
from langgraph.errors import GraphInterrupt
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from langgraph.runtime import get_runtime
from langgraph.types import interrupt
from pydantic import ValidationError

from agent import actions as act
from agent import deterministic as det
from agent import documents
from agent import prompts
from agent.guardrails import length_warning, scan_injection, truncate_transcript, wrap_untrusted
from agent.llm import describe_exc, get_runnable, key_index_of, model_name, served_model_of
from agent.memory import get_checkpointer, get_store, knowledge_ns, lessons_ns
from agent.schemas import ActionPlan, ApproveRequest, ExtractionResult, LessonList
from agent.state import MeetingState, merge_usage
from agent.tools import READ_TOOLS, _knowledge_entry
import telemetry
from firebase_config import db

log = logging.getLogger(__name__)

MAX_ROUNDS = 6
MAX_TOOL_CALLS = 15
RECURSION_LIMIT = 40

UNGROUNDED_LIMIT = 0.3        # retry extraction when more than this share of quotes is not in the transcript
TOOL_RESULT_KEEP_ROUNDS = 2   # older tool results are shortened for the model
TOOL_RESULT_TRIMMED_CHARS = 500
REASON_MAX = 300              # PlannedAction.reason
SUBMIT_PLAN_NAME = "submit_plan"
NOT_A_MEMBER = "Owner is not a member of the company"
NO_DECISION = "The agent did not reach a decision for this item"


def run_config(thread_id: str) -> dict:
    return {"configurable": {"thread_id": thread_id}, "recursion_limit": RECURSION_LIMIT}


def _submit_plan(**_kwargs) -> str:   # never executed: the graph reads the arguments from the model's tool call
    return "Plan submitted"


SUBMIT_PLAN = StructuredTool.from_function(
    func=_submit_plan, name=SUBMIT_PLAN_NAME, args_schema=ActionPlan,
    description="Submit the final plan: one action for every extracted item. Call this exactly once, when you are done.")


def _approver_uid(state: MeetingState) -> str:
    """Who approved the plan (the resume supplies it), else whoever uploaded the meeting."""
    return state.get("approver_uid") or state.get("user_uid", "")


def _approver_name(state: MeetingState) -> str:
    """The display name stored as a task's `validatedBy` (as everywhere else in the app)."""
    return state.get("approver_name") or _approver_uid(state)


def tool_error_text(exc: Exception) -> str:
    return f"Error: {type(exc).__name__}: {str(exc)[:200]}"


TOOL_NODE = ToolNode(READ_TOOLS, handle_tool_errors=tool_error_text)


# ── helpers ────────────────────────────────────────────────────────────────────

def count_of(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def usage_of(*messages) -> dict:
    """Usage delta for the LLM calls that produced `messages` (raw AIMessages)."""
    delta = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0}
    for m in messages:
        delta["llm_calls"] += 1
        meta = getattr(m, "usage_metadata", None) or {}
        delta["input_tokens"] += meta.get("input_tokens", 0)
        delta["output_tokens"] += meta.get("output_tokens", 0)
    return delta


def instrumented(name: str):
    """Wrap a node `fn(state, config, emit) -> (update, summary)` with started/finished events and latency."""
    def decorate(fn):
        @wraps(fn)
        async def node(state: MeetingState, config: RunnableConfig):
            emit = get_stream_writer()
            emit({"type": "node", "node": name, "status": "started"})
            started = time.perf_counter()
            with telemetry.node_span(name, state.get("meeting_id")):
                update, summary = await fn(state, config, emit)
            ms = round((time.perf_counter() - started) * 1000)
            update["usage"] = merge_usage(update.get("usage"), {"latency_ms_by_node": {name: ms}})
            emit({"type": "node", "node": name, "status": "finished", "summary": summary})
            return update
        node.__name__ = name
        return node
    return decorate


async def chat_call(tier: str, payload, config: RunnableConfig, build=None):
    """Every model call goes through here: the key pool, inside a `gen_ai.chat` span that records tokens and key index."""
    with telemetry.llm_span(model_name(tier), tier) as span:
        out = await get_runnable(tier, build=build).ainvoke(payload, config)
        raw = out.get("raw") if isinstance(out, dict) else out
        usage = usage_of(raw)
        telemetry.record_llm_result(span, usage["input_tokens"] if raw is not None else None,
                                    usage["output_tokens"] if raw is not None else None, key_index_of(out),
                                    served_model_of(out))
        return out


async def _structured(tier: str, schema, messages: list, config: RunnableConfig) -> dict:
    """One structured-output call; returns {"raw": AIMessage, "parsed": obj | None, "parsing_error": exc | None}."""
    return await chat_call(tier, messages, config, build=lambda m: m.with_structured_output(schema, include_raw=True))


def _initial_messages(state: MeetingState) -> list:
    return [SystemMessage(prompts.planner_system(MAX_ROUNDS, MAX_TOOL_CALLS)),
            HumanMessage(prompts.planner_user(state["extraction"]["items"], state.get("roster", []),
                                                state.get("preloaded_knowledge", ""), state.get("meeting_date", "")))]


def for_model(messages: list) -> list:
    """The copy of the history sent to the model: tool results are marked as untrusted data, and results
    older than the latest rounds are shortened. The state keeps the full messages."""
    rounds = [i for i, m in enumerate(messages) if isinstance(m, AIMessage) and m.tool_calls]
    keep_from = rounds[-TOOL_RESULT_KEEP_ROUNDS] if len(rounds) >= TOOL_RESULT_KEEP_ROUNDS else 0
    out = []
    for i, m in enumerate(messages):
        if isinstance(m, ToolMessage):
            content = m.content if isinstance(m.content, str) else json.dumps(m.content, default=str)
            if i < keep_from and len(content) > TOOL_RESULT_TRIMMED_CHARS:
                content = content[:TOOL_RESULT_TRIMMED_CHARS] + "...[older result shortened]"
            m = m.model_copy(update={"content": wrap_untrusted("tool_result", content)})
        out.append(m)
    return out


def _plan_from_args(args: dict) -> ActionPlan:
    """Validate submit_plan arguments, shortening an overlong `reason` instead of rejecting the whole plan."""
    args = copy.deepcopy(args)
    for action in args.get("actions") or []:
        if isinstance(action, dict) and isinstance(action.get("reason"), str) and len(action["reason"]) > REASON_MAX:
            action["reason"] = action["reason"][:REASON_MAX - 1].rstrip() + "…"
    return ActionPlan.model_validate(args)


def errors_text(exc: Exception) -> str:
    if isinstance(exc, ValidationError):
        return "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())[:500]
    return str(exc)[:500]


def _budget_left(state: MeetingState) -> bool:
    return state.get("rounds", 0) < MAX_ROUNDS


# ── 1. guard ───────────────────────────────────────────────────────────────────

@instrumented("guard")
async def guard(state: MeetingState, config: RunnableConfig, emit):
    full = state.get("transcript", "")
    transcript = truncate_transcript(full)
    too_long = length_warning(full)   # its own warning: not one of the injection warnings
    if too_long:
        emit({"type": "warning", "message": too_long})
    warnings = scan_injection(transcript)
    for message in warnings:
        emit({"type": "warning", "message": message})

    store, company_id = get_runtime().store, state["company_id"]
    query = transcript[:2000]
    knowledge = [h for h in await store.asearch(knowledge_ns(company_id), query=query, limit=8)
                 if not h.value.get("alias_of")][:8]
    lessons = await store.asearch(lessons_ns(company_id), query=query, limit=5)
    lines = [f"- {h.value.get('term', h.key)} ({h.value.get('kind', 'other')}): {h.value.get('meaning', h.value.get('text', ''))}"
             for h in knowledge]
    lines += [f"- Lesson: {h.value.get('text', '')}" for h in lessons]
    try:
        passages = await documents.best_passages(store, company_id, query)
    except Exception as exc:   # the planner can still look documents up itself
        log.warning("Loading document passages failed: %s", describe_exc(exc))
        passages = []
    lines += [f"- From the file '{p['file']}': {p['text']}" for p in passages]

    summary = f"Loaded {len(knowledge)} knowledge {'entry' if len(knowledge) == 1 else 'entries'} and {count_of(len(lessons), 'lesson')}"
    if passages:
        summary += f", {count_of(len(passages), 'document passage')}"
    if warnings:
        summary += f"; {count_of(len(warnings), 'injection warning')}"
    if too_long:
        summary += "; transcript too long, the end was not read"
    return {"transcript": transcript, "injection_warnings": warnings, "preloaded_knowledge": "\n".join(lines)}, summary


# ── 2. extract ─────────────────────────────────────────────────────────────────

def _assess_extraction(out: dict, transcript: str) -> tuple[ExtractionResult | None, float, str]:
    """(parsed result, share of ungrounded quotes, problem to tell the model, '' when fine)."""
    parsed = out.get("parsed")
    if out.get("parsing_error") is not None or parsed is None:
        return None, 1.0, f"the output did not match the required schema ({str(out.get('parsing_error'))[:300]})"
    bad = det.ungrounded_indexes(parsed.items, transcript)
    share = len(bad) / len(parsed.items) if parsed.items else 0.0
    if share > UNGROUNDED_LIMIT:
        listing = "; ".join(f"#{i} '{parsed.items[i].title}' (quote: \"{parsed.items[i].evidence_quote[:120]}\")" for i in bad)
        return parsed, share, f"these items have an evidence_quote that does not appear in the transcript: {listing}"
    return parsed, share, ""


@instrumented("extract")
async def extract(state: MeetingState, config: RunnableConfig, emit):
    transcript = state["transcript"]
    messages = [SystemMessage(prompts.extraction_system()),
                HumanMessage(prompts.extraction_user(transcript, state.get("participants", []), state.get("meeting_date", "")))]
    out = await _structured("main", ExtractionResult, messages, config)
    raws = [out.get("raw")]
    best, share, problem = _assess_extraction(out, transcript)
    if problem:
        retry = await _structured("main", ExtractionResult, messages + [HumanMessage(prompts.extraction_retry(problem))], config)
        raws.append(retry.get("raw"))
        again, again_share, again_problem = _assess_extraction(retry, transcript)
        if again is not None and (best is None or again_share < share):
            best, problem = again, again_problem
        if best is None:
            raise ValueError(f"The model did not return a usable extraction: {again_problem}")
        if problem:
            emit({"type": "warning", "message": "Some evidence quotes could not be found in the transcript; they are flagged for review."})

    counts = {t: sum(1 for i in best.items if i.type == t) for t in ("task", "decision", "risk")}
    summary = f"Found {count_of(counts['task'], 'task')}, {count_of(counts['decision'], 'decision')}, {count_of(counts['risk'], 'risk')}"
    return {"extraction": best.model_dump(), "usage": usage_of(*[r for r in raws if r is not None])}, summary


# ── 3-6. planner (the agent), tools, plan_ready, finalize ────────────────────

@instrumented("planner")
async def planner(state: MeetingState, config: RunnableConfig, emit):
    history = list(state.get("messages") or [])
    new = [] if history else _initial_messages(state)
    ai: AIMessage = await chat_call("main", for_model(history + new), config, build=lambda m: m.bind_tools(READ_TOOLS + [SUBMIT_PLAN]))
    if any(not tc.get("id") for tc in ai.tool_calls):   # ToolNode and the history need an id on every call
        ai = ai.model_copy(update={"tool_calls": [{**tc, "id": tc.get("id") or f"call_{uuid.uuid4().hex[:12]}"} for tc in ai.tool_calls]})

    rounds, used = state.get("rounds", 0) + 1, state.get("tool_calls_used", 0)
    read_calls = [tc for tc in ai.tool_calls if tc["name"] != SUBMIT_PLAN_NAME]
    submitted = len(read_calls) < len(ai.tool_calls)
    used += len(read_calls)
    if submitted:
        summary = f"Round {rounds}: submitted the plan"
    elif not read_calls:
        summary = f"Round {rounds}: stopped without submitting a plan"
    elif used > MAX_TOOL_CALLS:
        summary = f"Round {rounds}: tool budget exceeded ({used} > {MAX_TOOL_CALLS})"
    else:
        for tc in read_calls:
            emit({"type": "tool_call", "call_id": tc["id"], "tool": tc["name"], "args": tc["args"]})
        summary = f"Round {rounds}: {count_of(len(read_calls), 'tool call')} ({', '.join(tc['name'] for tc in read_calls)})"
    return {"messages": new + [ai], "rounds": rounds, "tool_calls_used": used, "usage": usage_of(ai)}, summary


@instrumented("tools")
async def tools(state: MeetingState, config: RunnableConfig, emit):
    out = await TOOL_NODE.ainvoke(state, config)
    results = [m for m in out["messages"] if isinstance(m, ToolMessage)]
    for m in results:
        emit({"type": "tool_result", "call_id": m.tool_call_id, "tool": m.name,
              "ok": m.status != "error", "summary": str(m.content)[:300]})
    failed = sum(1 for m in results if m.status == "error")
    summary = f"Ran {count_of(len(results), 'tool')}" + (f", {failed} failed" if failed else "")
    return {"messages": out["messages"], "usage": {"tool_calls": len(results)}}, summary


@instrumented("plan_ready")
async def plan_ready(state: MeetingState, config: RunnableConfig, emit):
    ai = next(m for m in reversed(state["messages"]) if isinstance(m, AIMessage))
    call = next(tc for tc in ai.tool_calls if tc["name"] == SUBMIT_PLAN_NAME)
    n_items = len(state["extraction"]["items"])

    def replies(text: str, status: str) -> list[ToolMessage]:
        return [ToolMessage(content=text if tc is call else "Not run: call submit_plan on its own once you have what you need.",
                            tool_call_id=tc["id"], name=tc["name"], status=status if tc is call else "error")
                for tc in ai.tool_calls]

    try:
        plan = _plan_from_args(call["args"])
        bad = sorted({a.item_index for a in plan.actions if not 0 <= a.item_index < n_items})
        if bad:
            raise ValueError(f"item_index {bad} does not exist; valid indexes are 0 to {n_items - 1}")
    except (ValidationError, ValueError, TypeError) as exc:
        problem = errors_text(exc)
        if _budget_left(state):   # let the model fix it; otherwise finalize handles it (and drops this unanswered call)
            return {"messages": replies(f"Plan rejected: {problem}. Fix it and call submit_plan again.", "error")}, f"Plan rejected: {problem[:120]}"
        return {}, "Plan rejected and no rounds left"
    return {"plan": plan.model_dump(), "messages": replies("Plan accepted", "success")}, f"Plan with {count_of(len(plan.actions), 'action')}"


def _plan_from_text(text: str) -> ActionPlan | None:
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
async def finalize(state: MeetingState, config: RunnableConfig, emit):
    """Fallback when the agent ran out of budget or stopped without a plan. It reuses the planner tool set with the
    choice forced to submit_plan, so the history keeps the format the model already accepted and the plan arrives as
    a tool call (a structured-output call would answer with JSON text instead, and a validation error would lose it)."""
    history = list(state.get("messages") or []) or _initial_messages(state)
    answered = {m.tool_call_id for m in history if isinstance(m, ToolMessage)}
    last = history[-1]
    if isinstance(last, AIMessage) and any(tc["id"] not in answered for tc in last.tool_calls):
        history = history[:-1]
    messages = for_model(history) + [HumanMessage(prompts.finalize_instruction())]
    ai: AIMessage = await chat_call("main", messages, config,
                                build=lambda m: m.bind_tools(READ_TOOLS + [SUBMIT_PLAN], tool_choice=SUBMIT_PLAN_NAME))

    plan = None
    for tc in ai.tool_calls:
        if tc["name"] == SUBMIT_PLAN_NAME:
            try:
                plan = _plan_from_args(tc["args"])
                break
            except (ValidationError, TypeError):
                continue
    if plan is None:
        plan = _plan_from_text(str(ai.text))
    if plan is None:   # every item then gets the flagged default in score
        plan = ActionPlan(actions=[], summary="The agent could not produce a plan; defaults were used.")
    emit({"type": "warning", "message": "The agent did not finish its own plan; this is a partial plan, please review it carefully."})
    return {"plan": plan.model_dump(), "plan_partial": True, "usage": usage_of(ai)}, f"Partial plan with {count_of(len(plan.actions), 'action')}"


# ── 7. score (deterministic output guardrails) ─────────────────────────────────

def _is_unspecified(text: str | None) -> bool:
    return (text or "").strip().lower() in det.UNSPECIFIED | {"unassigned"}


async def _load_tasks(task_ids: set[str]) -> dict[str, dict | None]:
    def load():
        out = {}
        for task_id in task_ids:
            snap = db.collection("tasks").document(task_id).get()
            out[task_id] = snap.to_dict() if snap.exists else None
        return out
    return await asyncio.to_thread(load)


async def _knowledge_used(store, company_id: str, terms: list[str]) -> list[dict]:
    used = []
    for term in terms:
        entry = await _knowledge_entry(store, company_id, det.normalize_term(term))
        if entry:
            used.append({"term": entry["term"], "meaning": entry["meaning"]})
    return used


@instrumented("score")
async def score(state: MeetingState, config: RunnableConfig, emit):
    items, roster, transcript = state["extraction"]["items"], state.get("roster", []), state["transcript"]
    meeting_dt = datetime.fromisoformat(state["meeting_date"])
    held_on = meeting_dt.date().isoformat()
    store, company_id = get_runtime().store, state["company_id"]
    planned: dict[int, dict] = {}
    for a in (state.get("plan") or {}).get("actions", []):
        planned.setdefault(a["item_index"], a)   # the first action for an item wins
    tasks = await _load_tasks({a["task_id"] for a in planned.values() if a.get("task_id")})

    scored = []
    for i, item in enumerate(items):
        plan = planned.get(i)
        is_task = item["type"] == "task"
        kind = plan["kind"] if plan and is_task else "create"
        reasons: list[str] = []
        owner_uid = owner_name = deadline = None
        candidates: list[dict] = []
        confidence = breakdown = None
        deadline_text = item["deadline_text"]
        grounded = det.quote_in_transcript(item["evidence_quote"], transcript)

        task_id = existing_title = None
        if kind in ("update", "skip"):
            existing = tasks.get(plan.get("task_id")) if plan.get("task_id") else None
            if existing and existing.get("companyId") == company_id and det.in_team_scope(existing, state.get("team_manager_id")):
                task_id, existing_title = plan["task_id"], existing.get("title")
            else:
                kind = "create"
                reasons.append("Referenced task not found")

        if is_task:
            assigned = plan["owner_name"] if plan and not _is_unspecified(plan["owner_name"]) else item["owner_name"]
            said = det.resolve_owner(item["owner_name"], roster)
            candidates = [] if said else det.owner_candidates(item["owner_name"], roster)
            if candidates:   # the meeting's own words are ambiguous: the planner's guess does not settle it
                assigned, member = item["owner_name"], None
            else:
                member = det.resolve_owner(assigned, roster) or said
                if member is None:
                    candidates = det.owner_candidates(assigned, roster)
            owner_named = not _is_unspecified(assigned)
            owner_uid = member["uid"] if member else None
            owner_name = member["name"] if member else (assigned.strip() if owner_named else None)

            for text in ([plan["deadline_text"]] if plan and not _is_unspecified(plan["deadline_text"]) else []) + [item["deadline_text"]]:
                deadline = det.resolve_deadline(text, meeting_dt)
                if deadline:
                    deadline_text = text
                    break
            breakdown = det.confidence_breakdown(
                title=item["title"], description=item["description"], owner_resolved=member is not None,
                owner_named=owner_named, owner_stated=said is not None,
                deadline_resolved=deadline is not None, grounded=grounded)
            confidence = float(sum(breakdown.values()))

            if candidates and kind != "skip":
                reasons.append(f'Not sure who "{owner_name}" is: pick the owner')
            elif kind in ("create", "clarify") and member is None:
                reasons.append(NOT_A_MEMBER)
            if kind != "skip" and deadline and deadline < held_on:
                reasons.append("Deadline is before the meeting date")
            if kind in ("create", "clarify") and confidence < 50:
                reasons.append(f"Low confidence ({int(confidence)}/100)")

        if plan is None:
            reasons.append(NO_DECISION)
        if not grounded:
            kind = "clarify"
            reasons.append("Evidence quote not found in transcript")
        if kind == "clarify" and not reasons:
            reasons.append(plan["reason"] if plan else "The agent needs a person to decide")
        if kind in ("create", "clarify"):
            task_id = existing_title = None

        scored.append({
            "id": f"a{i}", "kind": kind, "item_index": i, "item_type": item["type"],
            "title": item["title"], "description": item["description"],
            "owner_uid": owner_uid, "owner_name": owner_name, "deadline": deadline, "deadline_text": deadline_text,
            "owner_candidates": [] if kind == "skip" else
                                [{"uid": m["uid"], "name": m.get("name", ""), "job_title": m.get("jobTitle", "")} for m in candidates],
            "task_id": task_id, "existing_task_title": existing_title,
            "reason": plan["reason"] if plan else "Not covered by the agent's plan; created by default.",
            "evidence_quote": item["evidence_quote"], "speaker": item["speaker"],
            "knowledge_used": await _knowledge_used(store, company_id, plan.get("knowledge_used", [])) if plan else [],
            "confidence": confidence, "confidence_breakdown": breakdown,
            "needs_review": bool(reasons), "review_reason": "; ".join(reasons),
            "grounded": grounded, "decision": None,
        })

    # Exact checks over the tasks that would be created
    creating = [a for a in scored if a["item_type"] == "task" and a["kind"] in ("create", "clarify")]
    findings = det.automated_audit_checks(
        [{"title": a["title"], "deadline_date": a["deadline"], "owner_uid": a["owner_uid"],
          "assigned_to": a["owner_name"] or "unassigned"} for a in creating], meeting_dt)
    for f in findings:
        target = creating[f["task_index"]]
        f["task_title"], f["action_id"] = target["title"], target["id"]
        if f["severity"] != "info" and f["category"] != "deadline" and f["message"] not in target["review_reason"]:
            target["needs_review"] = True
            target["review_reason"] = "; ".join(r for r in (target["review_reason"], f["message"]) if r)
    warnings = sum(1 for f in findings if f["severity"] != "info")
    audit = {"summary": f"{count_of(warnings, 'warning')} found" if warnings else "No issues found",
             "findings": findings, "passed": warnings == 0, "completed": True}

    by_kind: dict[str, int] = {}
    for a in scored:
        by_kind[a["kind"]] = by_kind.get(a["kind"], 0) + 1
    summary = f"{count_of(len(scored), 'action')}" + (": " + ", ".join(f"{n} {k}" for k, n in by_kind.items()) if scored else "")
    return {"scored_actions": scored, "audit": audit}, summary


# ── 8. approval (human in the loop) ────────────────────────────────────────────

async def approval(state: MeetingState, config: RunnableConfig):
    """Interrupts with the plan. On resume LangGraph re-runs this node from the top, so the started and
    awaiting_approval events are emitted only when the interrupt actually fires (the first pass)."""
    emit = get_stream_writer()
    plan = {"actions": state["scored_actions"]}
    try:
        answer = interrupt({"type": "approval", "plan": plan})
    except GraphInterrupt:
        emit({"type": "node", "node": "approval", "status": "started"})
        emit({"type": "awaiting_approval", "plan": plan})
        raise

    started = time.perf_counter()
    raw = answer.get("decisions") if isinstance(answer, dict) else answer
    request = ApproveRequest.model_validate(
        {"decisions": [d.model_dump() if hasattr(d, "model_dump") else d for d in raw or []]})
    by_id = {}
    for d in request.decisions:
        by_id.setdefault(d.action_id, d)

    approvals, scored = [], []
    for a in state["scored_actions"]:
        d = by_id.get(a["id"])   # an action nobody decided on counts as rejected
        verdict = {"approve": "approved", "reject": "rejected", "edit": "edited"}[d.decision] if d else "rejected"
        approvals.append({"action_id": a["id"], "decision": d.decision if d else "reject",
                          "edits": d.edits.model_dump(exclude_none=True) if d and d.edits else None,
                          "reason": d.reason if d else ""})
        scored.append({**a, "decision": verdict})
    tally = {v: sum(1 for a in scored if a["decision"] == v) for v in ("approved", "edited", "rejected")}
    summary = f"{tally['approved']} approved, {tally['edited']} edited, {tally['rejected']} rejected"
    emit({"type": "node", "node": "approval", "status": "finished", "summary": summary})
    return {"approvals": approvals, "scored_actions": scored,
            "usage": {"latency_ms_by_node": {"approval": round((time.perf_counter() - started) * 1000)}}}


# ── 9. execute (writes, after approval) ────────────────────────────────────────

def _apply_edits(action: dict, edits: dict | None, roster: list[dict], emit) -> dict:
    a = dict(action)
    if not edits:
        return a
    if edits.get("as_task") and a["item_type"] in ("risk", "decision"):
        a["item_type"], a["kind"] = "task", "create"   # the manager decided this is work to assign, not just a record
    if edits.get("title", "").strip():
        a["title"] = edits["title"].strip()
    if edits.get("description") is not None:
        a["description"] = edits["description"]
    if edits.get("owner_uid"):
        member = next((m for m in roster if m["uid"] == edits["owner_uid"]), None)
        if member:
            a["owner_uid"], a["owner_name"] = member["uid"], member["name"]
        else:
            emit({"type": "warning", "message": f"Ignored the owner edit on '{a['title']}': not a member of the company."})
    if edits.get("deadline"):
        try:
            date.fromisoformat(edits["deadline"])
            a["deadline"] = edits["deadline"]
        except ValueError:
            emit({"type": "warning", "message": f"Ignored the deadline edit on '{a['title']}': not a YYYY-MM-DD date."})
    return a


def _unique_title(title: str, meeting_id: str, taken: set[str], emit) -> str:
    """Task ids come from the title, so two tasks with the same title would overwrite each other. Rename the later one."""
    title = title.strip()   # create_task stores the stripped title
    unique, n = title, 1
    while det.task_doc_id(meeting_id, unique) in taken:
        n += 1
        unique = f"{title} ({n})"
    taken.add(det.task_doc_id(meeting_id, unique))
    if unique != title:
        emit({"type": "warning", "message": f"Two approved tasks were both called '{title}'; the second was saved as '{unique}'."})
    return unique


@instrumented("execute")
async def execute(state: MeetingState, config: RunnableConfig, emit):
    store, company_id, meeting_id = get_runtime().store, state["company_id"], state["meeting_id"]
    roster, items = state.get("roster", []), state["extraction"]["items"]
    edits_of = {a["action_id"]: a["edits"] for a in state.get("approvals", [])}
    approved = [_apply_edits(a, edits_of.get(a["id"]), roster, emit)
                for a in state["scored_actions"] if a["decision"] in ("approved", "edited")]
    meeting = {"teamManagerId": state.get("team_manager_id")}
    results = {"created": [], "updated": [], "decisions": [], "risks": [], "tasks": []}
    owners: set[str] = set()
    taken: set[str] = set()   # task ids written in this run
    flagged = 0

    for a in approved:
        if a["item_type"] != "task":
            entry = {"title": a["title"], "description": a["description"], "evidence_quote": a["evidence_quote"],
                     "speaker": a["speaker"], "needs_review": a["needs_review"], "review_reason": a["review_reason"]}
            if a["item_type"] == "risk":
                item = items[a["item_index"]]
                entry.update(severity=item.get("severity") or "medium", mitigation=item.get("mitigation", ""))
            results["decisions" if a["item_type"] == "decision" else "risks"].append(entry)
        elif a["kind"] in ("create", "clarify"):   # approving a clarify item means "create it anyway"
            a["title"] = _unique_title(a["title"], meeting_id, taken, emit)
            task_id = await asyncio.to_thread(act.create_task, company_id=company_id, meeting=meeting, meeting_id=meeting_id,
                                              approved_by=_approver_name(state), action={
                "title": a["title"], "description": a["description"], "owner_uid": a["owner_uid"], "owner_name": a["owner_name"],
                "deadline_text": a["deadline_text"], "deadline_date": a["deadline"], "confidence": a["confidence"],
                "confidence_breakdown": a["confidence_breakdown"] or {}, "needs_review": a["needs_review"],
                "review_reason": a["review_reason"], "evidence_quote": a["evidence_quote"], "speaker": a["speaker"]})
            results["created"].append(task_id)
            results["tasks"].append({"title": a["title"], "owner_name": a["owner_name"], "deadline": a["deadline"], "kind": "create"})
            flagged += a["needs_review"]
            if a["owner_uid"]:
                owners.add(a["owner_uid"])
        elif a["kind"] == "update":
            changes = {}
            if a["deadline"]:
                changes.update(deadline=a["deadline"], deadline_date=a["deadline"], deadline_text=a["deadline_text"])
            if a["owner_uid"]:
                changes.update(owner_uid=a["owner_uid"], assigned_to=a["owner_name"])
            try:
                await asyncio.to_thread(act.update_task, company_id=company_id, task_id=a["task_id"], meeting_id=meeting_id,
                                        meeting_title=state.get("meeting_title", ""), changes=changes, note=a["reason"],
                                        by=_approver_uid(state), team_manager_id=state.get("team_manager_id"))
            except ValueError as exc:
                emit({"type": "warning", "message": f"Could not update '{a['existing_task_title'] or a['title']}': {exc}"})
                continue
            results["updated"].append(a["task_id"])
            results["tasks"].append({"title": a["existing_task_title"] or a["title"], "owner_name": a["owner_name"],
                                     "deadline": a["deadline"], "kind": "update"})
            if a["owner_uid"]:
                owners.add(a["owner_uid"])
        # skip: nothing to write

    insights = [{"title": e["title"], "description": e["description"], "type": kind}
                for kind, key in (("decision", "decisions"), ("risk", "risks")) for e in results[key]]
    if insights:
        await act.save_decisions_to_memory(store, company_id, meeting_id, state.get("meeting_title", ""),
                                           state.get("meeting_date", ""), insights)

    update = {"decisions": results["decisions"], "risks": results["risks"], "audit": state.get("audit", {}),
              "flagged_count": flagged, "validation_summary": (state.get("plan") or {}).get("summary", "")}
    if owners:   # whoever was given work can see the meeting
        update["memberUids"] = admin_firestore.ArrayUnion(sorted(owners))
    await asyncio.to_thread(db.collection("meetings").document(meeting_id).update, update)

    summary = (f"Created {count_of(len(results['created']), 'task')}, updated {len(results['updated'])}, "
               f"saved {count_of(len(results['decisions']), 'decision')}")
    if results["risks"]:
        summary += f" and {count_of(len(results['risks']), 'risk')}"
    return {"results": results}, summary


# ── 10. learn ──────────────────────────────────────────────────────────────────

def _corrections(state: MeetingState) -> list[str]:
    """Edits that changed the owner or deadline, and rejections that came with a reason."""
    roster = {m["uid"]: m["name"] for m in state.get("roster", [])}
    actions = {a["id"]: a for a in state["scored_actions"]}
    out = []
    for ap in state.get("approvals", []):
        a, edits = actions[ap["action_id"]], ap.get("edits") or {}
        if ap["decision"] == "edit":
            if edits.get("owner_uid") and edits["owner_uid"] != a["owner_uid"]:
                out.append(f"Task '{a['title']}': owner changed from {a['owner_name'] or 'unassigned'} "
                           f"to {roster.get(edits['owner_uid'], 'someone else')}" + (f" ({ap['reason']})" if ap["reason"] else ""))
            if edits.get("deadline") and edits["deadline"] != a["deadline"]:
                out.append(f"Task '{a['title']}': deadline changed from {a['deadline'] or 'none'} to {edits['deadline']}"
                           + (f" ({ap['reason']})" if ap["reason"] else ""))
        elif ap["decision"] == "reject" and ap["reason"].strip():
            out.append(f"Rejected {a['item_type']} '{a['title']}' (owner {a['owner_name'] or 'unassigned'}): {ap['reason'].strip()}")
    return out


@instrumented("learn")
async def learn(state: MeetingState, config: RunnableConfig, emit):
    corrections = _corrections(state)
    if not corrections:
        return {"lessons_saved": []}, "No corrections to learn from"
    store, saved, raws = get_runtime().store, [], []
    try:
        out = await _structured("cheap", LessonList, [SystemMessage(prompts.learn_system()),
                                                      HumanMessage(prompts.learn_user(corrections))], config)
        raws.append(out.get("raw"))
        if out.get("parsed") is None:
            raise ValueError(f"The lessons did not parse: {out.get('parsing_error')}")
        lessons = out["parsed"].lessons
        for lesson in lessons[:3]:
            stored = await act.save_lesson(store, state["company_id"], lesson, source_meeting_id=state["meeting_id"],
                                           created_by=_approver_uid(state))
            if stored:
                saved.append(stored)
    except Exception as exc:   # the tasks are already saved: learning is best effort
        log.warning("Learning from corrections failed: %s", describe_exc(exc))
        emit({"type": "warning", "message": "Could not learn from the corrections this time."})
    usage = usage_of(*[r for r in raws if r is not None]) if raws else {}
    return {"lessons_saved": saved, "usage": usage}, f"Learned {count_of(len(saved), 'lesson')}"


# ── 11. summarize ──────────────────────────────────────────────────────────────

@instrumented("summarize")
async def summarize(state: MeetingState, config: RunnableConfig, emit):
    results = state.get("results", {})
    messages = [SystemMessage(prompts.summary_system()),
                HumanMessage(prompts.summary_user(state.get("meeting_title", ""), state.get("participants", []),
                                                  results.get("tasks", []), results.get("decisions", []),
                                                  results.get("risks", []), state["transcript"]))]
    try:
        ai = await chat_call("cheap", messages, config)   # plain chat call, so tokens stream in "messages" mode
        mom, usage = str(ai.text).strip(), usage_of(ai)
    except Exception as exc:   # tasks are saved already; the Generate Minutes button can retry later
        log.warning("Minutes generation failed: %s", describe_exc(exc))
        mom, usage = "", {}
        emit({"type": "warning", "message": "Could not write the minutes. The tasks were saved; use Generate Minutes to retry."})
    if mom:
        await asyncio.to_thread(db.collection("meetings").document(state["meeting_id"]).update, {"mom": mom})
    return {"mom": mom, "usage": usage}, f"Wrote the minutes ({len(mom)} characters)" if mom else "Minutes not written"


# ── graph ──────────────────────────────────────────────────────────────────────

def _after_extract(state: MeetingState) -> str:
    return "planner" if state["extraction"]["items"] else "score"


def _after_planner(state: MeetingState) -> str:
    calls = state["messages"][-1].tool_calls
    if any(tc["name"] == SUBMIT_PLAN_NAME for tc in calls):
        return "plan_ready"
    if calls and state.get("tool_calls_used", 0) <= MAX_TOOL_CALLS:
        return "tools"
    return "finalize"


def _after_tools(state: MeetingState) -> str:
    return "planner" if _budget_left(state) else "finalize"


def _after_plan_ready(state: MeetingState) -> str:
    if state.get("plan"):
        return "score"
    return "planner" if _budget_left(state) else "finalize"


def build_meeting_graph(*, checkpointer=None, store=None):
    """Compile the graph. Defaults to the process-wide checkpointer and store from agent.memory."""
    graph = StateGraph(MeetingState)
    for node in (guard, extract, planner, tools, plan_ready, finalize, score, approval, execute, learn, summarize):
        graph.add_node(node.__name__, node)
    graph.add_edge(START, "guard")
    graph.add_edge("guard", "extract")
    graph.add_conditional_edges("extract", _after_extract, ["planner", "score"])
    graph.add_conditional_edges("planner", _after_planner, ["plan_ready", "tools", "finalize"])
    graph.add_conditional_edges("tools", _after_tools, ["planner", "finalize"])
    graph.add_conditional_edges("plan_ready", _after_plan_ready, ["score", "planner", "finalize"])
    graph.add_edge("finalize", "score")
    for a, b in (("score", "approval"), ("approval", "execute"), ("execute", "learn"), ("learn", "summarize"), ("summarize", END)):
        graph.add_edge(a, b)
    return graph.compile(checkpointer=get_checkpointer() if checkpointer is None else checkpointer,
                         store=get_store() if store is None else store)


_graph = None


def get_meeting_graph():
    """The shared compiled graph, built on first use. Call it after `agent.memory.init_memory()` at startup, so
    it picks up the Postgres checkpointer and store; never at import time."""
    global _graph
    if _graph is None:
        _graph = build_meeting_graph()
    return _graph


def reset_meeting_graph() -> None:
    global _graph
    _graph = None
