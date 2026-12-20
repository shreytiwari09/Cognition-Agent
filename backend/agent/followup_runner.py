"""The follow-up run service: one run per company at a time, stored at `companies/{id}/followupRuns/{run_id}`.

Run `status`: running -> awaiting_approval -> (approve) running -> completed; any step can end in failed.
A run with nothing for a person to approve (no candidates, or only `wait` drafts) goes straight to completed.

The run document keeps the drafts and the candidates, so an approval does not depend on the graph's checkpoint (the
in-memory one is lost when the server restarts or sleeps): without the checkpoint the approved messages are sent
straight from the document, with the same posting code. A run that failed while sending can be approved again;
message ids are fixed per run and draft, so nothing is posted twice. An approval nobody gives is dropped after
APPROVAL_EXPIRY, so it cannot block the company.

The graph runs on the app's event loop through `runner.launch`. The sync functions here are called from route
threads: `start_run` returns at once, `approve_run` waits for the posting to finish (no LLM is involved there).
"""
import asyncio
import logging
import threading
import uuid
from contextlib import aclosing
from datetime import datetime, timedelta, timezone

from langgraph.types import Command

import telemetry
from agent import runner
from agent.followup_graph import (SendFailed, approvals_for, failure_text, find_candidates, get_followup_graph, run_config,
                                  send_approved)
from agent.llm import ModelOverloaded, QuotaExhausted, is_quota_error
from firebase_config import db

log = logging.getLogger(__name__)

OPEN_STATUSES = ("running", "awaiting_approval")
LOST_MESSAGE = "The server restarted while this check was running. Start a new follow-up check."
EXPIRED_MESSAGE = "Nobody approved this follow-up check within 3 days, so it was dropped. Start a new one."
TOO_OLD_MESSAGE = "This follow-up check is too old to resend: its task details were not saved. Start a new follow-up check."
APPROVAL_EXPIRY = timedelta(days=3)
APPROVE_TIMEOUT_SECONDS = 120

_lock = threading.Lock()   # one process: keeps two quick clicks (or the cron and a click) from both starting a run


class RunConflict(Exception):
    """A run is already open for this company, or the run is not in a state this action applies to."""


class NotReady(Exception):
    """The agent runner has not started (the app is starting or stopping)."""


class RunFailed(Exception):
    """The run ended in `failed`; the message is what to tell the user."""


def _require_runner() -> None:
    try:
        runner._require_loop()
    except RuntimeError as exc:
        raise NotReady(str(exc)) from exc


def _now() -> datetime:
    return datetime.now(timezone.utc)


def runs_ref(company_id: str):
    return db.collection("companies").document(company_id).collection("followupRuns")


def key_of(company_id: str, run_id: str) -> str:
    return f"followups:{company_id}:{run_id}"   # the thread id, and the name of the background task


def is_expired(run: dict) -> bool:
    """A run that has waited for approval longer than APPROVAL_EXPIRY. A run that failed while sending (and so can be
    approved again) follows the same rule, so an old failed send cannot be re-posted weeks later."""
    created = run.get("created_at")
    if not isinstance(created, datetime):
        return False
    created = created if created.tzinfo else created.replace(tzinfo=timezone.utc)
    waiting = run.get("status") == "awaiting_approval" or (run.get("status") == "failed" and bool(run.get("send_failed")))
    return waiting and created < _now() - APPROVAL_EXPIRY


def approvable(run: dict) -> bool:
    """Waiting for approval, or failed while sending (the approved messages can be sent again)."""
    return run.get("status") == "awaiting_approval" or (run.get("status") == "failed" and bool(run.get("send_failed")))


def _open_runs(company_id: str) -> list:
    """The company's open runs. A run marked `running` that no task in this process is driving (the server restarted
    under it) is marked failed here, and a run that has waited for approval too long is dropped, so neither can
    block the company for ever."""
    open_runs = []
    for snap in runs_ref(company_id).where("status", "in", list(OPEN_STATUSES)).stream():
        run = snap.to_dict()
        if run.get("status") == "running" and not runner.is_active(key_of(company_id, snap.id)):
            runs_ref(company_id).document(snap.id).update({"status": "failed", "error": LOST_MESSAGE})
        elif is_expired(run):
            runs_ref(company_id).document(snap.id).update({"status": "failed", "error": EXPIRED_MESSAGE, "expired": True})
        else:
            open_runs.append(snap)
    return open_runs


