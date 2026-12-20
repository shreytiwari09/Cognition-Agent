"""The run service: one agent run per meeting, in this process.

Routes call the sync functions (`start_run`, `resume_run`, `retry_run`, `cancel_run`); they hand a coroutine to the
app's event loop. `_drive` runs the graph and turns its output into numbered events. Each event is saved under
`meetings/{id}/events/{seq:06d}` (tokens excepted) and sent to every live subscriber (the SSE streams).

Meeting `status` (mirrored in `run.status`):
  start -> processing -> awaiting_approval -> (approve) executing -> completed
  any step can end in failed (retryable) or cancelled (retryable)
A retry continues from the last checkpoint, or starts a new run when there is none (for example after a restart
with the in-memory checkpointer).
"""
import asyncio
import concurrent.futures
import logging
import threading
import time
import traceback
from contextlib import aclosing
from datetime import datetime, timezone

from langgraph.types import Command

import telemetry
from agent.graph import get_meeting_graph, reset_meeting_graph, run_config
from agent.llm import ModelOverloaded, QuotaExhausted, describe_exc, is_quota_error, scrub_secrets
from firebase_config import db

log = logging.getLogger(__name__)

ACTIVE_STATUSES = ("processing", "executing")
TERMINAL_EVENTS = ("done", "error", "awaiting_approval")   # a stream closes after one of these
AFTER_APPROVAL = ("execute", "learn", "summarize")
LLM_NODES = ("extract", "planner", "finalize", "learn", "summarize")
QUOTA_MESSAGE = "Gemini quota reached on all keys. Try again in a minute."
OVERLOADED_MESSAGE = "The AI model is overloaded right now. Try again in a minute."
RESTART_MESSAGE = "Server restarted while the agent was running. Retry to continue."
STOPPED_MESSAGE = "Server stopped while the agent was running. Retry to continue."
MAX_ERROR_CHARS = 300
CANCEL_WAIT_SECONDS = 20   # how long a stop request waits for the run to wind down

# What the audit trail (meetings/{id}/logs) calls each node
NODE_AGENT = {
    "guard": "Input Guard", "extract": "Extraction Agent", "planner": "Planning Agent",
    "tools": "Research Tools", "plan_ready": "Planning Agent", "finalize": "Planning Agent",
    "score": "Scoring & Audit", "approval": "Human Approval", "execute": "Task Writer",
    "learn": "Learning Agent", "summarize": "Meeting Summary Specialist",
}

_loop: asyncio.AbstractEventLoop | None = None
_tasks: dict[str, asyncio.Task] = {}
_subscribers: dict[str, set[asyncio.Queue]] = {}
_claim_lock = threading.Lock()
_shutting_down = False


class RunConflict(Exception):
    """The meeting is not in a state this action applies to, or a run is already live."""


class StopPending(Exception):
    """A stop was requested but the run had not finished winding down when the wait ended."""


def _meetings():
    # routes.meetings imports this module, so it is imported late (it owns `_log` and `_company_team`)
    from routes import meetings
    return meetings


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _meeting_ref(meeting_id: str):
    return db.collection("meetings").document(meeting_id)


# ── Startup and shutdown ───────────────────────────────────────────────────────

def init_runner(loop: asyncio.AbstractEventLoop) -> None:
    """Remember the app's event loop. Called on startup."""
    global _loop, _shutting_down
    _loop, _shutting_down = loop, False


async def shutdown_runner() -> None:
    """Stop the live runs (they are left retryable) and forget the loop."""
    global _loop, _shutting_down
    _shutting_down = True
    tasks = [t for t in _tasks.values() if not t.done()]
    for t in tasks:
        t.cancel()
    if tasks:
        await asyncio.wait(tasks, timeout=10)
    _loop = None
    reset_meeting_graph()   # the checkpointer and store it holds are closed next


def is_active(meeting_id: str) -> bool:
    task = _tasks.get(meeting_id)
    return task is not None and not task.done()


