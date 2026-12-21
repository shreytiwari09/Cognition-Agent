"""Write actions: tasks in Firestore, knowledge and decisions in the store.

These are never bound to the LLM. The graph's execute node calls them after a human approves,
and the routes call them for manual edits.
"""
import difflib
import uuid
from datetime import datetime, timezone

from firebase_admin import firestore as admin_firestore

from agent.deterministic import in_team_scope, normalize_term, task_doc_id
from agent.memory import decisions_ns, knowledge_ns, lessons_ns
from agent.schemas import KnowledgeEntryIn, Lesson
from firebase_config import db

UPDATABLE_FIELDS = {"deadline", "deadline_text", "deadline_date", "owner_uid", "assigned_to"}
LESSON_DUPLICATE_RATIO = 0.8


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_task(*, company_id: str, meeting: dict, meeting_id: str, action: dict, approved_by: str) -> str:
    """Write an approved task (same fields the old rule-based assembly step wrote) and return its id."""
    title = action["title"].strip()
    deadline_date = action.get("deadline_date")
    deadline_text = action.get("deadline_text") or "not specified"
    now = _now()
    task = {
        "meeting_id": meeting_id,
        "title": title,
        "description": action.get("description", ""),
        "assigned_to": (action.get("assigned_to") or action.get("owner_name") or "unassigned").strip().lower(),
        "owner_uid": action.get("owner_uid"),
        "deadline": deadline_date or deadline_text,
        "deadline_text": deadline_text,
        "deadline_date": deadline_date,
        "status": "pending",
        "confidence": float(action["confidence"]) if action.get("confidence") is not None else None,
        "confidence_breakdown": action.get("confidence_breakdown", {}),
        "needs_review": bool(action.get("needs_review", False)),
        "review_reason": action.get("review_reason", ""),
        "followup_days": None,
        "escalate_to": None,
        "escalated_to": None,
        "evidence_quote": action.get("evidence_quote", ""),
        "speaker": action.get("speaker", ""),
        "companyId": company_id,
        "teamManagerId": meeting.get("teamManagerId"),
        "acceptance": "pending",
        "source": "ai",
        "createdAt": now,
        "validated": "approved",
        "validatedBy": approved_by,
        "validatedAt": now,
    }
    task_id = task_doc_id(meeting_id, title)
    ref = db.collection("tasks").document(task_id)
    # The id is stable per meeting and title, so a retry or resume that replays this step finds the task it already made:
    # leave it alone, so its acceptance, progress and status are not reset
    if ref.get().exists:
        return task_id
    ref.set(task)
    return task_id


def update_task(*, company_id: str, task_id: str, meeting_id: str, meeting_title: str,
                changes: dict, note: str, by: str, team_manager_id: str | None = None) -> None:
    """Apply approved changes to an existing task and log that the meeting mentioned it again.
    A meeting of a team (`team_manager_id`) may only update that team's tasks and legacy ones without a team."""
    ref = db.collection("tasks").document(task_id)
    snap = ref.get()
    task = snap.to_dict() if snap.exists else None
    if not task or task.get("companyId") != company_id:
        raise ValueError(f"Task {task_id} does not belong to this company")
    if not in_team_scope(task, team_manager_id):
        raise ValueError(f"Task {task_id} belongs to another team")

    note_text = f"Mentioned again in '{meeting_title}': {note}".strip()
    if any(e.get("meeting_id") == meeting_id and e.get("note") == note_text for e in (task.get("updates") or [])):
        return   # this meeting's update was already applied (a retry or resume replayed the step)

    updates = {k: v for k, v in changes.items() if k in UPDATABLE_FIELDS}
    if "owner_uid" in updates and (updates["owner_uid"] or None) != task.get("owner_uid"):
        # Same as the reassign route: the new owner has to accept, and gets to see the task's meeting
        new_owner = updates["owner_uid"] = updates["owner_uid"] or None
        if new_owner:
            user = db.collection("users").document(new_owner).get()
            if not user.exists or user.to_dict().get("companyId") != company_id:
                raise ValueError(f"Unknown owner {new_owner}: not a member of this company")
            updates["assigned_to"] = updates.get("assigned_to") or user.to_dict().get("name") or "unassigned"
            for mid in dict.fromkeys(m for m in (task.get("meeting_id"), meeting_id) if m):
                meeting_ref = db.collection("meetings").document(mid)
                if meeting_ref.get().exists:
                    meeting_ref.update({"memberUids": admin_firestore.ArrayUnion([new_owner])})
        else:
            updates["assigned_to"] = "unassigned"
        updates["assigned_to"] = updates["assigned_to"].strip().lower()
        updates["acceptance"] = "pending"
        updates["declineReason"] = admin_firestore.DELETE_FIELD
    entry = {"progress": task.get("progress", 0), "note": note_text,
             "by": by, "at": _now(), "meeting_id": meeting_id}
    updates["updates"] = (task.get("updates") or [])[-19:] + [entry]
    ref.update(updates)


