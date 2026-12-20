"""State shared by the nodes of the meeting graph. Everything in it is plain JSON-able data (it is checkpointed)."""
from typing import Annotated

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages
from typing_extensions import TypedDict

USAGE_COUNTERS = ("llm_calls", "input_tokens", "output_tokens", "tool_calls")


def merge_usage(left: dict | None, right: dict | None) -> dict:
    """Reducer: add the counters and add latency per node."""
    left, right = left or {}, right or {}
    merged = {k: left.get(k, 0) + right.get(k, 0) for k in USAGE_COUNTERS}
    latency = dict(left.get("latency_ms_by_node", {}))
    for node, ms in right.get("latency_ms_by_node", {}).items():
        latency[node] = latency.get(node, 0) + ms
    merged["latency_ms_by_node"] = latency
    return merged


class MeetingState(TypedDict, total=False):
    # Inputs
    meeting_id: str
    company_id: str
    user_uid: str                      # who uploaded the meeting
    approver_uid: str                  # who approved the plan (set when the run resumes)
    approver_name: str
    meeting_title: str
    meeting_date: str                  # ISO 8601
    transcript: str
    participants: list[dict]           # {name, role}
    roster: list[dict]                 # {uid, name, role, managerId?, jobTitle?}
    team_manager_id: str | None
    # Guard
    injection_warnings: list[str]
    preloaded_knowledge: str
    # Extract
    extraction: dict                   # ExtractionResult dump
    # Planner
    messages: Annotated[list[AnyMessage], add_messages]
    rounds: int
    tool_calls_used: int
    plan: dict                         # ActionPlan dump
    plan_partial: bool
    # Score
    scored_actions: list[dict]         # ScoredAction, see API_CONTRACT.md
    audit: dict                        # {summary, findings, passed, completed}
    # Approval and execution
    approvals: list[dict]
    results: dict                      # {created, updated, decisions, risks, tasks}
    lessons_saved: list[dict]
    mom: str
    usage: Annotated[dict, merge_usage]


class FollowupState(TypedDict, total=False):
    """State of the follow-up graph (agent/followup_graph.py). Plain JSON-able data, like MeetingState."""
    company_id: str
    run_id: str
    scope_uid: str | None              # a manager's run only covers the tasks that manager may manage
    candidates: list[dict]             # see followup_graph.find_candidates
    messages: Annotated[list[AnyMessage], add_messages]
    rounds: int
    tool_calls_used: int
    plan: dict                         # FollowupPlan dump, once accepted
    drafts: list[dict]                 # the UI draft shape (API_CONTRACT.md)
    approvals: list[dict]              # {draft_id, decision, message}
    posted: int
    usage: Annotated[dict, merge_usage]