def sweep_stale_runs() -> int:
    """Startup: a meeting still `processing`/`executing` with no live task in this process lost its run when the
    server stopped. Mark it failed and retryable. Never raises. Returns how many were marked."""
    try:
        docs = list(db.collection("meetings").where("status", "in", list(ACTIVE_STATUSES)).stream())
    except Exception:
        log_failure("Could not look for stale agent runs")
        return 0
    swept = 0
    for doc in docs:
        if is_active(doc.id):
            continue
        try:
            _sweep_one(doc.id, doc.to_dict())
            swept += 1
        except Exception:
            log_failure(f"Could not mark meeting {doc.id} as failed")
    return swept


def _sweep_one(meeting_id: str, meeting: dict) -> None:
    ref = _meeting_ref(meeting_id)
    run = dict(meeting.get("run") or {})
    # A run killed mid-flight may have saved events after its last `last_seq` write, so look at the events too
    seq = max([int(run.get("last_seq") or 0)] + [int(d.to_dict().get("seq", 0)) for d in ref.collection("events").stream()])
    error = {"message": RESTART_MESSAGE, "code": "internal", "retryable": True}
    events = []
    for event in ({"type": "error", **error}, {"type": "done", "status": "failed"}):
        seq += 1
        events.append({**event, "seq": seq, "ts": _now().isoformat()})
    for e in events:
        ref.collection("events").document(f"{e['seq']:06d}").set(e)
    run.update(status="failed", error=error, finished_at=_now(), last_seq=seq)
    ref.update({"status": "failed", "run": run})
    _meetings()._log(meeting_id, "System", RESTART_MESSAGE)


# ── Subscribers ────────────────────────────────────────────────────────────────

def subscribe(meeting_id: str) -> asyncio.Queue:
    """A queue that receives every event of this meeting from now on. Call it on the event loop."""
    queue: asyncio.Queue = asyncio.Queue()
    _subscribers.setdefault(meeting_id, set()).add(queue)
    return queue


def unsubscribe(meeting_id: str, queue: asyncio.Queue) -> None:
    subs = _subscribers.get(meeting_id)
    if subs:
        subs.discard(queue)
        if not subs:
            del _subscribers[meeting_id]


def _publish(meeting_id: str, event: dict) -> None:
    for queue in list(_subscribers.get(meeting_id, ())):
        queue.put_nowait(event)


def read_events(meeting_id: str, after: int = 0) -> list[dict]:
    """The persisted events with seq > after, in order (sync: Firestore)."""
    query = _meeting_ref(meeting_id).collection("events").order_by("seq")
    return [e for d in query.stream() if (e := d.to_dict()).get("seq", 0) > after]


# ── Public, sync entry points (called from route threads) ──────────────────────

def _require_loop() -> asyncio.AbstractEventLoop:
    if _loop is None:
        raise RuntimeError("The agent runner has not started")
    return _loop


def _schedule(meeting_id: str, mode: str, decisions: list[dict] | None = None, approver: dict | None = None) -> None:
    asyncio.run_coroutine_threadsafe(_spawn(meeting_id, mode, decisions, approver), _require_loop()).result(timeout=10)


def _claim(meeting_id: str, expected: tuple[str, ...], new_status: str) -> dict:
    """Move the meeting out of `expected` into `new_status` right away, so a second click is a conflict.
    Returns what it overwrote, so the caller can put it back if the run cannot be scheduled."""
    for _ in range(40):   # the run that just paused or failed may still be returning; give it a moment
        if not is_active(meeting_id):
            break
        time.sleep(0.05)
    snap = _meeting_ref(meeting_id).get()
    if not snap.exists:
        raise LookupError(meeting_id)
    meeting = snap.to_dict()
    if meeting.get("status") not in expected or is_active(meeting_id):
        raise RunConflict(f"The run is {meeting.get('status')}, not {' or '.join(expected)}")
    run = {**(meeting.get("run") or {}), "status": new_status, "error": None, "finished_at": None}
    _meeting_ref(meeting_id).update({"status": new_status, "run": run})
    return {"status": meeting.get("status"), "run": meeting.get("run") or {}}