async def save_decisions_to_memory(store, company_id: str, meeting_id: str, meeting_title: str,
                                   date_iso: str, items: list[dict]) -> None:
    """Remember approved decisions and risks so later meetings can search them."""
    for i, item in enumerate(items):
        await store.aput(decisions_ns(company_id), f"{meeting_id}:{i}", {
            "text": f"{item.get('title', '')}: {item.get('description', '')}",
            "type": item.get("type", "decision"), "meeting_id": meeting_id,
            "meeting_title": meeting_title, "date": date_iso,
        })


async def _drop_aliases(store, ns, key: str, aliases: list[str], keep=frozenset()) -> None:
    """Delete the alias records of entry `key` (except those in `keep`), leaving anything not pointing at it alone."""
    for alias in aliases:
        alias_key = normalize_term(alias)
        if alias_key in keep:
            continue
        linked = await store.aget(ns, alias_key)
        if linked is not None and linked.value.get("alias_of") == key:
            await store.adelete(ns, alias_key)


async def save_aliases(store, company_id: str, key: str, aliases: list[str]) -> None:
    """Store an alias record per alias of entry `key`, never shadowing a different real entry."""
    ns = knowledge_ns(company_id)
    for alias in aliases:
        alias_key = normalize_term(alias)
        if not alias_key or alias_key == key:
            continue
        existing = await store.aget(ns, alias_key)
        if existing is not None and not existing.value.get("alias_of"):
            continue   # never shadow a real entry with an alias
        await store.aput(ns, alias_key, {"alias_of": key, "text": alias})


async def save_knowledge(store, company_id: str, entry: KnowledgeEntryIn, source: str = "manual",
                         created_at: str | None = None) -> dict:
    """Store a term under its normalized key, plus an alias record per alias. Returns the stored item with its key.
    `created_at` (ISO) keeps the original date when an existing entry is edited."""
    ns, key = knowledge_ns(company_id), normalize_term(entry.term)
    previous = await store.aget(ns, key)
    if previous is not None and not previous.value.get("alias_of"):
        await _drop_aliases(store, ns, key, previous.value.get("aliases", []),
                            keep={normalize_term(a) for a in entry.aliases})
    value = {"term": entry.term, "kind": entry.kind, "aliases": entry.aliases, "meaning": entry.meaning,
             "source": source, "created_at": created_at or _now().isoformat(), "text": f"{entry.term}: {entry.meaning}"}
    await store.aput(ns, key, value)
    await save_aliases(store, company_id, key, entry.aliases)
    return {**value, "key": key}


async def delete_knowledge(store, company_id: str, key: str) -> bool:
    """Delete an entry and its alias records. Returns False if there was no such entry."""
    ns = knowledge_ns(company_id)
    item = await store.aget(ns, key)
    if item is None or item.value.get("alias_of"):
        return False
    await _drop_aliases(store, ns, key, item.value.get("aliases", []))
    await store.adelete(ns, key)
    return True


async def save_lesson(store, company_id: str, lesson: Lesson, *, source_meeting_id: str, created_by: str) -> dict | None:
    """Store a lesson learned from a correction, unless a near-identical one exists (then None)."""
    ns = lessons_ns(company_id)
    for hit in await store.asearch(ns, query=lesson.text, limit=5):
        if difflib.SequenceMatcher(None, lesson.text.lower(), hit.value.get("text", "").lower()).ratio() >= LESSON_DUPLICATE_RATIO:
            return None
    key = uuid.uuid4().hex[:12]
    value = {"text": lesson.text, "kind": lesson.kind, "keywords": lesson.keywords,
             "source_meeting_id": source_meeting_id, "created_by": created_by, "created_at": _now().isoformat()}
    await store.aput(ns, key, value)
    return {**value, "key": key}
