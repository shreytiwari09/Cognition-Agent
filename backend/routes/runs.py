"""Agent runs: status, live event stream (SSE), stop, approve and retry. Every per-meeting route needs full view."""
import asyncio
import json

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.concurrency import run_in_threadpool
from sse_starlette.sse import EventSourceResponse

from agent import runner
from agent.schemas import ApproveRequest
from auth_middleware import get_current_user
from firebase_config import db
from routes.meetings import _get_meeting, consume_run_quota, refund_run_quota, run_limit, run_view, runs_today

router = APIRouter(prefix="/runs", tags=["runs"])

KEEPALIVE_SECONDS = 15
IDLE_CHECK_SECONDS = 20   # how long the stream waits for an event before checking that the run is still alive


def _full_meeting(meeting_id: str, user: dict) -> dict:
    doc, _ = _get_meeting(meeting_id, user, need_full=True)
    return doc.to_dict()


def _conflict(exc: runner.RunConflict) -> HTTPException:
    return HTTPException(status_code=409, detail=str(exc))


def _unavailable(exc: RuntimeError) -> HTTPException:
    return HTTPException(status_code=503, detail="The agent service is not ready. Try again in a moment.")


# /runs/quota must come before /runs/{meeting_id}
@router.get("/quota")
def get_quota(user: dict = Depends(get_current_user)):
    return {"runs_today": runs_today(user["uid"]), "limit": run_limit(bool(user.get("isDemo")))}


@router.get("/{meeting_id}")
def get_run(meeting_id: str, user: dict = Depends(get_current_user)):
    m = _full_meeting(meeting_id, user)
    return {"status": m.get("status"), "run": run_view(m.get("run")), "plan": m.get("plan")}


MAX_TRACE_SPANS = 2000


@router.get("/{meeting_id}/trace")
def get_trace(meeting_id: str, user: dict = Depends(get_current_user)):
    """The spans of this meeting's runs (runs, nodes, LLM calls, tool calls), oldest first."""
    _full_meeting(meeting_id, user)
    docs = db.collection("meetings").document(meeting_id).collection("spans").order_by("start").limit(MAX_TRACE_SPANS).stream()
    # `start` is ISO (microseconds); `start_ns` breaks ties between spans that start in the same microsecond (older summaries have none)
    return {"spans": sorted((d.to_dict() for d in docs), key=lambda s: (s.get("start") or "", s.get("start_ns") or 0))}


def _sse(event: dict) -> dict:
    return {"event": event["type"], "data": json.dumps(event, default=str), "id": str(event["seq"])}


@router.get("/{meeting_id}/stream")
async def stream_run(meeting_id: str, after: int = Query(0, ge=0), user: dict = Depends(get_current_user)):
    """Replay the saved events after `after`, then the live ones, until done, error or awaiting_approval."""
    await run_in_threadpool(_full_meeting, meeting_id, user)

    async def events():
        queue = runner.subscribe(meeting_id)   # first, so nothing between the replay and the live part is missed
        try:
            last = after
            for e in await run_in_threadpool(runner.read_events, meeting_id, after):
                yield _sse(e)
                last = e["seq"]
            while True:
                if runner.is_active(meeting_id):
                    try:
                        e = await asyncio.wait_for(queue.get(), timeout=IDLE_CHECK_SECONDS)
                    except asyncio.TimeoutError:
                        continue   # still working, just quiet; check again that it is alive
                else:
                    try:
                        e = queue.get_nowait()   # the run ended: send what it published last, then close
                    except asyncio.QueueEmpty:
                        break
                if e["seq"] <= last:   # already sent by the replay
                    continue
                yield _sse(e)
                last = e["seq"]
                if e["type"] in runner.TERMINAL_EVENTS:
                    break
        finally:
            runner.unsubscribe(meeting_id, queue)

    return EventSourceResponse(events(), ping=KEEPALIVE_SECONDS)


@router.post("/{meeting_id}/cancel")
def cancel_run(meeting_id: str, user: dict = Depends(get_current_user)):
    status = _full_meeting(meeting_id, user).get("status")
    if status not in ("processing", "executing", "awaiting_approval"):
        raise HTTPException(status_code=409, detail=f"Nothing to stop: the run is {status}")
    try:
        stopped = runner.cancel_run(meeting_id)
    except runner.StopPending as exc:   # 409 like the other "not stopped" answers: the client re-reads the status and carries on
        raise HTTPException(status_code=409, detail="The run is still stopping. Check its status in a moment.") from exc
    except RuntimeError as exc:
        raise _unavailable(exc) from exc
    if not stopped:
        raise HTTPException(status_code=409, detail="Nothing to stop: the run already ended")
    return {"status": "cancelled"}


@router.post("/{meeting_id}/approve")
def approve_run(meeting_id: str, body: ApproveRequest, user: dict = Depends(get_current_user)):
    status = _full_meeting(meeting_id, user).get("status")
    if status != "awaiting_approval":
        raise HTTPException(status_code=409, detail=f"The run is {status}, not awaiting approval")
    try:
        runner.resume_run(meeting_id, body.model_dump()["decisions"], approver=user)
    except runner.RunConflict as exc:
        raise _conflict(exc) from exc
    except RuntimeError as exc:
        raise _unavailable(exc) from exc
    return {"status": "executing"}


@router.post("/{meeting_id}/retry")
def retry_run(meeting_id: str, user: dict = Depends(get_current_user)):
    status = _full_meeting(meeting_id, user).get("status")
    if status not in ("failed", "cancelled"):
        raise HTTPException(status_code=409, detail=f"The run is {status}; only a failed or stopped run can be retried")
    demo = bool(user.get("isDemo"))
    if demo:   # a retry calls the model again, so in a demo workspace it counts against the daily cap like an upload
        consume_run_quota(user["uid"])
    try:
        status = runner.retry_run(meeting_id) or "processing"   # `executing` when the run resumes after the approval gate
    except runner.RunConflict as exc:
        if demo:
            refund_run_quota(user["uid"])
        raise _conflict(exc) from exc
    except (RuntimeError, TimeoutError) as exc:   # the runner is not up, or scheduling timed out
        if demo:
            refund_run_quota(user["uid"])
        raise _unavailable(exc) from exc
    except BaseException:
        if demo:
            refund_run_quota(user["uid"])
        raise
    return {"status": status}
