"""The demo sandbox ("Explore the live demo"): a visitor signs in with Firebase anonymous auth and gets a private, seeded company.

POST /demo/session builds it (company, roster, open tasks, one past meeting, knowledge and decisions in the agent's
memory) and makes the visitor its Owner. GET /demo/samples serves the sample transcripts. `cleanup_demo_companies`
deletes sandboxes older than a cutoff; the scheduled follow-up job calls it.
"""
import asyncio
import concurrent.futures
import logging
import os
import secrets
import threading
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from firebase_admin import auth, firestore as admin_firestore
from slowapi import Limiter

import demo_data
from agent import runner
from agent.llm import describe_exc
from agent.actions import save_decisions_to_memory, save_knowledge
from agent.deterministic import task_doc_id
from agent.memory import decisions_ns, documents_ns, get_store, knowledge_ns, lessons_ns, task_vectors_ns
from agent.schemas import KnowledgeEntryIn
from auth_middleware import get_current_user, invalidate_user, security
from firebase_config import db
from rate_limit import client_ip

log = logging.getLogger(__name__)

router = APIRouter(prefix="/demo", tags=["demo"])


limiter = Limiter(key_func=client_ip)

VISITOR_NAME = "Demo visitor"
Q3_REVIEW_IN_DAYS = 21
STORE_NAMESPACES = (knowledge_ns, lessons_ns, decisions_ns, documents_ns, task_vectors_ns)
MAX_COMPANIES_PER_CLEANUP = 50
CLEANUP_TIMEOUT_SECONDS = 120
BATCH_SIZE = 450   # Firestore allows 500 writes per batch
_daily_lock = threading.Lock()   # one process: keeps two simultaneous sign-ups from reading the same count
COMPANY_SUBCOLLECTIONS = ("messages", "knowledgeLog", "followupRuns", "removedMembers", "documents")
MEETING_SUBCOLLECTIONS = ("participants", "logs", "events", "spans")
_in_flight: set[str] = set()   # visitors whose sandbox is being built right now (a double click must not build two)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _nice_date(d: datetime) -> str:
    return f"{d:%A}, {d:%B} {d.day}, {d.year} ({d.date().isoformat()})"


def _render(text: str, now: datetime) -> str:
    return text.replace("{q3_review}", _nice_date(now + timedelta(days=Q3_REVIEW_IN_DAYS)))


def render_samples(now: datetime | None = None) -> list[dict]:
    now = now or _now()
    return [{**s, "description": _render(s["description"], now), "transcript": _render(s["transcript"], now)}
            for s in demo_data.SAMPLES]


# ── Seeding ────────────────────────────────────────────────────────────────────

def _roster_uids(company_id: str) -> dict[str, str]:
    return {p["key"]: f"demo_{company_id}_{p['key']}" for p in demo_data.ROSTER}


