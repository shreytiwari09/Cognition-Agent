"""Shared fixtures and helpers for the run, telemetry and follow-up tests (the `env` fixture, sample users, upload helpers)."""
import asyncio
import time
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

import access
import auth_middleware
from agent import actions, graph as graph_module, llm, memory, runner, tools
from agent.schemas import ActionPlan, ExtractedItem, ExtractionResult, PlannedAction
from main import app
from routes import meetings
from tests.fake_firestore import FakeDb
from tests.fakes import ScriptSet, ScriptedChatModel, ai_calls, tool_call


CO = "co_1"
OWNER = {"uid": "owner", "name": "Olivia Owner", "role": "pm", "companyId": CO}
MGR = {"uid": "mgrA", "name": "Alan Alpha", "role": "manager", "companyId": CO}
PRIYA = {"uid": "priya", "name": "Priya Shah", "role": "employee", "companyId": CO, "managerId": "mgrA", "jobTitle": "Designer"}
RAHUL = {"uid": "rahul", "name": "Rahul Mehta", "role": "employee", "companyId": CO, "managerId": "mgrA"}
OUTSIDER = {"uid": "out", "name": "Eve Else", "role": "pm", "companyId": "co_2"}

TRANSCRIPT = (
    "Alan: Priya, please redo the pricing page copy by Friday.\n"
    "Priya: I will redo the pricing page copy by Friday.\n"
    "Alan: We decided to launch the new pricing on October 15th.\n"
    "Alan: The payment provider sandbox may be flaky, which is a risk for the launch.\n"
)
TASK = ExtractedItem(type="task", title="Redo pricing page copy", description="Rewrite the pricing page copy", owner_name="Priya",
                     deadline_text="by Friday", speaker="Priya", evidence_quote="I will redo the pricing page copy by Friday")
DECISION = ExtractedItem(type="decision", title="Launch new pricing on October 15th", description="Pricing launches on 15 October",
                         speaker="Alan", evidence_quote="We decided to launch the new pricing on October 15th")
RISK = ExtractedItem(type="risk", title="Payment sandbox may be flaky", description="The sandbox may fail during the launch", speaker="Alan",
                     evidence_quote="The payment provider sandbox may be flaky", severity="high", mitigation="Use recorded fixtures")
EXTRACTION = ExtractionResult(items=[TASK, DECISION, RISK])
MOM = "## Executive Summary\nThe team agreed on the pricing launch."
UPLOAD = {"title": "Pricing sync", "participants": [{"name": "Alan Alpha", "role": "manager"}, {"name": "Priya Shah"}],
          "transcript": TRANSCRIPT}
APPROVE_ALL = {"decisions": [{"action_id": f"a{i}", "decision": "approve"} for i in range(3)]}


def seed() -> dict:
    data = {f"users/{u['uid']}": {k: v for k, v in u.items() if k != "uid"} for u in (OWNER, MGR, PRIYA, RAHUL, OUTSIDER)}
    data["meetings/mDone"] = {"companyId": CO, "status": "completed", "teamManagerId": "mgrA", "uploadedBy": "mgrA",
                              "memberUids": [], "title": "Old", "transcript": "x", "run": {"run_number": 1, "status": "completed"}}
    return data


class BlockingModel(ScriptedChatModel):
    """The first structured-output call waits forever, until the run is cancelled."""
    gate: Any = None

    def with_structured_output(self, schema, **kwargs):
        inner = super().with_structured_output(schema, **kwargs)
        gate = self.gate

        async def call(messages, config=None):
            if gate["block"]:
                gate["block"] = False
                gate["reached"].set()
                await asyncio.Event().wait()
            return await inner.ainvoke(messages, config)

        return RunnableLambda(call)


@pytest.fixture
def env(monkeypatch):
    for var in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "DATABASE_URL", "RUNS_PER_USER_PER_DAY"):
        monkeypatch.delenv(var, raising=False)
    memory.reset_memory_for_tests()
    graph_module.reset_meeting_graph()
    scripts = ScriptSet()
    llm.set_model_factory(scripts.factory)
    fake = FakeDb(seed())
    for module in (meetings, access, auth_middleware, tools, actions, graph_module, runner):
        monkeypatch.setattr(module, "db", fake)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, db=fake, scripts=scripts, monkeypatch=monkeypatch)
    app.dependency_overrides.clear()
    llm.set_model_factory(None)
    graph_module.reset_meeting_graph()
    memory.reset_memory_for_tests()


def as_user(user):
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: user


def plan_call(*acts: PlannedAction):
    return ai_calls(tool_call("submit_plan", ActionPlan(actions=list(acts)).model_dump(), "submit1"))


def script_run(env, mom=MOM):
    """One full run: extract, a plan with one create per item, then the minutes."""
    env.scripts.main.script += [EXTRACTION, plan_call(*[PlannedAction(item_index=i, kind="create", reason="No existing work.",
                                                                       owner_name="Priya Shah" if i == 0 else "unassigned")
                                                        for i in range(3)])]
    env.scripts.cheap.script += [AIMessage(content=mom)]


def upload(env, user=MGR, **overrides) -> str:
    as_user(user)
    r = env.client.post("/meetings/upload-transcript", json={**UPLOAD, **overrides})
    assert r.status_code == 200, r.text
    return r.json()["meeting_id"]


def meeting_doc(env, mid) -> dict:
    return env.db.data[f"meetings/{mid}"]


def wait_for_status(env, mid, status, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if meeting_doc(env, mid)["status"] == status:
            return
        time.sleep(0.01)
    run = meeting_doc(env, mid).get("run")
    raise AssertionError(f"meeting {mid} is {meeting_doc(env, mid)['status']!r}, expected {status!r} within {timeout}s; run={run}")