def starter_name(created_by: str | None) -> str:
    """Who started a run, for messages: the person's name, 'the daily check' for the cron, or 'someone'."""
    if created_by == "cron":
        return "the daily automatic check"
    try:
        snap = db.collection("users").document(created_by).get() if created_by else None
        return ((snap.to_dict() or {}).get("name") if snap is not None and snap.exists else None) or "another member"
    except Exception:
        return "another member"


def starter_names(uids) -> dict[str, str]:
    """`starter_name` for several people with one read per distinct uid."""
    return {uid: starter_name(uid) for uid in dict.fromkeys(uids)}


def merge_warnings(*lists) -> list[str]:
    """The warnings of several lists in order, each text once (a retry must not repeat what was already noted)."""
    return list(dict.fromkeys(w for warnings in lists for w in warnings or []))


def _conflict_message(run: dict) -> str:
    who = starter_name(run.get("created_by"))
    if run.get("status") == "awaiting_approval":
        owner = "an owner" if run.get("created_by") == "cron" else f"{who} or an owner"
        return f"A follow-up check started by {who} is already waiting for approval. Ask {owner} to approve it first."
    return f"A follow-up check started by {who} is still running. Try again in a minute."


def has_open_run(company_id: str) -> bool:
    with _lock:
        return bool(_open_runs(company_id))


def start_run(company_id: str, created_by: str, scope_uid: str | None = None) -> str:
    """Create a run and start the agent in the background. Returns the run id; raises RunConflict when one is open."""
    _require_runner()
    with _lock:
        open_runs = _open_runs(company_id)
        if open_runs:
            raise RunConflict(_conflict_message(open_runs[0].to_dict()))
        run_id = uuid.uuid4().hex[:10]
        runs_ref(company_id).document(run_id).set({
            "status": "running", "created_at": _now(), "created_by": created_by, "scope_uid": scope_uid,
            "thread_id": key_of(company_id, run_id), "drafts": [], "posted": None, "error": None, "warnings": []})
        try:
            runner.launch(key_of(company_id, run_id), lambda: _drive(company_id, run_id, None))
        except BaseException:
            runs_ref(company_id).document(run_id).delete()   # it never started: leave nothing behind
            raise
    return run_id


def approve_run(company_id: str, run_id: str, approver: dict, decisions: list[dict]) -> int:
    """Send the approved messages of a run that is awaiting approval (or failed while sending) and wait until they
    are posted. Returns how many were posted."""
    _require_runner()
    with _lock:
        ref = runs_ref(company_id).document(run_id)
        snap = ref.get()
        if not snap.exists:
            raise LookupError(run_id)
        run = snap.to_dict()
        if is_expired(run):
            ref.update({"status": "failed", "error": EXPIRED_MESSAGE, "expired": True, "send_failed": False})
            raise RunConflict(EXPIRED_MESSAGE)
        if not approvable(run):
            raise RunConflict(f"This check is {run.get('status')}, not awaiting approval.")
        before = {"status": run["status"], "error": run.get("error")}
        ref.update({"status": "running", "error": None, "approved_by": approver.get("uid", ""), "approved_at": _now()})   # a second click is now a conflict
        try:
            future = runner.launch(key_of(company_id, run_id), lambda: _drive(company_id, run_id, decisions))
        except BaseException:
            ref.update(before)
            raise
    posted, error = future.result(timeout=APPROVE_TIMEOUT_SECONDS)
    if error == TOO_OLD_MESSAGE:
        raise RunConflict(error)
    if error:
        raise RunFailed(error)
    return posted


# ── On the event loop ──────────────────────────────────────────────────────────

def _error_message(exc: BaseException) -> str:
    if isinstance(exc, QuotaExhausted) or is_quota_error(exc):
        return runner.QUOTA_MESSAGE
    if isinstance(exc, ModelOverloaded):
        return runner.OVERLOADED_MESSAGE
    return runner.safe_message(exc)


async def _drive(company_id: str, run_id: str, decisions: list[dict] | None) -> tuple[int, str | None]:
    """Run the agent (start), or send the approved messages (approve), until it pauses, finishes or fails.
    Records the outcome on the run and returns (posted, error). Never raises, except to pass on a cancel."""
    with telemetry.followup_run_span(company_id, run_id, "start" if decisions is None else "approve"):
        return await _drive_traced(company_id, run_id, decisions)