def _write_company(company_id: str, meeting_id: str, visitor_uid: str, now: datetime) -> None:
    """Everything in Firestore except the visitor's own profile, which is written last (it is what makes the visitor a member)."""
    uids = _roster_uids(company_id)
    db.collection("companies").document(company_id).set({
        **demo_data.COMPANY, "isDemo": True, "createdBy": visitor_uid, "createdAt": now})

    people = {p["key"]: p for p in demo_data.ROSTER}
    for p in demo_data.ROSTER:
        user = {"name": p["name"], "email": f"{p['key']}@northwind-demo.example", "role": p["role"], "jobTitle": p["jobTitle"],
                "department": p["department"], "companyId": company_id, "isDemo": True, "createdAt": now}
        if p["manager"]:
            user["managerId"] = uids[p["manager"]]
        db.collection("users").document(uids[p["key"]]).set(user)

    past = demo_data.PAST_MEETING
    held_at = now - timedelta(days=past["days_ago"])
    for t in demo_data.TASKS:
        due = (now + timedelta(days=t["days"])).date().isoformat()
        owner = people[t["owner"]]
        db.collection("tasks").document(task_doc_id(meeting_id, t["title"])).set({
            "meeting_id": meeting_id, "title": t["title"], "description": t["description"],
            "assigned_to": owner["name"].lower(), "owner_uid": uids[t["owner"]],
            "deadline": due, "deadline_text": due, "deadline_date": due,
            "status": t["status"], "progress": t["progress"], "confidence": 90.0, "confidence_breakdown": {},
            "needs_review": False, "review_reason": "", "followup_days": None, "escalate_to": None, "escalated_to": None,
            "evidence_quote": "", "speaker": "", "companyId": company_id,
            "teamManagerId": uids[owner["manager"]] if owner["manager"] else None,
            "acceptance": "accepted", "source": "ai", "createdAt": held_at,
            "validated": "approved", "validatedBy": VISITOR_NAME, "validatedAt": held_at,
        })

    attendees = [uids[k] for k in past["participants"]]
    owners = {uids[t["owner"]] for t in demo_data.TASKS}
    meeting_ref = db.collection("meetings").document(meeting_id)
    meeting_ref.set({
        "title": past["title"], "department": past["department"], "transcript": past["transcript"], "mom": past["mom"],
        "status": "completed",
        "run": {"run_number": 1, "status": "completed", "last_seq": 0, "usage": {}, "started_at": held_at, "finished_at": held_at,
                "error": None},
        "date": held_at, "companyId": company_id, "uploadedBy": visitor_uid, "source": "upload", "teamManagerId": None,
        "participantUids": sorted(attendees), "memberUids": sorted(set(attendees) | owners),
        "participantNames": [people[k]["name"] for k in past["participants"]],
        "durationMinutes": past["duration_minutes"], "durationEstimated": False,
        "decisions": [{**d, "needs_review": False, "review_reason": ""} for d in past["decisions"]],
        "risks": [{**r, "needs_review": False, "review_reason": ""} for r in past["risks"]],
        "audit": {"summary": "No issues found", "findings": [], "passed": True, "completed": True},
        "flagged_count": 0, "validation_summary": "Sample meeting that came with the demo workspace.",
    })
    for k in past["participants"]:
        meeting_ref.collection("participants").document(uuid.uuid4().hex[:8]).set(
            {"name": people[k]["name"], "role": people[k]["role"], "department": people[k]["department"]})
    meeting_ref.collection("logs").document(uuid.uuid4().hex[:8]).set(
        {"agent": "System", "action": f"Meeting '{past['title']}' came with the demo workspace.", "timestamp": held_at})


async def _write_store(store, company_id: str, meeting_id: str, now: datetime) -> None:
    for entry in demo_data.KNOWLEDGE:
        await save_knowledge(store, company_id, KnowledgeEntryIn(
            kind=entry["kind"], term=entry["term"], aliases=entry["aliases"], meaning=_render(entry["meaning"], now)),
            source="manual", created_at=now.isoformat())
    past = demo_data.PAST_MEETING
    items = [{"title": d["title"], "description": d["description"], "type": "decision"} for d in past["decisions"]] + \
            [{"title": r["title"], "description": r["description"], "type": "risk"} for r in past["risks"]]
    held_at = now - timedelta(days=past["days_ago"])
    await save_decisions_to_memory(store, company_id, meeting_id, past["title"], held_at.isoformat(), items)


def _write_visitor(uid: str, company_id: str, now: datetime) -> None:
    fields = {"name": VISITOR_NAME, "role": "pm", "companyId": company_id, "isDemo": True, "jobTitle": "Owner", "updatedAt": now}
    ref = db.collection("users").document(uid)
    if ref.get().exists:
        ref.update(fields)
    else:
        ref.set({**fields, "email": "", "createdAt": now})


def get_anonymous_uid(credentials: HTTPAuthorizationCredentials = Depends(security)) -> str:
    """The uid of a signed-in *anonymous* Firebase user. Real accounts (email, Google, ...) are refused, so a real
    profile can never be turned into a demo one."""
    try:
        decoded = auth.verify_id_token(credentials.credentials)
    except Exception as exc:
        log.warning("Demo token verification failed: %s", describe_exc(exc))
        raise HTTPException(status_code=401, detail="Invalid or expired authentication token")
    if (decoded.get("firebase") or {}).get("sign_in_provider") != "anonymous":
        raise HTTPException(status_code=403, detail="The demo workspace is only for visitors using \"Explore the live demo\"")
    return decoded["uid"]


