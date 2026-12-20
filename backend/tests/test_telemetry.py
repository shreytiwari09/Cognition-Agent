"""Tracing: span tree of an agent run, LLM and tool attributes, the Firestore span summaries and the trace route.

Spans are captured with an in-memory exporter on the app's real tracer provider; the Firestore processor is tested
on a private provider with a fake database."""
import json
import logging
import time

import pytest
from langchain_core.messages import AIMessage
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

import telemetry
from agent.llm import QuotaExhausted
from agent.schemas import PlannedAction
from main import app
from routes import runs
from tests.fake_firestore import FakeDb
from tests.fakes import ai_calls, tool_call
from tests.helpers import (APPROVE_ALL, EXTRACTION, MGR, MOM, OUTSIDER, PRIYA, as_user, env,  # noqa: F401  (env is a fixture)
                             plan_call, upload, wait_for_status)


@pytest.fixture(scope="module")
def exporter():
    exp = InMemorySpanExporter()
    telemetry.setup_telemetry(app).add_span_processor(SimpleSpanProcessor(exp))
    return exp


@pytest.fixture
def spans(exporter, env):
    exporter.clear()
    for module in (telemetry, runs):   # the span summaries are written to, and the trace route reads from, the test's fake Firestore
        env.monkeypatch.setattr(module, "db", env.db)
    return exporter


def finished(exporter, name=None, count=1, timeout=5.0):
    """The finished spans (named `name`), once at least `count` exist: a run ends its root span after its status is saved."""
    deadline = time.monotonic() + timeout
    while True:
        found = [s for s in exporter.get_finished_spans() if name is None or s.name == name]
        if len(found) >= count or time.monotonic() > deadline:
            return found
        time.sleep(0.01)


def settle(exporter, mid, roots=1):
    """Wait for the run's root span(s) to end and for every summary to be written to Firestore."""
    finished(exporter, "agent.run", roots)
    assert telemetry.get_provider().force_flush()


def by_name(spans_):
    return {s.name: s for s in spans_}


def parent_name(span, spans_):
    return next((s.name for s in spans_ if s.context.span_id == span.parent.span_id), None) if span.parent else None


def scripted_run_with_tools(env):
    """extract, then one round of two tools, then the plan, then the minutes."""
    plan = plan_call(*[PlannedAction(item_index=i, kind="create", reason="No existing work.",
                                     owner_name="Priya Shah" if i == 0 else "unassigned") for i in range(3)])
    env.scripts.main.script += [
        EXTRACTION,
        ai_calls(tool_call("search_roster", {"names": ["Priya"]}, "c1"), tool_call("resolve_deadline", {"texts": ["by Friday"]}, "c2")),
        plan]
    env.scripts.cheap.script += [AIMessage(content=MOM)]


# ── span tree ────────────────────────────────────────────────────────────────

def test_a_run_produces_nested_run_node_llm_and_tool_spans(spans, env):
    scripted_run_with_tools(env)
    mid = upload(env)
    wait_for_status(env, mid, "awaiting_approval")
    settle(spans, mid)
    all_spans = [s for s in spans.get_finished_spans() if s.attributes.get("cognition.meeting_id") == mid]

    root = by_name(all_spans)["agent.run"]
    assert root.parent is None and root.status.status_code != StatusCode.ERROR
    assert root.attributes["cognition.run_number"] == 1 and root.attributes["cognition.thread_id"] == f"meeting:{mid}:run:1"
    assert root.attributes["cognition.run_mode"] == "start"
    assert {s.context.trace_id for s in all_spans} == {root.context.trace_id}   # one trace per run

    nodes = [s for s in all_spans if s.name.startswith("agent.node.")]
    assert {s.attributes["cognition.node"] for s in nodes} == {"guard", "extract", "planner", "tools", "plan_ready", "score"}
    assert all(parent_name(s, all_spans) == "agent.run" for s in nodes)

    llm_spans = [s for s in all_spans if s.name.startswith("gen_ai.chat")]
    assert len(llm_spans) == 3                                            # extract, two planner rounds
    for s in llm_spans:
        a = s.attributes
        assert a["gen_ai.system"] == "gemini" and a["gen_ai.operation.name"] == "chat" and a["cognition.tier"] == "main"
        assert s.name == f"gen_ai.chat {a['gen_ai.request.model']}"
        assert (a["gen_ai.usage.input_tokens"], a["gen_ai.usage.output_tokens"]) == (100, 20)
        assert a["cognition.key_index"] == 0                              # an index, never the key
        assert parent_name(s, all_spans) in ("agent.node.extract", "agent.node.planner")
    assert sorted(parent_name(s, all_spans) for s in llm_spans) == ["agent.node.extract", "agent.node.planner", "agent.node.planner"]

    tool_spans = {s.attributes["gen_ai.tool.name"]: s for s in all_spans if s.name.startswith("agent.tool.")}
    assert set(tool_spans) == {"search_roster", "resolve_deadline"}
    for name, s in tool_spans.items():
        assert s.name == f"agent.tool.{name}" and parent_name(s, all_spans) == "agent.node.tools"
        assert s.attributes["cognition.tool.ok"] is True and s.attributes["cognition.tool.result_chars"] > 0
    # only what the model passed is recorded: no roster, transcript or store
    assert json.loads(tool_spans["search_roster"].attributes["cognition.tool.args"]) == {"names": ["Priya"]}
    assert json.loads(tool_spans["resolve_deadline"].attributes["cognition.tool.args"]) == {"texts": ["by Friday"]}

    everything = json.dumps([dict(s.attributes) for s in all_spans])
    assert "pricing page copy" not in everything and "Rahul" not in everything   # no transcript or roster text

    approve = env.client.post(f"/runs/{mid}/approve", json=APPROVE_ALL)       # the second half is its own root span
    assert approve.status_code == 200
    wait_for_status(env, mid, "completed")
    settle(spans, mid, roots=2)
    roots = [s for s in spans.get_finished_spans() if s.name == "agent.run" and s.attributes.get("cognition.meeting_id") == mid]
    assert sorted(s.attributes["cognition.run_mode"] for s in roots) == ["resume", "start"]
    assert {s.attributes["cognition.run_number"] for s in roots} == {1}