def _claim_and_schedule(meeting_id: str, expected: tuple[str, ...], new_status: str, mode: str,
                        decisions: list[dict] | None = None, approver: dict | None = None) -> None:
    _require_loop()
    with _claim_lock:
        before = _claim(meeting_id, expected, new_status)
        try:
            _schedule(meeting_id, mode, decisions, approver)
        except BaseException:
            _meeting_ref(meeting_id).update(before)   # the run never started: leave the meeting as it was
            raise


def launch(key: str, make_coro) -> concurrent.futures.Future:
    """Run `make_coro()` as a tracked background task on the app's event loop (so `is_active(key)` is true while
    it runs and shutdown cancels it). For work that is not a meeting run, such as the follow-up agent. Callable
    from a route thread. Returns a future for the coroutine's result; callers that do not need it can ignore it."""
    result: concurrent.futures.Future = concurrent.futures.Future()

    async def wrapper():
        try:
            result.set_result(await make_coro())
        except asyncio.CancelledError:
            result.cancel()
            raise
        except BaseException as exc:
            result.set_exception(exc)

    async def spawn():
        if is_active(key):
            raise RunConflict(f"{key} is already running")
        task = asyncio.create_task(wrapper(), name=key)
        _tasks[key] = task
        task.add_done_callback(lambda t: _tasks.pop(key, None) if _tasks.get(key) is t else None)

    asyncio.run_coroutine_threadsafe(spawn(), _require_loop()).result(timeout=10)
    return result


def start_run(meeting_id: str) -> None:
    """Start a new run for a meeting that was just created."""
    _schedule(meeting_id, "start")


def resume_run(meeting_id: str, decisions: list[dict], approver: dict | None = None) -> None:
    """Continue after the approval interrupt with the reviewer's decisions. `approver` is the approving
    user's profile; their name and uid are recorded on the tasks and lessons the run writes."""
    _claim_and_schedule(meeting_id, ("awaiting_approval",), "executing", "resume", decisions, approver)


def retry_run(meeting_id: str) -> str:
    """After failed/cancelled: continue from the last checkpoint, or start over when there is none.
    Returns the status the meeting now has: `executing` when the run resumes after the approval gate, else `processing`."""
    loop = _require_loop()
    try:
        status = asyncio.run_coroutine_threadsafe(_retry_status(meeting_id), loop).result(timeout=30)
    except Exception:   # not knowing the checkpoint is not a reason to refuse the retry: the run works it out itself
        status = "processing"
    _claim_and_schedule(meeting_id, ("failed", "cancelled"), status, "retry")
    return status


def cancel_run(meeting_id: str) -> bool:
    """Stop the run (also while it waits for approval). False when there was nothing to stop (it had already ended).
    Raises StopPending when the run was asked to stop but is still winding down after CANCEL_WAIT_SECONDS."""
    return asyncio.run_coroutine_threadsafe(_cancel(meeting_id), _require_loop()).result(timeout=CANCEL_WAIT_SECONDS + 10)


# ── On the event loop ──────────────────────────────────────────────────────────

async def _spawn(meeting_id: str, mode: str, decisions: list[dict] | None, approver: dict | None) -> None:
    if is_active(meeting_id):
        raise RunConflict("A run is already live for this meeting")
    task = asyncio.create_task(_drive(meeting_id, mode, decisions, approver), name=f"run:{meeting_id}")
    _tasks[meeting_id] = task
    task.add_done_callback(lambda t: _tasks.pop(meeting_id, None) if _tasks.get(meeting_id) is t else None)


async def _retry_status(meeting_id: str) -> str:
    snap = await asyncio.to_thread(_meeting_ref(meeting_id).get)
    thread_id = ((snap.to_dict() or {}).get("run") or {}).get("thread_id") if snap.exists else None
    state = await get_meeting_graph().aget_state(run_config(thread_id)) if thread_id else None
    return _status_at(state)


def _status_at(state) -> str:
    """The meeting status a run continuing from this checkpoint has: after the approval gate it is already executing."""
    return "executing" if state is not None and state.values and state.next and state.next[0] in AFTER_APPROVAL else "processing"