def demo_sessions_per_day() -> int:
    try:
        return max(0, int(os.getenv("DEMO_SESSIONS_PER_DAY", "100")))
    except ValueError:
        return 100


def _daily_ref(day: datetime | None = None):
    return db.collection("system").document(f"demoDaily_{(day or _now()):%Y%m%d}")


def _claim_daily_slot(ref, day: datetime) -> None:
    """Count one new sandbox on `ref` (the document of `day`, worked out once per request so a claim and its release
    always hit the same day's counter, even across midnight), or raise 429 when the day's allowance is used up."""
    limit = demo_sessions_per_day()
    with _daily_lock:
        snap = ref.get()
        used = int((snap.to_dict() or {}).get("count", 0)) if snap.exists else 0
        if used >= limit:
            raise HTTPException(status_code=429, detail="The demo is at capacity today. Please try again tomorrow.")
        if snap.exists:
            ref.update({"count": admin_firestore.Increment(1)})
        else:
            ref.set({"count": 1, "date": f"{day:%Y-%m-%d}"})


def _release_daily_slot(ref) -> None:
    with _daily_lock:
        if ref.get().exists:
            ref.update({"count": admin_firestore.Increment(-1)})


@router.post("/session")
@limiter.limit("10/hour")
async def create_session(request: Request, uid: str = Depends(get_anonymous_uid)):
    """Build a private sandbox company for the caller and make them its Owner."""
    if uid in _in_flight:
        raise HTTPException(status_code=409, detail="Your demo workspace is being created. Give it a moment.")
    _in_flight.add(uid)
    company_id = None
    try:
        existing = await run_in_threadpool(lambda: db.collection("users").document(uid).get())
        if existing.exists and (existing.to_dict() or {}).get("companyId"):
            raise HTTPException(status_code=409, detail="You already belong to a company")
        now, company_id, meeting_id = _now(), f"co_{secrets.token_hex(6)}", uuid.uuid4().hex[:8]
        slot = _daily_ref(now)
        await run_in_threadpool(_claim_daily_slot, slot, now)
        try:
            await run_in_threadpool(_write_company, company_id, meeting_id, uid, now)
            await _write_store(get_store(), company_id, meeting_id, now)
            await run_in_threadpool(_write_visitor, uid, company_id, now)
        except Exception as exc:
            log.error("Could not build the demo workspace %s: %s", company_id, describe_exc(exc))
            try:
                await run_in_threadpool(_release_daily_slot, slot)
            except Exception as release_exc:   # never let a failed release skip the purge below
                log.error("Could not release the daily demo slot: %s", describe_exc(release_exc))
            try:
                await _purge_company(company_id)
            except Exception as purge_exc:
                log.error("Could not clean up the half-built demo workspace %s: %s", company_id, describe_exc(purge_exc))
            raise HTTPException(status_code=500, detail="Could not set up the demo workspace. Try again.")
        invalidate_user(uid)
        return {"company_id": company_id}
    finally:
        _in_flight.discard(uid)


@router.get("/samples")
def get_samples(user: dict = Depends(get_current_user)):
    """Sample transcripts for the upload form, with dates relative to now."""
    return {"samples": render_samples()}


# ── Cleanup ────────────────────────────────────────────────────────────────────

def _commit(ops: list[tuple]) -> None:
    """Apply ('delete', ref) and ('update', ref, fields) operations in batches of at most BATCH_SIZE."""
    for i in range(0, len(ops), BATCH_SIZE):
        batch = db.batch()
        for op in ops[i:i + BATCH_SIZE]:
            batch.delete(op[1]) if op[0] == "delete" else batch.update(op[1], op[2])
        batch.commit()


def _delete_docs(collection: str, query=None, *, parent=None) -> None:
    """Delete every document of a collection (or of `query`, a filtered view of it). `parent` is a document for subcollections."""
    col = (parent or db).collection(collection)
    _commit([("delete", col.document(d.id)) for d in list((query or col).stream())])