def test_tool_args_are_cut_to_500_characters(spans, env):
    with telemetry.tool_span("verify_quote", "m1", {"quotes": ["x" * 2000]}):
        pass
    span = finished(spans, "agent.tool.verify_quote")[-1]
    assert len(span.attributes["cognition.tool.args"]) == telemetry.TOOL_ARGS_MAX


# ── errors ───────────────────────────────────────────────────────────────────

def test_a_quota_error_marks_the_llm_node_and_run_spans_as_errors(spans, env):
    env.scripts.main.script.append(QuotaExhausted("all keys"))
    env.scripts.cheap.script.append(QuotaExhausted("all keys"))   # the cheap model, tried next, is out too
    mid = upload(env)
    wait_for_status(env, mid, "failed")
    settle(spans, mid)
    all_spans = [s for s in spans.get_finished_spans() if s.attributes.get("cognition.meeting_id") == mid]

    llm_span = next(s for s in all_spans if s.name.startswith("gen_ai.chat"))
    assert llm_span.status.status_code == StatusCode.ERROR and llm_span.attributes["error.type"] == "quota"
    assert "gen_ai.usage.input_tokens" not in llm_span.attributes
    assert [e.name for e in llm_span.events] == ["exception"]
    assert by_name(all_spans)["agent.node.extract"].status.status_code == StatusCode.ERROR
    assert by_name(all_spans)["agent.run"].status.status_code == StatusCode.ERROR
    assert by_name(all_spans)["agent.run"].attributes["error.type"] == "quota"

    docs = [v for k, v in env.db.data.items() if k.startswith(f"meetings/{mid}/spans/")]   # the summary says the same
    summary = next(d for d in docs if d["kind"] == "llm")
    assert summary["status"] == "error" and summary["attributes"]["error.type"] == "quota"


def test_secrets_in_an_exception_do_not_reach_the_span(spans, env):
    secret = "AIzaSyA1234567890abcdefghijklmnopqrstu"
    env.scripts.main.script.append(RuntimeError(f"Request failed key={secret} Bearer abc.def.ghi"))
    mid = upload(env)
    wait_for_status(env, mid, "failed")
    settle(spans, mid)
    mine = [s for s in spans.get_finished_spans() if s.attributes.get("cognition.meeting_id") == mid]
    llm_span = next(s for s in mine if s.name.startswith("gen_ai.chat"))
    assert llm_span.attributes["error.type"] == "RuntimeError"
    text = json.dumps([(s.status.description, [dict(e.attributes) for e in s.events]) for s in mine])
    assert secret not in text and "abc.def.ghi" not in text and "[hidden]" in text


# ── Firestore summaries ──────────────────────────────────────────────────────