async def _drive_traced(company_id: str, run_id: str, decisions: list[dict] | None) -> tuple[int, str | None]:
    ref = runs_ref(company_id).document(run_id)
    config = run_config(key_of(company_id, run_id))
    warnings: list[str] = []
    earlier: list[str] = []   # what the run noted before this approval; the approval adds to it
    try:
        graph = get_followup_graph()
        run = (await asyncio.to_thread(ref.get)).to_dict()
        if decisions is not None:
            earlier = run.get("warnings") or []
        if decisions is None:
            graph_input = {"company_id": company_id, "run_id": run_id, "scope_uid": run.get("scope_uid")}
        elif not await _waiting_in_graph(graph, config):
            return await _send_from_document(ref, company_id, run_id, run, decisions)   # no checkpoint to resume
        else:
            graph_input = Command(resume=decisions)
        async with aclosing(graph.astream(graph_input, config, stream_mode="custom")) as stream:
            async for event in stream:
                if isinstance(event, dict) and event.get("type") == "warning":
                    warnings.append(str(event.get("message", ""))[:300])

        snap = await graph.aget_state(config)
        values = snap.values or {}
        fields = {"drafts": values.get("drafts") or [], "candidates": values.get("candidates") or [],
                  "usage": values.get("usage") or {}, "error": None}
        if decisions is not None:
            fields["send_failed"] = False
        if warnings or earlier:
            fields["warnings"] = merge_warnings(earlier, warnings)
        if snap.next and snap.next[0] == "approval":
            fields["status"] = "awaiting_approval"
        elif snap.next:
            raise RuntimeError(f"The run stopped early before '{snap.next[0]}'")
        else:
            fields["status"] = "completed"
            if "posted" in values:
                fields["posted"] = values["posted"]
        await asyncio.to_thread(ref.update, fields)
        return values.get("posted", 0), None
    except asyncio.CancelledError:
        await asyncio.shield(asyncio.to_thread(ref.update, {"status": "failed", "error": runner.STOPPED_MESSAGE,
                                                            **({"send_failed": True} if decisions is not None else {})}))
        raise
    except Exception as exc:
        return await _record_failure(ref, company_id, run_id, exc, decisions is not None, merge_warnings(earlier, warnings))


async def _waiting_in_graph(graph, config) -> bool:
    snap = await graph.aget_state(config)
    return bool(snap.next and snap.next[0] == "approval")


async def _send_from_document(ref, company_id: str, run_id: str, run: dict, decisions: list[dict]) -> tuple[int, str | None]:
    """Approval without the graph's checkpoint: post from the drafts and candidates stored on the run."""
    drafts, candidates = run.get("drafts") or [], run.get("candidates")
    if not candidates:   # a run saved before candidates were kept: the messages cannot be rebuilt, so do not try
        await asyncio.to_thread(ref.update, {"status": "failed", "error": TOO_OLD_MESSAGE, "send_failed": False})
        return 0, TOO_OLD_MESSAGE
    result = await asyncio.to_thread(send_approved, company_id, run_id, drafts, candidates, approvals_for(drafts, decisions))
    warnings = merge_warnings(run.get("warnings"), result["notes"])   # kept on a failure too; a retry does not repeat a note
    if result["failed"]:
        await asyncio.to_thread(ref.update, {"warnings": warnings})
        raise SendFailed(failure_text(result, result["posted"] + result["failed"]))
    await asyncio.to_thread(ref.update, {"status": "completed", "posted": result["posted"], "error": None, "send_failed": False,
                                         "warnings": warnings})
    return result["posted"], None


async def _record_failure(ref, company_id: str, run_id: str, exc: Exception, sending: bool, warnings: list[str]):
    runner.log_failure(f"Follow-up run {run_id} of company {company_id} failed")
    error = str(exc) if isinstance(exc, SendFailed) else _error_message(exc)
    fields = {"status": "failed", "error": error}
    if sending:
        fields["send_failed"] = True   # what was posted stays posted; approving again sends the rest
    if warnings:
        fields["warnings"] = warnings
    try:
        await asyncio.to_thread(ref.update, fields)
    except Exception:
        runner.log_failure(f"Could not record the failure of follow-up run {run_id}")
    return 0, error


# ── Cron ───────────────────────────────────────────────────────────────────────

def start_runs_for_all_companies() -> int:
    """Start a run for every real (non-demo) company that has something to follow up and no open run. Never raises
    for one company's failure. Returns how many runs were started."""
    started = 0
    for snap in list(db.collection("companies").stream()):
        company = snap.to_dict() or {}
        if company.get("isDemo"):
            continue
        try:
            if has_open_run(snap.id) or not find_candidates(snap.id):
                continue
            start_run(snap.id, created_by="cron")
            started += 1
        except RunConflict:
            continue
        except NotReady:
            raise
        except Exception:
            runner.log_failure(f"Could not start the follow-up run for company {snap.id}")
    return started