async def _cancel(meeting_id: str) -> bool:
    task = _tasks.get(meeting_id)
    if task is not None and not task.done():
        task.cancel()
        await asyncio.wait({task}, timeout=CANCEL_WAIT_SECONDS)
        if not task.done():
            raise StopPending("The run was asked to stop but has not finished yet")
        # The run may have finished first (the cancel landed while its closing write was in flight)
        snap = await asyncio.to_thread(_meeting_ref(meeting_id).get)
        return snap.exists and snap.to_dict().get("status") == "cancelled"
    snap = await asyncio.to_thread(_meeting_ref(meeting_id).get)
    if snap.exists and snap.to_dict().get("status") in ("awaiting_approval", *ACTIVE_STATUSES):
        # Nothing is running: waiting for approval, or an orphan from a crash
        await _settle(await _Recorder.load(meeting_id), cancelled=True)
        return True
    return False


class _Recorder:
    """Numbers, saves and publishes the events of one meeting, and writes its status and `run` map.

    Only one recorder writes a meeting at a time (the live task, or a cancel when nothing is live), so the
    `run` map is kept here and written whole (Firestore and the test fake both take that)."""

    def __init__(self, meeting_id: str, run: dict):
        self.meeting_id, self.run = meeting_id, run
        self.seq = int(run.get("last_seq") or 0)
        self.node: str | None = None   # the node that has started and not finished
        self.closing: asyncio.Future | None = None   # set once the closing events are being written

    @classmethod
    async def load(cls, meeting_id: str) -> "_Recorder":
        snap = await asyncio.to_thread(_meeting_ref(meeting_id).get)
        if not snap.exists:
            raise LookupError(f"Meeting {meeting_id} not found")
        return cls(meeting_id, dict(snap.to_dict().get("run") or {}))

    def _stamp(self, event: dict) -> dict:
        self.seq += 1
        return {**event, "seq": self.seq, "ts": _now().isoformat()}

    def _save_events(self, events: list[dict]) -> None:
        for e in events:
            _meeting_ref(self.meeting_id).collection("events").document(f"{e['seq']:06d}").set(e)

    async def emit(self, event: dict) -> None:
        """Number, save (unless it is a token) and publish one live event."""
        stamped = self._stamp(event)
        if stamped["type"] != "token":
            await asyncio.to_thread(self._save_events, [stamped])
        _publish(self.meeting_id, stamped)

    async def begin(self, status: str, **run_fields) -> None:
        self.run.update(run_fields, status=status, last_seq=self.seq)
        await asyncio.to_thread(_meeting_ref(self.meeting_id).update, {"status": status, "run": self.run})

    async def finish(self, events: list[dict], status: str, run_fields: dict, meeting_fields: dict | None = None) -> None:
        """Save the closing events, then the final status, then publish. A client that sees the event can
        already read the new status."""
        stamped = [self._stamp(e) for e in events]
        self.run.update(run_fields, status=status, last_seq=self.seq)

        def write():
            self._save_events(stamped)
            _meeting_ref(self.meeting_id).update({"status": status, "run": self.run, **(meeting_fields or {})})

        async def close():
            await asyncio.to_thread(write)
            for e in stamped:
                _publish(self.meeting_id, e)

        # Shielded: a cancel that lands while this is being written must not skip the publish or start a
        # second set of closing events. `_settle` sees `closing` and only waits for this one.
        self.closing = asyncio.ensure_future(close())
        await asyncio.shield(self.closing)

    async def note(self, agent: str, action: str) -> None:
        """One line in the audit trail. Best effort: a failed log write must not fail the run."""
        try:
            await asyncio.to_thread(_meetings()._log, self.meeting_id, agent, action)
        except Exception as exc:
            log.warning("Could not write the log line for meeting %s: %s", self.meeting_id, describe_exc(exc))