@pytest.fixture
def processor_env(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr(telemetry, "db", fake)
    processor = telemetry.FirestoreRunSpanProcessor()
    provider = TracerProvider()
    provider.add_span_processor(processor)
    yield fake, processor, provider.get_tracer("test")
    provider.shutdown()


def test_the_processor_writes_only_spans_of_a_meeting_with_allowed_attributes(processor_env):
    fake, processor, tracer = processor_env
    with tracer.start_as_current_span("agent.node.extract", attributes={
            "cognition.meeting_id": "m1", "cognition.node": "extract", "gen_ai.usage.input_tokens": 5, "error.type": "quota",
            "http.url": "http://x", "authorization": "Bearer nope", "cognition.nothing": None}):
        with tracer.start_as_current_span("gen_ai.chat gemini", attributes={"cognition.meeting_id": "m1", "gen_ai.system": "gemini"}):
            pass
    with tracer.start_as_current_span("GET /health", attributes={"http.method": "GET"}):   # no meeting id: not stored
        pass
    assert processor.force_flush()

    docs = {k: v for k, v in fake.data.items() if "/spans/" in k}
    assert len(docs) == 2 and all(k.startswith("meetings/m1/spans/") for k in docs)
    node = next(v for v in docs.values() if v["kind"] == "node")
    assert node["name"] == "agent.node.extract" and node["status"] == "ok" and node["duration_ms"] >= 0
    assert node["attributes"] == {"cognition.meeting_id": "m1", "cognition.node": "extract", "gen_ai.usage.input_tokens": 5,
                                  "error.type": "quota"}
    assert node["start"].endswith("+00:00") and node["parent_id"] is None
    llm_doc = next(v for v in docs.values() if v["kind"] == "llm")
    assert llm_doc["parent_id"] == node["span_id"] and llm_doc["attributes"] == {"cognition.meeting_id": "m1", "gen_ai.system": "gemini"}
    assert {k.rsplit("/", 1)[1] for k in docs} == {node["span_id"], llm_doc["span_id"]}


def test_the_processor_swallows_firestore_errors_and_logs_once(processor_env, monkeypatch, caplog):
    _, processor, tracer = processor_env

    class Broken:
        def collection(self, *_):
            raise RuntimeError("firestore is down: key=AIzaSyA1234567890abcdefghijklmnopqrstu")

    monkeypatch.setattr(telemetry, "db", Broken())
    with caplog.at_level(logging.WARNING, logger="telemetry"):
        for _ in range(3):
            with tracer.start_as_current_span("agent.node.guard", attributes={"cognition.meeting_id": "m1"}):
                pass
        assert processor.force_flush()
    warnings = [r for r in caplog.records if r.name == "telemetry"]
    assert len(warnings) == 1 and "AIza" not in warnings[0].getMessage()
    # and it keeps working afterwards
    fake = FakeDb()
    monkeypatch.setattr(telemetry, "db", fake)
    with tracer.start_as_current_span("agent.tool.x", attributes={"cognition.meeting_id": "m2"}):
        pass
    assert processor.force_flush() and any(k.startswith("meetings/m2/spans/") for k in fake.data)


def test_a_full_queue_drops_spans_instead_of_blocking(monkeypatch):
    monkeypatch.setattr(telemetry, "db", FakeDb())
    processor = telemetry.FirestoreRunSpanProcessor(max_queue=1)
    provider = TracerProvider()
    provider.add_span_processor(processor)
    tracer = provider.get_tracer("test")
    monkeypatch.setattr(processor, "_ensure_thread", lambda: None)   # nothing drains the queue
    for _ in range(3):
        with tracer.start_as_current_span("agent.node.guard", attributes={"cognition.meeting_id": "m1"}):
            pass
    assert processor._queue.qsize() == 1


# ── setup ────────────────────────────────────────────────────────────────────

def test_setup_is_idempotent_and_instruments_the_app_once(exporter):
    provider = telemetry.setup_telemetry(app)
    assert telemetry.setup_telemetry(app) is provider
    assert getattr(app, "_is_instrumented_by_opentelemetry", False) is True
    assert provider.resource.attributes["service.name"] == "cognition-agent"


# ── GET /runs/{id}/trace ─────────────────────────────────────────────────────

def test_trace_returns_the_spans_sorted_by_start_and_needs_full_view(spans, env):
    scripted_run_with_tools(env)
    mid = upload(env)
    wait_for_status(env, mid, "awaiting_approval")
    settle(spans, mid)

    r = env.client.get(f"/runs/{mid}/trace")
    assert r.status_code == 200
    body = r.json()["spans"]
    starts = [s["start"] for s in body]
    assert starts == sorted(starts) and len(body) >= 10
    assert {s["kind"] for s in body} == {"run", "node", "llm", "tool"}
    assert body[0]["name"] == "agent.run" and body[0]["status"] == "ok"
    assert {"name", "kind", "start", "duration_ms", "status", "attributes"} <= set(body[0])
    tool = next(s for s in body if s["kind"] == "tool" and s["attributes"]["gen_ai.tool.name"] == "search_roster")
    assert tool["attributes"]["cognition.tool.ok"] is True and tool["parent_id"] is not None
    llm_doc = next(s for s in body if s["kind"] == "llm")
    assert llm_doc["attributes"]["gen_ai.usage.input_tokens"] == 100 and llm_doc["attributes"]["cognition.key_index"] == 0

    for user in (PRIYA, OUTSIDER):   # a participant (member view) and someone from another company
        as_user(user)
        assert env.client.get(f"/runs/{mid}/trace").status_code == 403
    assert env.client.get("/runs/nope/trace").status_code == 404
    as_user(MGR)
    env.db.data["meetings/mDone/spans/b"] = {"name": "agent.run", "kind": "run", "start": "2026-01-02T00:00:00+00:00",
                                              "duration_ms": 1, "status": "ok", "attributes": {}}
    env.db.data["meetings/mDone/spans/a"] = {"name": "agent.node.guard", "kind": "node", "start": "2026-01-01T00:00:00+00:00",
                                              "duration_ms": 1, "status": "ok", "attributes": {}}
    assert [s["name"] for s in env.client.get("/runs/mDone/trace").json()["spans"]] == ["agent.node.guard", "agent.run"]
    assert env.client.get(f"/runs/{mid}/trace").json()["spans"][0]["name"] == "agent.run"   # other meetings' spans stay apart


def test_the_summary_keeps_a_numeric_start_ns_and_the_trace_breaks_start_ties_by_it(spans, env):
    processor = telemetry.FirestoreRunSpanProcessor()
    provider = TracerProvider()
    provider.add_span_processor(processor)
    env_db = FakeDb()
    env.monkeypatch.setattr(telemetry, "db", env_db)
    with provider.get_tracer("t").start_as_current_span("agent.run", attributes={"cognition.meeting_id": "m1"}):
        pass
    assert processor.force_flush()
    doc = next(v for k, v in env_db.data.items() if "/spans/" in k)
    assert isinstance(doc["start_ns"], int) and doc["start"].startswith("20")

    as_user(MGR)
    same = "2026-01-01T00:00:00.000001+00:00"   # parent and child began in the same microsecond
    base = {"kind": "node", "start": same, "duration_ms": 1, "status": "ok", "attributes": {}}
    env.db.data["meetings/mDone/spans/child"] = {**base, "name": "child", "start_ns": 1_767_225_600_000_001_500}
    env.db.data["meetings/mDone/spans/parent"] = {**base, "name": "parent", "start_ns": 1_767_225_600_000_001_100}
    assert [s["name"] for s in env.client.get("/runs/mDone/trace").json()["spans"]] == ["parent", "child"]
    provider.shutdown()


def test_an_interrupt_or_closed_generator_is_not_recorded_as_an_error_span(exporter):
    from langgraph.errors import GraphInterrupt
    exporter.clear()
    with pytest.raises(GraphInterrupt):
        with telemetry.node_span("approval", "m1"):
            raise GraphInterrupt()
    with pytest.raises(GeneratorExit):
        with telemetry.node_span("gen", "m1"):
            raise GeneratorExit()
    with pytest.raises(ValueError):
        with telemetry.node_span("boom", "m1"):
            raise ValueError("bad")
    done = {s.name: s for s in exporter.get_finished_spans()}
    assert done["agent.node.approval"].status.status_code != StatusCode.ERROR and "error.type" not in done["agent.node.approval"].attributes
    assert done["agent.node.gen"].status.status_code != StatusCode.ERROR
    assert done["agent.node.boom"].status.status_code == StatusCode.ERROR


def test_a_broken_exporter_config_still_leaves_the_firestore_trace(monkeypatch, caplog):
    monkeypatch.setattr(telemetry, "_provider", None)
    monkeypatch.setattr(telemetry.trace, "set_tracer_provider", lambda p: None)
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")

    def boom(*a, **k):
        raise ValueError("bad endpoint")

    monkeypatch.setattr(telemetry, "BatchSpanProcessor", boom)
    with caplog.at_level(logging.WARNING, logger="telemetry"):
        provider = telemetry.setup_telemetry()
    assert any(isinstance(p, telemetry.FirestoreRunSpanProcessor) for p in provider._active_span_processor._span_processors)
    assert any("span exporter" in r.getMessage() for r in caplog.records)
    provider.shutdown()
