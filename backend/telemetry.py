"""OpenTelemetry for the agent: spans for runs, graph nodes, LLM calls and tool calls.

Span tree of one agent run:  agent.run -> agent.node.<name> -> gen_ai.chat <model> | agent.tool.<name>

* `setup_telemetry(app)` builds the tracer provider once (safe to call again), picks the exporter from the
  standard OTEL_* environment variables and instruments FastAPI.
* `FirestoreRunSpanProcessor` saves a small summary of every span that belongs to a meeting under
  `meetings/{id}/spans/{span_id}`; `GET /runs/{id}/trace` serves those. Writes happen on a background thread and
  never raise into the app.
* Spans never carry API keys, transcripts or prompts: only sizes, counts, the key *index*, and tool arguments
  truncated to TOOL_ARGS_MAX characters. Exception text is passed through `scrub_secrets`.
"""
import asyncio
import json
import logging
import os
import queue
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import datetime, timezone

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.resources import SERVICE_NAME, Resource
from opentelemetry.sdk.trace import ReadableSpan, SpanProcessor, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.trace import Status, StatusCode

from langgraph.errors import GraphBubbleUp

from agent.llm import QuotaExhausted, is_quota_error, scrub_secrets
from firebase_config import db

log = logging.getLogger(__name__)

TRACER_NAME = "cognition.agent"
DEFAULT_SERVICE_NAME = "cognition-agent"
TOOL_ARGS_MAX = 500
ERROR_TEXT_MAX = 300

MEETING_ID = "cognition.meeting_id"
ALLOWED_PREFIXES = ("cognition.", "gen_ai.")
ALLOWED_KEYS = ("error.type",)   # the summary keeps these too, so the trace can say why a span failed

tracer = trace.get_tracer(TRACER_NAME)

_provider: TracerProvider | None = None
_setup_lock = threading.Lock()
_current_meeting: ContextVar[str | None] = ContextVar("cognition_meeting_id", default=None)


# ── setup ──────────────────────────────────────────────────────────────────────

def _truthy(value: str | None) -> bool:
    return (value or "").strip().lower() in ("1", "true", "yes", "on")


def setup_telemetry(app=None) -> TracerProvider:
    """Create the tracer provider once and instrument `app`. Calling it again only instruments a new `app`."""
    global _provider
    with _setup_lock:
        if _provider is None:
            provider = TracerProvider(resource=Resource.create({SERVICE_NAME: os.getenv("OTEL_SERVICE_NAME") or DEFAULT_SERVICE_NAME}))
            try:
                if os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT"):
                    from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
                    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))   # endpoint and headers come from OTEL_* vars
                elif _truthy(os.getenv("OTEL_CONSOLE_EXPORTER")):
                    provider.add_span_processor(BatchSpanProcessor(ConsoleSpanExporter()))
            except Exception as exc:   # a bad exporter config must not stop the app or the Firestore trace
                log.warning("Could not set up the span exporter (%s); only the Firestore trace is kept", type(exc).__name__)
            provider.add_span_processor(FirestoreRunSpanProcessor())
            trace.set_tracer_provider(provider)
            _provider = provider
        if app is not None and not getattr(app, "_is_instrumented_by_opentelemetry", False):
            FastAPIInstrumentor.instrument_app(app, tracer_provider=_provider, excluded_urls="health")
        return _provider


def get_provider() -> TracerProvider | None:
    return _provider


# ── span helpers ───────────────────────────────────────────────────────────────

def _error_type(exc: BaseException) -> str:
    if isinstance(exc, asyncio.CancelledError):
        return "cancelled"
    if isinstance(exc, QuotaExhausted) or is_quota_error(exc):
        return "quota"
    return type(exc).__name__


def _is_control_flow(exc: BaseException) -> bool:
    """Normal ways out of a span that are not failures: a LangGraph interrupt (the approval gate) and a closed generator."""
    return isinstance(exc, (GraphBubbleUp, GeneratorExit))


def _mark_error(span, exc: BaseException) -> None:
    if _is_control_flow(exc):
        return
    kind, text = _error_type(exc), scrub_secrets(str(exc))[:ERROR_TEXT_MAX]
    span.set_attribute("error.type", kind)
    span.set_status(Status(StatusCode.ERROR, text or kind))
    span.add_event("exception", {"exception.type": type(exc).__name__, "exception.message": text})


@contextmanager
def _span(name: str, attributes: dict, meeting_id: str | None = None, *, root: bool = False):
    """A current span that records failures with scrubbed text. `meeting_id` defaults to the enclosing span's."""
    meeting_id = meeting_id or _current_meeting.get()
    attrs = {k: v for k, v in attributes.items() if v is not None}
    if meeting_id:
        attrs[MEETING_ID] = meeting_id
    token = _current_meeting.set(meeting_id)
    try:
        with tracer.start_as_current_span(name, context=otel_context.Context() if root else None, attributes=attrs,
                                          record_exception=False, set_status_on_exception=False) as span:
            try:
                yield span
            except BaseException as exc:
                _mark_error(span, exc)
                raise
    finally:
        try:
            _current_meeting.reset(token)
        except ValueError:   # reset from another context: the value was already scoped to that one
            pass


def run_span(meeting_id: str, mode: str):
    """The root span of one agent run (start, resume or retry). A fresh trace, not a child of the HTTP request."""
    return _span("agent.run", {"cognition.run_mode": mode}, meeting_id, root=True)