def _remove_users(company_id: str) -> None:
    """Delete the company's demo users. Anyone else who is in the company (a real person who joined through an invite)
    is never deleted: they only lose their membership."""
    updates, deletes = [], []
    for d in list(db.collection("users").where("companyId", "==", company_id).stream()):
        ref = db.collection("users").document(d.id)
        if (d.to_dict() or {}).get("isDemo") is True:
            deletes.append(("delete", ref))
        else:
            updates.append(("update", ref, {"companyId": admin_firestore.DELETE_FIELD, "role": admin_firestore.DELETE_FIELD,
                                            "managerId": admin_firestore.DELETE_FIELD}))
    _commit(updates)   # separate batches: a real person's membership change never shares a batch with the deletes
    _commit(deletes)
    for op in updates + deletes:
        invalidate_user(op[1].id)


def _purge_firestore(company_id: str) -> None:
    """Delete a company's Firestore data. The company document goes last, so a failure leaves it to be found again."""
    for meeting in list(db.collection("meetings").where("companyId", "==", company_id).stream()):
        meeting_ref = db.collection("meetings").document(meeting.id)
        for name in MEETING_SUBCOLLECTIONS:
            _delete_docs(name, parent=meeting_ref)
        _commit([("delete", meeting_ref)])
    for name in ("tasks", "invites", "extensionTokens"):
        _delete_docs(name, db.collection(name).where("companyId", "==", company_id))
    _remove_users(company_id)
    company_ref = db.collection("companies").document(company_id)
    for name in COMPANY_SUBCOLLECTIONS:
        _delete_docs(name, parent=company_ref)
    _commit([("delete", company_ref)])


async def _purge_store(store, company_id: str) -> None:
    for ns_of in STORE_NAMESPACES:
        ns = ns_of(company_id)
        while True:   # deleting shifts the listing, so always read from the start
            items = await store.asearch(ns, limit=100)
            if not items:
                break
            for item in items:
                await store.adelete(ns, item.key)


async def _purge_company(company_id: str) -> None:
    await _purge_store(get_store(), company_id)
    await asyncio.to_thread(_purge_firestore, company_id)


async def _cleanup(max_age_hours: int) -> int:
    limit = MAX_COMPANIES_PER_CLEANUP
    cutoff = _now() - timedelta(hours=max_age_hours)

    def find() -> list[str]:
        old = [(d.to_dict()["createdAt"], d.id) for d in db.collection("companies").where("isDemo", "==", True).stream()
               if (d.to_dict().get("createdAt") or cutoff) < cutoff]
        return [company_id for _, company_id in sorted(old)[:limit]]   # the oldest first; the rest wait for the next call

    deleted = 0
    for company_id in await asyncio.to_thread(find):
        try:
            await _purge_company(company_id)
            deleted += 1
        except Exception as exc:
            log.error("Could not delete demo company %s; it will be retried next time: %s", company_id, describe_exc(exc))
    return deleted


def cleanup_demo_companies(max_age_hours: int = 48) -> int:
    """Delete demo companies older than `max_age_hours`, at most MAX_COMPANIES_PER_CLEANUP per call (oldest first):
    demo users, tasks, meetings (and their subcollections), invites, extension tokens, company subcollections, the
    company document and the agent's memory. A person who is not a demo user loses their membership but keeps their
    profile. Returns how many companies were deleted. Firebase anonymous accounts are left alone.
    Call it from a sync route or a worker thread, never from the event loop thread: the agent's store belongs to
    the app's loop, so the work is handed to it and waited for (CLEANUP_TIMEOUT_SECONDS)."""
    loop = getattr(runner, "_loop", None)
    if loop is not None and loop.is_running():
        try:
            on_loop = asyncio.get_running_loop() is loop
        except RuntimeError:
            on_loop = False
        if on_loop:
            raise RuntimeError("cleanup_demo_companies blocks: call it from a thread (a sync route), not from the event loop")
        future = asyncio.run_coroutine_threadsafe(_cleanup(max_age_hours), loop)
        try:
            return future.result(timeout=CLEANUP_TIMEOUT_SECONDS)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise RuntimeError(f"Demo cleanup did not finish within {CLEANUP_TIMEOUT_SECONDS}s; the rest runs next time") from None
    if os.getenv("DATABASE_URL"):
        # A Postgres store belongs to the app's loop (its connection pool); a second loop must not touch it
        raise RuntimeError("Demo cleanup needs the running app: the agent runner (and so the Postgres-backed store) is not up")
    return asyncio.run(_cleanup(max_age_hours))
