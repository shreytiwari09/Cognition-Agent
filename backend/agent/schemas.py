"""Structured outputs and request bodies for the meeting agent.

Items are referred to by `item_index`, so the model never re-emits (and can't silently rewrite)
what the extraction step already produced.
"""
from typing import Literal

from pydantic import BaseModel, Field


class ExtractedItem(BaseModel):
    type: Literal["task", "decision", "risk"]
    title: str = Field(description="Short, specific name, e.g. 'Ship pricing page redesign'")
    description: str = ""
    owner_name: str = Field("unknown", description="Person responsible, as named in the transcript, or 'unknown'")
    deadline_text: str = Field("not specified", description="Deadline exactly as said, e.g. 'by Friday', or 'not specified'")
    evidence_quote: str = Field(description="Verbatim words from the transcript that support this item")
    speaker: str = ""
    severity: Literal["high", "medium", "low"] | None = Field(None, description="Risks only: how bad it would be if it happened")
    mitigation: str = Field("", description="Risks only: one concrete step that would reduce the risk")


class ExtractionResult(BaseModel):
    items: list[ExtractedItem]


class PlannedAction(BaseModel):
    item_index: int = Field(description="Index of the extracted item this action is about")
    kind: Literal["create", "update", "skip", "clarify"] = Field(
        description="create: new task. update: this item is about an existing open task. "
                    "skip: it duplicates an existing task. clarify: a person must decide (unknown owner, ambiguous scope)")
    task_id: str | None = Field(None, description="Existing task to update, or the duplicate being skipped. Null for create/clarify")
    owner_name: str = Field("unassigned", description="Exact name from the roster, or 'unassigned'")
    deadline_text: str = Field("not specified", description="Deadline as YYYY-MM-DD when it is relative or tied to a company event with a known date "
                                                                  "(meeting date is the reference); otherwise as said, or 'not specified'")
    reason: str = Field(max_length=300, description="One or two sentences on why this action was chosen, naming what you looked up")
    knowledge_used: list[str] = Field(default_factory=list, description="Company terms (from the knowledge list in the prompt or from a lookup) whose meaning this action relies on")


class ActionPlan(BaseModel):
    actions: list[PlannedAction]
    unknown_terms: list[str] = Field(
        default_factory=list, description="Company-specific terms (acronyms, projects, clients) you could not resolve")
    summary: str = Field("", description="One sentence summarising the plan")


class ActionEdits(BaseModel):
    title: str | None = None
    description: str | None = None
    owner_uid: str | None = None
    deadline: str | None = Field(None, description="ISO date, YYYY-MM-DD")
    as_task: bool | None = Field(None, description="Turn a risk or decision into a task (so it can have an owner and a deadline)")


class ApprovalDecision(BaseModel):
    action_id: str
    decision: Literal["approve", "reject", "edit"]
    edits: ActionEdits | None = None
    reason: str = Field("", max_length=300)


class ApproveRequest(BaseModel):
    decisions: list[ApprovalDecision]


class Lesson(BaseModel):
    text: str = Field(max_length=200, description="A short, reusable rule learned from a correction, written as an instruction")
    kind: Literal["ownership", "deadline", "scope", "other"]
    keywords: list[str] = Field(default_factory=list, description="Words that should make this lesson come up again")


class LessonList(BaseModel):
    lessons: list[Lesson] = Field(default_factory=list, max_length=3,
                                  description="At most 3 lessons; empty when the corrections were one-off")


class KnowledgeEntryIn(BaseModel):
    kind: Literal["acronym", "project", "client", "person_area", "other"]
    term: str = Field(min_length=1, max_length=80)
    aliases: list[str] = Field(default_factory=list, max_length=10)
    meaning: str = Field(min_length=1, max_length=500)


# ── Follow-up agent ────────────────────────────────────────────────────────────

FOLLOWUP_MESSAGE_MAX = 400
FOLLOWUP_REASON_MAX = 200
FOLLOWUP_EDIT_MAX = 1000   # a manager editing a draft may write a little more than the agent was allowed to


class FollowupDraft(BaseModel):
    task_id: str = Field(description="The task_id of the candidate this is about, copied exactly")
    action: Literal["nudge", "escalate", "wait"] = Field(
        description="nudge: message the assignee. escalate: message their manager. wait: nobody needs chasing yet")
    message: str = Field("", max_length=FOLLOWUP_MESSAGE_MAX,
                         description="The chat message, under 60 words, naming the task and its date. Empty for wait")
    reason: str = Field(max_length=FOLLOWUP_REASON_MAX, description="One sentence on why this action was chosen")


class FollowupPlan(BaseModel):
    drafts: list[FollowupDraft]


class FollowupDecision(BaseModel):
    draft_id: str
    decision: Literal["approve", "reject", "edit"]
    message: str | None = Field(None, max_length=FOLLOWUP_EDIT_MAX)


class FollowupApproveRequest(BaseModel):
    decisions: list[FollowupDecision]