def followup_run_span(company_id: str, run_id: str, mode: str):
    """The root span of one follow-up run (start or approve), a fresh trace like `run_span` but tied to a company, not a meeting."""
    return _span("agent.run", {"cognition.run_mode": mode, "cognition.agent": "followups",
                               "cognition.company_id": company_id, "cognition.run_id": run_id}, root=True)


def annotate_run(run_number: int, thread_id: str) -> None:
    """Add the run number and thread id to the current `agent.run` span, once the run service knows them."""
    span = trace.get_current_span()
    span.set_attribute("cognition.run_number", run_number)
    span.set_attribute("cognition.thread_id", thread_id)


def node_span(name: str, meeting_id: str | None = None):
    return _span(f"agent.node.{name}", {"cognition.node": name}, meeting_id)


def llm_span(model: str, tier: str, meeting_id: str | None = None):
    return _span(f"gen_ai.chat {model}", {"gen_ai.system": "gemini", "gen_ai.request.model": model,
                                         "gen_ai.operation.name": "chat", "cognition.tier": tier}, meeting_id)


def record_llm_result(span, input_tokens: int | None, output_tokens: int | None, key_index: int | None,
                      model: str | None = None) -> None:
    """After a model call: token usage, the model that answered (it can be the fallback) and which API key
    (by index, never the key) served it."""
    if model:
        span.set_attribute("gen_ai.request.model", model)
        span.update_name(f"gen_ai.chat {model}")
    if input_tokens is not None:
        span.set_attribute("gen_ai.usage.input_tokens", int(input_tokens))
    if output_tokens is not None:
        span.set_attribute("gen_ai.usage.output_tokens", int(output_tokens))
    if key_index is not None:
        span.set_attribute("cognition.key_index", int(key_index))


@contextmanager
def tool_span(tool_name: str, meeting_id: str | None = None, args: dict | None = None):
    """A tool call. `cognition.tool.ok` is set when it ends; the caller may add `cognition.tool.result_chars`."""
    shown = scrub_secrets(json.dumps(args, ensure_ascii=False, default=str))[:TOOL_ARGS_MAX] if args else None
    with _span(f"agent.tool.{tool_name}", {"gen_ai.tool.name": tool_name, "cognition.tool.args": shown}, meeting_id) as span:
        try:
            yield span
        except BaseException:
            span.set_attribute("cognition.tool.ok", False)
            raise
        span.set_attribute("cognition.tool.ok", True)


# ── Firestore summary of a run's spans ─────────────────────────────────────────

def span_kind(name: str) -> str:
    if name == "agent.run":
        return "run"
    for prefix, kind in (("agent.node.", "node"), ("gen_ai.", "llm"), ("agent.tool.", "tool")):
        if name.startswith(prefix):
            return kind
    return "http"


def _iso(ns: int) -> str:
    return datetime.fromtimestamp(ns / 1e9, tz=timezone.utc).isoformat()


def summarize_span(span: ReadableSpan) -> dict:
    ctx, parent = span.get_span_context(), span.parent
    start, end = span.start_time or 0, span.end_time or span.start_time or 0
    attrs = {k: v for k, v in (span.attributes or {}).items()
             if (k.startswith(ALLOWED_PREFIXES) or k in ALLOWED_KEYS) and isinstance(v, (str, int, float, bool))}
    return {
        "name": span.name, "kind": span_kind(span.name), "start": _iso(start), "start_ns": start, "duration_ms": round((end - start) / 1e6, 2),
        "status": "error" if span.status.status_code == StatusCode.ERROR else "ok", "attributes": attrs,
        "span_id": format(ctx.span_id, "016x"), "parent_id": format(parent.span_id, "016x") if parent else None,
    }


class FirestoreRunSpanProcessor(SpanProcessor):
    """Saves a summary of every span that carries `cognition.meeting_id` to `meetings/{id}/spans/{span_id}`.

    `on_end` only queues the summary; one daemon thread does the Firestore writes. A failed write is logged once
    and dropped, and a full queue drops new spans: telemetry must never slow down or break a run."""

    def __init__(self, max_queue: int = 2000):
        self._queue: queue.Queue = queue.Queue(maxsize=max_queue)
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._warned = False

    def on_end(self, span: ReadableSpan) -> None:
        try:
            meeting_id = (span.attributes or {}).get(MEETING_ID)
            if not meeting_id:
                return
            summary = summarize_span(span)
            self._ensure_thread()
            self._queue.put_nowait((str(meeting_id), summary))
        except Exception:   # a full queue or a bad span: drop it
            self._warn_once("Could not queue a span for Firestore")

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Wait until everything queued so far is written (or `timeout_millis` passed)."""
        try:
            self._ensure_thread()
            done = threading.Event()
            self._queue.put(done, timeout=timeout_millis / 1000)
            return done.wait(timeout_millis / 1000)
        except Exception:
            return False

    def shutdown(self) -> None:
        self.force_flush(5000)

    def _ensure_thread(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._work, name="firestore-span-writer", daemon=True)
                self._thread.start()

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if isinstance(item, threading.Event):   # a flush marker: everything before it is written
                    item.set()
                else:
                    self._write(*item)
            except Exception as exc:
                self._warn_once(f"Could not save a span to Firestore: {type(exc).__name__}")
            finally:
                self._queue.task_done()

    @staticmethod
    def _write(meeting_id: str, summary: dict) -> None:
        doc_id = summary["span_id"]
        db.collection("meetings").document(meeting_id).collection("spans").document(doc_id).set(summary)

    def _warn_once(self, message: str) -> None:
        if not self._warned:
            self._warned = True
            log.warning("%s (further failures are not logged)", message)