async def _drive(meeting_id: str, mode: str, decisions: list[dict] | None = None, approver: dict | None = None) -> None:
    """Run the graph once (start, resume or retry) until it pauses, finishes or fails. Never raises."""
    rec = None
    try:
        rec = await _Recorder.load(meeting_id)
        with telemetry.run_span(meeting_id, mode):
            await _run_graph(rec, mode, decisions, approver)
    except asyncio.CancelledError:
        await _settle(rec, cancelled=True)
    except Exception as exc:
        log_failure(f"Agent run failed for meeting {meeting_id}")
        await _settle(rec, exc=exc)


async def _initial_state(meeting_id: str, meeting: dict) -> dict:
    team = await asyncio.to_thread(_meetings()._company_team, meeting["companyId"])
    people = await asyncio.to_thread(lambda: [p.to_dict() for p in _meeting_ref(meeting_id).collection("participants").stream()])
    date = meeting.get("date") or _now()
    return {
        "meeting_id": meeting_id, "company_id": meeting["companyId"], "user_uid": meeting.get("uploadedBy", ""),
        "meeting_title": meeting.get("title", ""), "meeting_date": date.isoformat() if hasattr(date, "isoformat") else str(date),
        "transcript": meeting.get("transcript", ""),
        "participants": [{"name": p.get("name", ""), "role": p.get("role", "employee")} for p in people],
        "roster": team, "team_manager_id": meeting.get("teamManagerId"),
    }


async def _prepare(rec: _Recorder, graph, mode: str, decisions: list[dict] | None, approver: dict | None):
    """(config, graph input, status while running, is it a new run) for a start, resume or retry."""
    thread_id = rec.run.get("thread_id")
    snap = await graph.aget_state(run_config(thread_id)) if thread_id and mode != "start" else None
    if mode == "resume":
        if snap is None or not snap.next or snap.next[0] != "approval":
            raise RuntimeError("The saved state of this run is gone (the server restarted). Retry to run it again.")
        who = {"approver_uid": (approver or {}).get("uid", ""), "approver_name": (approver or {}).get("name", "")}
        return run_config(thread_id), Command(resume=decisions, update=who), "executing", False
    if mode == "retry" and snap is not None and snap.values:
        return run_config(thread_id), None, _status_at(snap), False   # continue from the last checkpoint
    meeting = (await asyncio.to_thread(_meeting_ref(rec.meeting_id).get)).to_dict()
    run_number = int(rec.run.get("run_number") or 0) + 1
    thread_id = f"meeting:{rec.meeting_id}:run:{run_number}"
    rec.run.update(run_number=run_number, thread_id=thread_id)
    return run_config(thread_id), await _initial_state(rec.meeting_id, meeting), "processing", True


async def _run_graph(rec: _Recorder, mode: str, decisions: list[dict] | None, approver: dict | None) -> None:
    graph = get_meeting_graph()
    config, graph_input, status, fresh = await _prepare(rec, graph, mode, decisions, approver)
    telemetry.annotate_run(int(rec.run.get("run_number") or 0), rec.run.get("thread_id") or "")

    fields = {"error": None, "finished_at": None}
    if fresh:
        fields.update(started_at=_now(), usage={}, injection_warnings=[], unknown_terms=[])
    await rec.begin(status, **fields)

    approval_event = None
    async with aclosing(graph.astream(graph_input, config, stream_mode=["custom", "messages"])) as stream:
        async for kind, chunk in stream:
            if kind == "custom":
                if not isinstance(chunk, dict) or "type" not in chunk:
                    continue
                if chunk["type"] == "awaiting_approval":
                    approval_event = chunk   # sent below, once the usage and status are known
                    continue
                await _note_event(rec, chunk)
                await rec.emit(chunk)
            elif kind == "messages":
                message, meta = chunk
                text = message.text if isinstance(message.text, str) else ""
                if meta.get("langgraph_node") == "summarize" and text:
                    await rec.emit({"type": "token", "node": "summarize", "text": text})

    snap = await graph.aget_state(config)
    values = snap.values or {}
    usage = values.get("usage") or rec.run.get("usage") or {}
    if approval_event or (snap.next and snap.next[0] == "approval"):
        plan = (approval_event or {}).get("plan") or {"actions": values.get("scored_actions", [])}
        await rec.note("Human Approval", f"Waiting for approval of {len(plan['actions'])} proposed actions.")
        await rec.finish(
            [{"type": "usage", "usage": usage}, {"type": "awaiting_approval", "plan": plan}], "awaiting_approval",
            run_fields={"usage": usage, "injection_warnings": values.get("injection_warnings") or [],
                        "unknown_terms": (values.get("plan") or {}).get("unknown_terms") or []},
            meeting_fields={"plan": plan})
    elif snap.next:
        raise RuntimeError(f"The run stopped early before '{snap.next[0]}'")
    else:
        meeting_fields = {"plan": {"actions": values["scored_actions"]}} if values.get("scored_actions") else {}
        await rec.note("System", "Run completed.")
        await rec.finish([{"type": "usage", "usage": usage}, {"type": "done", "status": "completed"}], "completed",
                         run_fields={"usage": usage, "finished_at": _now()}, meeting_fields=meeting_fields)


