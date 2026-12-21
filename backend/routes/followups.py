"""Follow-ups: the agent drafts nudges for overdue work, a manager approves them, approved ones go to the company chat.

POST /followups/run              start a check (owner or manager)
GET  /followups                  the latest runs with their drafts
POST /followups/{run_id}/approve decisions per draft; returns once the approved messages are posted
POST /followups/cron             the daily job (secret header): a run per company with something overdue, then demo cleanup
Owners see every run of their company. A manager sees and approves only the runs they started (a run covers
the tasks that manager may manage), so they never read another team's drafts. A manager also gets the other
people's open runs as stubs (`other_open_runs`: no drafts, not approvable), to explain why a new check is refused.
"""
import hmac
import logging
import os
from concurrent.futures import CancelledError as FutureCancelled

from fastapi import APIRouter, Depends, Header, HTTPException
from firebase_admin import firestore as admin_firestore

from agent import followup_runner
from agent.llm import describe_exc
from agent.schemas import FollowupApproveRequest
from auth_middleware import require_role
from routes import demo
from routes.meetings import consume_run_quota, refund_run_quota

log = logging.getLogger(__name__)

router = APIRouter(prefix="/followups", tags=["followups"])

LIST_LIMIT = 10
LIST_SCAN = 30   # recent runs read before a manager's own are picked out (the filter and the order cannot share an index)
CRON_SECRET_ENV = "FOLLOWUP_CRON_SECRET"


def _unavailable() -> HTTPException:
    return HTTPException(status_code=503, detail="The agent service is not ready. Try again in a moment.")


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _view(run_id: str, run: dict) -> dict:
    return {"run_id": run_id, "status": run.get("status"), "created_at": _iso(run.get("created_at")),
            "drafts": run.get("drafts") or [], "posted": run.get("posted"), "error": run.get("error"),
            "warnings": run.get("warnings") or [],
            "send_failed": bool(run.get("send_failed")) and not followup_runner.is_expired(run)}


def _may_see(user: dict, run: dict) -> bool:
    return user["role"] == "pm" or run.get("created_by") == user["uid"]


@router.post("/run")
def start(user: dict = Depends(require_role("pm", "manager"))):
    consumed = consume_run_quota(user["uid"], demo_only=True)   # a check calls the model: demo visitors pay a run unit
    try:
        run_id = followup_runner.start_run(user["companyId"], user["uid"], scope_uid=user["uid"] if user["role"] == "manager" else None)
    except followup_runner.RunConflict as exc:
        if consumed:
            refund_run_quota(user["uid"])
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except followup_runner.NotReady as exc:
        if consumed:
            refund_run_quota(user["uid"])
        raise _unavailable() from exc
    except BaseException:
        if consumed:
            refund_run_quota(user["uid"])
        raise
    return {"run_id": run_id, "status": "running"}


@router.get("")
def list_runs(user: dict = Depends(require_role("pm", "manager"))):
    query = followup_runner.runs_ref(user["companyId"]).order_by("created_at", direction=admin_firestore.Query.DESCENDING).limit(LIST_SCAN)
    runs, others = [], []   # `others` get their starter's name below, one lookup per person
    for d in query.stream():
        run = d.to_dict()
        if _may_see(user, run):
            runs.append(_view(d.id, run))
        elif run.get("status") in followup_runner.OPEN_STATUSES and not followup_runner.is_expired(run):
            others.append({"run_id": d.id, "status": run["status"], "created_at": _iso(run.get("created_at")),
                           "started_by": run.get("created_by")})
    names = followup_runner.starter_names(o["started_by"] for o in others)
    for o in others:
        o["started_by"] = names[o["started_by"]]
    return {"runs": runs[:LIST_LIMIT], "other_open_runs": others}


@router.post("/cron")
def cron(x_cron_secret: str | None = Header(None)):
    """Called once a day by a GitHub Actions schedule. Sync on purpose: the demo cleanup blocks on the app's event loop."""
    expected = os.getenv(CRON_SECRET_ENV, "").strip()   # a value pasted into a dashboard often carries a trailing space or newline
    if not expected:
        raise HTTPException(status_code=503, detail=f"{CRON_SECRET_ENV} is not set")
    if not hmac.compare_digest((x_cron_secret or "").strip().encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="Invalid cron secret")
    try:
        started = followup_runner.start_runs_for_all_companies()
    except followup_runner.NotReady as exc:
        raise _unavailable() from exc
    try:
        cleaned = demo.cleanup_demo_companies()
    except Exception as exc:
        log.error("Demo cleanup failed: %s", describe_exc(exc))
        raise HTTPException(status_code=500, detail=f"Started {started} follow-up runs, but the demo cleanup failed") from exc
    return {"started": started, "demo_cleaned": cleaned}


@router.post("/{run_id}/approve")
def approve(run_id: str, body: FollowupApproveRequest, user: dict = Depends(require_role("pm", "manager"))):
    snap = followup_runner.runs_ref(user["companyId"]).document(run_id).get()
    if not snap.exists:
        raise HTTPException(status_code=404, detail="Follow-up check not found")
    run = snap.to_dict()
    if not _may_see(user, run):
        raise HTTPException(status_code=403, detail="This follow-up check belongs to another manager")
    if not followup_runner.approvable(run):
        raise HTTPException(status_code=409, detail=f"This check is {run.get('status')}, not awaiting approval")
    known = {d["id"] for d in run.get("drafts") or []}
    unknown = sorted({d.draft_id for d in body.decisions} - known)
    if unknown:
        raise HTTPException(status_code=400, detail=f"Unknown draft: {', '.join(unknown)[:80]}")
    try:
        posted = followup_runner.approve_run(user["companyId"], run_id, user, [d.model_dump() for d in body.decisions])
    except followup_runner.RunConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="Follow-up check not found") from exc
    except (FutureCancelled, TimeoutError) as exc:
        raise HTTPException(status_code=503, detail="Posting is taking longer than expected. Check the follow-ups again in a moment.") from exc
    except followup_runner.NotReady as exc:
        raise _unavailable() from exc
    except followup_runner.RunFailed as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"posted": posted}