async def _note_event(rec: _Recorder, event: dict) -> None:
    """Track the running node, and keep the existing audit trail (meetings/{id}/logs) filled in."""
    if event["type"] == "node":
        if event.get("status") == "started":
            rec.node = event.get("node")
        else:
            rec.node = None
            if event.get("summary"):
                await rec.note(NODE_AGENT.get(event.get("node"), "System"), event["summary"])
    elif event["type"] == "warning":
        await rec.note("System", f"Warning: {event.get('message', '')}")


# ── Failure ────────────────────────────────────────────────────────────────────

def safe_message(exc: BaseException) -> str:
    """The exception as one short line with keys and credentials removed."""
    return " ".join(scrub_secrets(f"{type(exc).__name__}: {exc}").split())[:MAX_ERROR_CHARS]


def log_failure(what: str) -> None:
    """Log the exception being handled, with its traceback but without any secrets in it."""
    log.error("%s\n%s", what, scrub_secrets(traceback.format_exc()))


def _classify(exc: BaseException, node: str | None) -> tuple[str, str]:
    """(error code, message) for an exception raised by the graph while `node` was running."""
    if isinstance(exc, QuotaExhausted) or is_quota_error(exc):
        return "quota", QUOTA_MESSAGE
    if isinstance(exc, ModelOverloaded):
        return "llm", OVERLOADED_MESSAGE
    return ("llm" if node in LLM_NODES else "tool" if node == "tools" else "internal"), safe_message(exc)


async def _settle(rec: _Recorder | None, *, exc: BaseException | None = None, cancelled: bool = False) -> None:
    """End a run that did not finish: status failed or cancelled, an error event and a done event."""
    if rec is None:
        return
    if rec.closing is not None:   # the run already ended on its own: keep that single outcome
        try:
            await asyncio.shield(rec.closing)
            return
        except Exception:
            pass   # the closing write itself failed, so record a failure below instead
    try:
        if cancelled and _shutting_down:   # the server is stopping, not the user
            code, message, cancelled = "internal", STOPPED_MESSAGE, False
        elif cancelled:
            code, message = "cancelled", "Stopped before it finished."
        else:
            code, message = _classify(exc, rec.node)
        status = "cancelled" if cancelled else "failed"
        error = {"message": message, "code": code, "retryable": True}
        usage = rec.run.get("usage") or {}
        try:   # what the nodes counted before the stop
            if rec.run.get("thread_id"):
                values = (await get_meeting_graph().aget_state(run_config(rec.run["thread_id"]))).values
                usage = (values or {}).get("usage") or usage
        except Exception as exc:
            log.debug("No usage to read for meeting %s: %s", rec.meeting_id, describe_exc(exc))
        await rec.note("System", f"Run {status}: {message}")
        await rec.finish([{"type": "error", **error}, {"type": "done", "status": status}], status,
                         run_fields={"error": error, "usage": usage, "finished_at": _now()})
    except Exception:
        log_failure(f"Could not record the end of the run for meeting {rec.meeting_id}")
