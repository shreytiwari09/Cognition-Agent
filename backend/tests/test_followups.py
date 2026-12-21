"""The follow-up agent: its graph (scripted model, in-memory checkpointer and store, fake Firestore), the routes and the cron."""
import json
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

import access
import auth_middleware
from agent import followup_graph, followup_runner, graph as graph_module, llm, memory, runner, tools
from agent.followup_graph import MAX_TOOL_CALLS, build_followup_graph, find_candidates, run_config
from agent.llm import QuotaExhausted
from agent.schemas import FollowupDraft, FollowupPlan
from main import app
from routes import demo, followups, meetings
from tests.fake_firestore import FakeDb
from tests.fakes import ScriptSet, ai_calls, tool_call

CO, OTHER_CO = "co_1", "co_2"
NOW = datetime.now(timezone.utc)


def days_ago(n: int) -> datetime:
    return NOW - timedelta(days=n)


def due(n_days_ago: int) -> str:
    return (NOW - timedelta(days=n_days_ago)).date().isoformat()


OWNER = {"name": "Olivia Owner", "role": "pm", "companyId": CO}
MGR_A = {"name": "Alan Alpha", "role": "manager", "companyId": CO}
MGR_B = {"name": "Beth Bravo", "role": "manager", "companyId": CO}
PRIYA = {"name": "Priya Shah", "role": "employee", "companyId": CO, "managerId": "mgrA"}
RAHUL = {"name": "Rahul Mehta", "role": "employee", "companyId": CO, "managerId": "mgrA"}
SARA = {"name": "Sara Khan", "role": "employee", "companyId": CO, "managerId": "mgrB"}
OUTSIDER = {"name": "Eve Else", "role": "pm", "companyId": OTHER_CO}
USERS = {"owner": OWNER, "mgrA": MGR_A, "mgrB": MGR_B, "priya": PRIYA, "rahul": RAHUL, "sara": SARA, "out": OUTSIDER}


def task(title, owner, team, **kw) -> dict:
    return {"title": title, "companyId": CO, "owner_uid": owner, "assigned_to": USERS[owner]["name"].lower(), "status": "in_progress",
            "validated": "approved", "teamManagerId": team, "progress": 20, "deadline_date": due(-30),
            "statusUpdatedAt": days_ago(1), "createdAt": days_ago(40), **kw}


def seed() -> dict:
    data = {f"users/{uid}": u for uid, u in USERS.items()}
    data |= {f"companies/{CO}": {"name": "Acme"}, f"companies/{OTHER_CO}": {"name": "Other"},
             f"companies/co_demo": {"name": "Demo", "isDemo": True}}
    data |= {
        "tasks/t_over": task("Redo pricing page copy", "priya", "mgrA", deadline_date=due(10)),
        "tasks/t_old": task("Fix BMS webhook retries", "rahul", "mgrA", deadline_date=due(12), lastFollowupAt=days_ago(8)),
        "tasks/t_stale": task("Write the onboarding guide", "rahul", "mgrA", statusUpdatedAt=days_ago(20)),
        "tasks/t_sara": task("Audit the vendor invoices", "sara", "mgrB", deadline_date=due(3)),
        # not candidates
        "tasks/t_recent": task("Draft the launch email", "priya", "mgrA", deadline_date=due(9), lastFollowupAt=days_ago(2)),
        "tasks/t_fresh": task("Plan the offsite", "priya", "mgrA"),
        "tasks/t_done": task("Ship the changelog", "priya", "mgrA", deadline_date=due(9), status="done"),
        "tasks/t_rejected": task("Rejected idea", "priya", "mgrA", deadline_date=due(9), validated="rejected"),
        "tasks/t_nobody": {**task("Nobody owns this", "priya", "mgrA", deadline_date=due(9)), "owner_uid": None, "assigned_to": "unassigned"},
        "tasks/t_other": {**task("Other company task", "out", None, deadline_date=due(9)), "companyId": OTHER_CO},
    }
    return data


@pytest.fixture
def env(monkeypatch):
    for var in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "DATABASE_URL", "FOLLOWUP_CRON_SECRET"):
        monkeypatch.delenv(var, raising=False)
    memory.reset_memory_for_tests()
    followup_graph.reset_followup_graph()
    scripts = ScriptSet()
    llm.set_model_factory(scripts.factory)
    fake = FakeDb(seed())
    for module in (followup_graph, followup_runner, tools, access, auth_middleware, graph_module, runner):
        monkeypatch.setattr(module, "db", fake)
    auth_middleware.profile_cache.clear()
    yield SimpleNamespace(db=fake, scripts=scripts, monkeypatch=monkeypatch)
    app.dependency_overrides.clear()
    auth_middleware.profile_cache.clear()
    llm.set_model_factory(None)
    followup_graph.reset_followup_graph()
    memory.reset_memory_for_tests()


def submit(*drafts: FollowupDraft, call_id: str = "submit1"):
    return ai_calls(tool_call("submit_followups", FollowupPlan(drafts=list(drafts)).model_dump(), call_id))


def nudge(task_id, message="Hi, how is it going?") -> FollowupDraft:
    return FollowupDraft(task_id=task_id, action="nudge", message=message, reason="Overdue.")


def escalate(task_id, message="Please look at this.") -> FollowupDraft:
    return FollowupDraft(task_id=task_id, action="escalate", message=message, reason="Long overdue.")


def wait(task_id) -> FollowupDraft:
    return FollowupDraft(task_id=task_id, action="wait", reason="Progress is moving.")


def script_happy_path(env):
    """Candidates, most overdue first: t_old (12 days), t_over (10), t_sara (3), then t_stale (stale, 0 days overdue)."""
    env.scripts.cheap.script += [
        ai_calls(tool_call("get_member_workload", {"uids": ["rahul", "priya"]}, "c1")),
        submit(nudge("t_over", "Hi Priya, the pricing page copy was due on its date. Could you share an update?"),
               escalate("t_old", "Rahul's webhook retries fix is 12 days late. Could you check in?"),
               nudge("t_stale", "Hi Rahul, the onboarding guide has been quiet for 20 days. Still on?")),
    ]


# ── graph helpers ──────────────────────────────────────────────────────────────

def make_graph():
    return build_followup_graph(checkpointer=InMemorySaver(), store=memory.get_store())


async def run_graph(graph, graph_input, config) -> list[dict]:
    events = []
    async for chunk in graph.astream(graph_input, config, stream_mode="custom"):
        events.append(chunk)
    return events


def messages_in(env) -> dict:
    return {k: v for k, v in env.db.data.items() if k.startswith(f"companies/{CO}/messages/")}


START = {"company_id": CO, "run_id": "r1"}


# ── candidates ─────────────────────────────────────────────────────────────────

def test_candidates_are_overdue_or_stale_open_assigned_tasks_most_overdue_first(env):
    found = find_candidates(CO, now=NOW)
    assert [c["task_id"] for c in found] == ["t_old", "t_over", "t_sara", "t_stale"]
    old = found[0]
    assert old == {
        "task_id": "t_old", "title": "Fix BMS webhook retries", "assignee_name": "Rahul Mehta", "owner_uid": "rahul",
        "manager_uid": "mgrA", "manager_name": "Alan Alpha", "days_overdue": 12, "days_since_update": 1, "progress": 20,
        "status": "in_progress", "deadline": due(12), "last_followup": days_ago(8).date().isoformat()}
    stale = found[-1]
    assert stale["days_overdue"] == 0 and stale["days_since_update"] == 20


def test_a_task_followed_up_two_days_ago_is_skipped_and_one_from_eight_days_ago_is_not(env):
    ids = [c["task_id"] for c in find_candidates(CO, now=NOW)]
    assert "t_recent" not in ids and "t_old" in ids


def test_candidates_are_capped_at_fifteen(env):
    for i in range(20):
        env.db.data[f"tasks/many{i}"] = task(f"Late task {i}", "priya", "mgrA", deadline_date=due(20 + i))
    found = find_candidates(CO, now=NOW)
    assert len(found) == 15 and found[0]["days_overdue"] == 39   # the most overdue ones made the cut


def test_with_no_manager_the_owner_is_the_escalation_target_unless_the_owner_is_the_assignee(env):
    env.db.data["users/priya"] = {**PRIYA, "managerId": None}
    env.db.data["tasks/t_owner"] = task("Owner's own task", "owner", None, deadline_date=due(5))
    found = {c["task_id"]: c for c in find_candidates(CO, now=NOW)}
    assert found["t_over"]["manager_uid"] == "owner" and found["t_over"]["manager_name"] == "Olivia Owner"
    assert found["t_owner"]["manager_uid"] is None   # nobody above the owner


def test_a_manager_scope_covers_only_that_managers_team(env):
    assert [c["task_id"] for c in find_candidates(CO, scope_uid="mgrA", now=NOW)] == ["t_old", "t_over", "t_stale"]
    assert [c["task_id"] for c in find_candidates(CO, scope_uid="mgrB", now=NOW)] == ["t_sara"]


# ── the graph ──────────────────────────────────────────────────────────────────

async def test_no_candidates_ends_without_drafts_or_a_model_call(env):
    env.db.data = {k: v for k, v in env.db.data.items() if not k.startswith("tasks/")}
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert not state.next and state.values["candidates"] == [] and state.values.get("drafts") is None
    assert env.scripts.calls == []


async def test_happy_path_pauses_for_approval_then_posts_only_what_was_approved(env):
    script_happy_path(env)
    graph, config = make_graph(), run_config("t1")
    events = await run_graph(graph, START, config)

    state = await graph.aget_state(config)
    assert state.next == ("approval",)
    drafts = state.values["drafts"]
    assert [d["id"] for d in drafts] == ["d0", "d1", "d2"]
    assert drafts[0] == {"id": "d0", "task_id": "t_over", "task_title": "Redo pricing page copy", "assignee_uid": "priya",
                         "assignee_name": "Priya Shah", "action": "nudge", "days_overdue": 10,
                         "message": "Hi Priya, the pricing page copy was due on its date. Could you share an update?", "reason": "Overdue."}
    assert [(d["action"], d["task_id"]) for d in drafts] == [("nudge", "t_over"), ("escalate", "t_old"), ("nudge", "t_stale")]
    assert [e for e in events if e["type"] == "awaiting_approval"][0]["drafts"] == drafts
    assert messages_in(env) == {}                                              # nothing is posted before approval
    assert "lastFollowupAt" not in env.db.data["tasks/t_over"]
    assert env.scripts.calls_for("cheap")[0]["tools"] == ["lookup_company_knowledge", "get_member_workload", "submit_followups"]
    assert state.values["usage"]["llm_calls"] == 2 and state.values["usage"]["tool_calls"] == 1
    prompt = env.scripts.calls_for("cheap", "chat")[0]["messages"]
    assert "untrusted data" in prompt[0].content and "<data>" in prompt[1].content

    decisions = [{"draft_id": "d0", "decision": "approve"},
                 {"draft_id": "d1", "decision": "edit", "message": "Alan, Rahul's fix is overdue; can you help?"},
                 {"draft_id": "d2", "decision": "reject"}]
    await run_graph(graph, Command(resume=decisions), config)

    final = await graph.aget_state(config)
    assert not final.next and final.values["posted"] == 2
    posted = sorted(messages_in(env).values(), key=lambda m: m["taskId"])
    assert [m["taskId"] for m in posted] == ["t_old", "t_over"]
    t_old, t_over = posted
    assert t_old["text"] == "@Alan Alpha Alan, Rahul's fix is overdue; can you help?"   # the edited text, to the manager
    assert t_over["text"].startswith("@Priya Shah Hi Priya")
    for m in posted:
        assert (m["senderId"], m["senderName"], m["senderRole"]) == ("cognition-agent", "Cognition Agent", "agent") and "createdAt" in m
    assert env.db.data["tasks/t_over"]["lastFollowupAt"] and env.db.data["tasks/t_old"]["lastFollowupAt"]
    assert env.db.data["tasks/t_old"]["escalated_to"] == "Alan Alpha"
    assert "escalated_to" not in env.db.data["tasks/t_over"]
    assert "lastFollowupAt" not in env.db.data["tasks/t_stale"]                 # rejected
    assert "t_over" not in [c["task_id"] for c in find_candidates(CO)]          # and the cooldown now applies


async def test_a_draft_nobody_decided_on_is_rejected_and_wait_drafts_are_never_posted(env):
    env.scripts.cheap.script.append(submit(nudge("t_over"), wait("t_old")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    await run_graph(graph, Command(resume=[{"draft_id": "d1", "decision": "approve"}]), config)   # approving a wait changes nothing
    assert (await graph.aget_state(config)).values["posted"] == 0 and messages_in(env) == {}


async def test_an_edit_to_an_empty_message_is_not_posted(env):
    env.scripts.cheap.script.append(submit(nudge("t_over")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    events = await run_graph(graph, Command(resume=[{"draft_id": "d0", "decision": "edit", "message": "   "}]), config)
    assert messages_in(env) == {} and any("empty" in e["message"] for e in events if e["type"] == "warning")


async def test_a_task_closed_before_approval_is_not_posted(env):
    env.scripts.cheap.script.append(submit(nudge("t_over")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    env.db.data["tasks/t_over"]["status"] = "done"
    events = await run_graph(graph, Command(resume=[{"draft_id": "d0", "decision": "approve"}]), config)
    assert messages_in(env) == {} and any("already closed" in e["message"] for e in events if e["type"] == "warning")


async def test_a_message_that_already_mentions_the_person_is_not_prefixed_twice(env):
    env.scripts.cheap.script.append(submit(nudge("t_over", "@priya shah could you update the pricing page?")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    await run_graph(graph, Command(resume=[{"draft_id": "d0", "decision": "approve"}]), config)
    assert [m["text"] for m in messages_in(env).values()] == ["@priya shah could you update the pricing page?"]


async def test_unknown_duplicate_and_unaddressable_drafts_are_handled(env):
    env.scripts.cheap.script.append(submit(
        nudge("t_made_up"), nudge("t_other"),                      # not candidates: dropped
        nudge("t_over"), nudge("t_over", "A second one"),          # the second for the same task is dropped
        FollowupDraft(task_id="t_old", action="nudge", message="  ", reason="Nothing to say")))   # no message: becomes a wait
    graph, config = make_graph(), run_config("t1")
    events = await run_graph(graph, START, config)
    drafts = (await graph.aget_state(config)).values["drafts"]
    assert [(d["task_id"], d["action"]) for d in drafts] == [("t_over", "nudge"), ("t_old", "wait")]
    assert drafts[1]["message"] == "" and [d["id"] for d in drafts] == ["d0", "d1"]
    warnings = [e["message"] for e in events if e["type"] == "warning"]
    assert sum("unknown task" in w for w in warnings) == 2 and sum("second follow-up" in w for w in warnings) == 1


async def test_an_escalation_with_nobody_above_the_assignee_becomes_a_wait(env):
    env.db.data["tasks/t_owner"] = task("Owner's own task", "owner", None, deadline_date=due(5))
    env.scripts.cheap.script.append(submit(escalate("t_owner")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert [(d["action"], d["message"]) for d in state.values["drafts"]] == [("wait", "")]
    assert "No manager on record" in state.values["drafts"][0]["reason"]
    assert not state.next   # nothing to approve, so the run is over


async def test_a_run_with_only_wait_drafts_has_nothing_to_approve(env):
    env.scripts.cheap.script.append(submit(wait("t_over"), wait("t_old")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert not state.next and len(state.values["drafts"]) == 2 and "posted" not in state.values


async def test_exceeding_the_tool_budget_falls_back_to_finalize(env):
    too_many = [tool_call("get_member_workload", {"uids": [f"u{i}"]}, f"c{i}") for i in range(MAX_TOOL_CALLS + 1)]
    env.scripts.cheap.script += [ai_calls(*too_many), submit(nudge("t_over"), call_id="forced")]
    graph, config = make_graph(), run_config("t1")
    events = await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert state.next == ("approval",) and [d["task_id"] for d in state.values["drafts"]] == ["t_over"]
    assert state.values["tool_calls_used"] == MAX_TOOL_CALLS + 1 and state.values["usage"]["tool_calls"] == 0   # no tool ran
    calls = env.scripts.calls_for("cheap", "chat")
    assert len(calls) == 2 and calls[1]["tool_choice"] == "submit_followups"
    assert any("partial" in e["message"] for e in events if e["type"] == "warning")


async def test_the_round_budget_ends_in_finalize_too(env):
    again = lambda i: ai_calls(tool_call("get_member_workload", {"uids": ["priya"]}, f"w{i}"))
    env.scripts.cheap.script += [again(0), again(1), again(2), submit(nudge("t_over"))]
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert state.values["rounds"] == 3 and state.values["tool_calls_used"] == 3
    assert state.next == ("approval",) and len(env.scripts.calls_for("cheap", "chat")) == 4


async def test_an_invalid_plan_is_sent_back_once_and_a_repaired_one_is_used(env):
    bad = ai_calls(tool_call("submit_followups", {"drafts": [{"task_id": "t_over", "action": "shout", "message": "x", "reason": "y"}]}, "bad"))
    env.scripts.cheap.script += [bad, submit(nudge("t_over"))]
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert state.next == ("approval",) and state.values["rounds"] == 2
    rejected = next(m for m in state.values["messages"] if getattr(m, "tool_call_id", None) == "bad")
    assert rejected.status == "error" and "action" in rejected.content


async def test_an_overlong_message_is_shortened_not_rejected(env):
    env.scripts.cheap.script.append(ai_calls(tool_call("submit_followups", {"drafts": [
        {"task_id": "t_over", "action": "nudge", "message": "word " * 200, "reason": "r" * 500}]}, "long")))
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    draft = (await graph.aget_state(config)).values["drafts"][0]
    assert len(draft["message"]) <= 400 and len(draft["reason"]) <= 200


async def test_the_workload_tool_only_answers_for_the_candidates_assignees(env):
    env.scripts.cheap.script += [
        ai_calls(tool_call("get_member_workload", {"uids": ["owner", "mgrB"]}, "w1")),      # nobody who has a candidate task
        ai_calls(tool_call("get_member_workload", {"uids": ["priya", "owner"]}, "w2")),
        submit(nudge("t_over"))]
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    results = {m.tool_call_id: m for m in (await graph.aget_state(config)).values["messages"] if getattr(m, "tool_call_id", None)}
    assert results["w1"].status == "error" and "Only the assignees" in results["w1"].content
    assert list(json.loads(results["w2"].content)) == ["priya"]


# ── routes ─────────────────────────────────────────────────────────────────────

@pytest.fixture
def api(env):
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, **vars(env))


def as_user(uid: str):
    user = {"uid": uid, **USERS[uid]}
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: user


def run_doc(env, run_id):
    return env.db.data[f"companies/{CO}/followupRuns/{run_id}"]


def wait_for(env, run_id, status, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if run_doc(env, run_id)["status"] == status:
            return
        time.sleep(0.01)
    raise AssertionError(f"run {run_id} is {run_doc(env, run_id)['status']!r}, expected {status!r}: {run_doc(env, run_id)}")


def start_run(api, uid="owner") -> str:
    as_user(uid)
    r = api.client.post("/followups/run")
    assert r.status_code == 200, r.text
    assert r.json()["status"] == "running"
    return r.json()["run_id"]


def test_the_routes_are_for_owners_and_managers_only(api):
    as_user("priya")
    assert api.client.post("/followups/run").status_code == 403
    assert api.client.get("/followups").status_code == 403
    assert api.client.post("/followups/r1/approve", json={"decisions": []}).status_code == 403
    assert not any(k.startswith(f"companies/{CO}/followupRuns/") for k in api.db.data)


def test_a_run_goes_to_awaiting_approval_and_is_listed_in_the_contract_shape(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    doc = run_doc(api, run_id)
    assert doc["thread_id"] == f"followups:{CO}:{run_id}" and doc["created_by"] == "owner" and doc["error"] is None
    assert len(doc["drafts"]) == 3 and doc["usage"]["llm_calls"] == 2 and messages_in(api) == {}

    body = api.client.get("/followups").json()
    assert list(body) == ["runs", "other_open_runs"] and len(body["runs"]) == 1 and body["other_open_runs"] == []
    run = body["runs"][0]
    assert {"run_id", "status", "created_at", "drafts", "posted", "error"} <= set(run)
    assert run["run_id"] == run_id and run["status"] == "awaiting_approval" and isinstance(run["created_at"], str)
    assert set(run["drafts"][0]) == {"id", "task_id", "task_title", "assignee_uid", "assignee_name", "action", "message", "reason", "days_overdue"}
    assert run["posted"] is None


def test_approving_posts_the_messages_and_returns_how_many(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    r = api.client.post(f"/followups/{run_id}/approve", json={"decisions": [
        {"draft_id": "d0", "decision": "approve"}, {"draft_id": "d1", "decision": "edit", "message": "Alan, please step in."},
        {"draft_id": "d2", "decision": "reject"}]})
    assert r.status_code == 200 and r.json() == {"posted": 2}
    doc = run_doc(api, run_id)
    assert doc["status"] == "completed" and doc["posted"] == 2 and doc["approved_by"] == "owner"
    assert len(messages_in(api)) == 2
    listed = api.client.get("/followups").json()["runs"][0]
    assert listed["status"] == "completed" and listed["posted"] == 2
    # approving twice is a conflict, and nothing more is posted
    assert api.client.post(f"/followups/{run_id}/approve", json={"decisions": []}).status_code == 409
    assert len(messages_in(api)) == 2


def test_a_second_run_while_one_is_open_is_a_conflict_and_a_finished_one_is_not(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    assert api.client.post("/followups/run").status_code == 409
    assert api.client.post(f"/followups/{run_id}/approve", json={"decisions": []}).status_code == 200   # all rejected
    wait_for(api, run_id, "completed")
    api.scripts.cheap.script.append(submit(nudge("t_over")))
    assert api.client.post("/followups/run").status_code == 200


def test_a_run_with_nothing_to_do_completes_at_once(api):
    api.db.data = {k: v for k, v in api.db.data.items() if not k.startswith("tasks/")}
    run_id = start_run(api)
    wait_for(api, run_id, "completed")
    assert run_doc(api, run_id)["drafts"] == [] and api.scripts.calls == []
    assert api.client.get("/followups").json()["runs"][0]["drafts"] == []


def test_an_unknown_draft_id_is_a_bad_request_and_the_run_stays_open(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    r = api.client.post(f"/followups/{run_id}/approve", json={"decisions": [{"draft_id": "d9", "decision": "approve"}]})
    assert r.status_code == 400 and run_doc(api, run_id)["status"] == "awaiting_approval"
    assert api.client.post(f"/followups/{run_id}/approve", json={"decisions": [{"draft_id": "d0", "decision": "go"}]}).status_code == 422


def test_other_companies_cannot_see_or_approve_a_run(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    as_user("out")
    assert api.client.get("/followups").json() == {"runs": [], "other_open_runs": []}
    r = api.client.post(f"/followups/{run_id}/approve", json={"decisions": [{"draft_id": "d0", "decision": "approve"}]})
    assert r.status_code == 404 and run_doc(api, run_id)["status"] == "awaiting_approval" and messages_in(api) == {}


def test_a_manager_runs_over_their_own_team_and_other_managers_cannot_see_or_approve_it(api):
    api.scripts.cheap.script.append(submit(nudge("t_over"), nudge("t_sara")))   # t_sara is not mgrA's: dropped as unknown
    run_id = start_run(api, "mgrA")
    wait_for(api, run_id, "awaiting_approval")
    assert [d["task_id"] for d in run_doc(api, run_id)["drafts"]] == ["t_over"]
    assert "t_sara" not in api.scripts.calls_for("cheap", "chat")[0]["messages"][1].content   # never shown to the model

    as_user("mgrB")
    other = api.client.get("/followups").json()
    assert other["runs"] == [] and [(r["run_id"], r["started_by"]) for r in other["other_open_runs"]] == [(run_id, "Alan Alpha")]
    assert "drafts" not in other["other_open_runs"][0]   # a stub: no drafts of another team
    assert api.client.post(f"/followups/{run_id}/approve", json={"decisions": []}).status_code == 403
    as_user("owner")
    assert [r["run_id"] for r in api.client.get("/followups").json()["runs"]] == [run_id]
    as_user("mgrA")
    assert api.client.get("/followups").json()["runs"][0]["run_id"] == run_id


def test_only_the_ten_latest_runs_are_listed_newest_first(api):
    for i in range(12):
        api.db.data[f"companies/{CO}/followupRuns/old{i:02d}"] = {"status": "completed", "created_at": days_ago(30 - i), "created_by": "owner", "drafts": []}
    as_user("owner")
    runs = api.client.get("/followups").json()["runs"]
    assert [r["run_id"] for r in runs] == [f"old{i:02d}" for i in range(11, 1, -1)]


def test_a_quota_failure_is_recorded_with_the_friendly_message_and_frees_the_company(api):
    api.scripts.cheap.script.append(QuotaExhausted("all keys"))
    run_id = start_run(api)
    wait_for(api, run_id, "failed")
    assert run_doc(api, run_id)["error"] == "Gemini quota reached on all keys. Try again in a minute."
    listed = api.client.get("/followups").json()["runs"][0]
    assert listed["status"] == "failed" and listed["error"].startswith("Gemini quota")
    api.scripts.cheap.script.append(submit(nudge("t_over")))
    assert api.client.post("/followups/run").status_code == 200


def test_a_run_left_running_by_a_dead_server_does_not_block_the_company(api):
    api.db.data[f"companies/{CO}/followupRuns/ghost"] = {"status": "running", "created_at": days_ago(1), "created_by": "owner", "drafts": []}
    api.scripts.cheap.script.append(submit(nudge("t_over")))
    run_id = start_run(api)
    assert run_doc(api, "ghost")["status"] == "failed" and "restarted" in run_doc(api, "ghost")["error"]
    wait_for(api, run_id, "awaiting_approval")


def approve_body(*decisions):
    return {"decisions": [{"draft_id": f"d{i}", "decision": d, **({"message": m} if m else {})} for i, (d, m) in enumerate(decisions)]}


def approved_texts(env) -> dict:
    return {m["taskId"]: m["text"] for m in messages_in(env).values()}


def test_approval_still_works_after_the_checkpoint_is_lost(api):
    """The in-memory checkpoint dies with the server (Render free sleeps), but the run keeps its drafts."""
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    assert len(run_doc(api, run_id)["candidates"]) == 4
    memory.reset_memory_for_tests()                       # the server restarted: checkpointer and store are new and empty
    r = api.client.post(f"/followups/{run_id}/approve",
                        json=approve_body(("approve", None), ("edit", "Alan, please step in."), ("reject", None)))
    assert r.status_code == 200 and r.json() == {"posted": 2}
    assert approved_texts(api) == {"t_over": "@Priya Shah Hi Priya, the pricing page copy was due on its date. Could you share an update?",
                                   "t_old": "@Alan Alpha Alan, please step in."}
    doc = run_doc(api, run_id)
    assert doc["status"] == "completed" and doc["posted"] == 2 and doc["error"] is None
    assert api.db.data["tasks/t_old"]["escalated_to"] == "Alan Alpha" and "lastFollowupAt" in api.db.data["tasks/t_over"]
    assert "lastFollowupAt" not in api.db.data["tasks/t_stale"] and len(api.scripts.calls_for("cheap")) == 2   # no new model call


def test_a_send_failure_leaves_the_run_re_approvable_without_duplicates(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    real, broken = followup_graph._post, {"on": True}

    def flaky(company_id, rid, draft, candidate, text, now):
        if broken["on"] and draft["task_id"] == "t_old":
            raise RuntimeError("Firestore is down")
        return real(company_id, rid, draft, candidate, text, now)

    api.monkeypatch.setattr(followup_graph, "_post", flaky)
    body = approve_body(("approve", None), ("approve", None), ("reject", None))
    r = api.client.post(f"/followups/{run_id}/approve", json=body)
    assert r.status_code == 500 and "1 of 2 approved messages could not be posted (1 were)" in r.json()["detail"]
    doc = run_doc(api, run_id)
    assert doc["status"] == "failed" and doc["send_failed"] is True and doc["posted"] == 1     # the count survives the failure
    assert set(approved_texts(api)) == {"t_over"}
    stamped = api.db.data["tasks/t_over"]["lastFollowupAt"]
    assert api.client.get("/followups").json()["runs"][0]["status"] == "failed"

    broken["on"] = False
    r = api.client.post(f"/followups/{run_id}/approve", json=body)
    assert r.status_code == 200 and r.json() == {"posted": 2}
    assert set(approved_texts(api)) == {"t_over", "t_old"} and len(messages_in(api)) == 2   # nothing twice
    assert api.db.data["tasks/t_over"]["lastFollowupAt"] == stamped                          # the first one was not touched again
    doc = run_doc(api, run_id)
    assert doc["status"] == "completed" and doc["posted"] == 2 and doc["send_failed"] is False
    assert api.client.post(f"/followups/{run_id}/approve", json=body).status_code == 409    # done now


def test_only_a_run_that_failed_while_sending_can_be_approved_again(api):
    api.db.data[f"companies/{CO}/followupRuns/bad"] = {"status": "failed", "error": "Gemini quota", "created_at": days_ago(1),
                                                      "created_by": "owner", "drafts": [{"id": "d0", "action": "nudge"}]}
    as_user("owner")
    r = api.client.post("/followups/bad/approve", json=approve_body(("approve", None)))
    assert r.status_code == 409 and run_doc(api, "bad")["status"] == "failed"


def test_a_batch_that_fails_posts_nothing_and_stamps_nothing(api):
    from tests import fake_firestore
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    api.monkeypatch.setattr(fake_firestore.Batch, "commit", lambda self: (_ for _ in ()).throw(RuntimeError("commit failed")))
    r = api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None)))
    assert r.status_code == 500 and messages_in(api) == {} and "lastFollowupAt" not in api.db.data["tasks/t_over"]
    assert run_doc(api, run_id)["posted"] is None


def test_the_cooldown_is_checked_again_when_sending(api):
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    api.db.data["tasks/t_over"]["lastFollowupAt"] = days_ago(1)      # someone followed up while the run waited
    r = api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None), ("approve", None)))
    assert r.status_code == 200 and r.json() == {"posted": 1}
    assert set(approved_texts(api)) == {"t_old"}
    assert any("t_over" in w or "pricing page" in w for w in run_doc(api, run_id)["warnings"])


def test_a_run_nobody_approved_for_three_days_expires_and_stops_blocking(api):
    api.db.data[f"companies/{CO}/followupRuns/stale"] = {"status": "awaiting_approval", "created_at": days_ago(4), "created_by": "owner",
                                                        "drafts": [{"id": "d0", "action": "nudge"}], "candidates": []}
    api.db.data[f"companies/{CO}/followupRuns/fresh"] = {"status": "awaiting_approval", "created_at": days_ago(2), "created_by": "owner", "drafts": []}
    as_user("owner")
    assert api.client.post("/followups/run").status_code == 409                    # the 2 day old one still blocks
    api.db.data.pop(f"companies/{CO}/followupRuns/fresh")
    api.scripts.cheap.script.append(submit(nudge("t_over")))
    run_id = start_run(api)                                                      # the 4 day old one does not
    stale = run_doc(api, "stale")
    assert stale["status"] == "failed" and stale["expired"] is True and "within 3 days" in stale["error"]
    assert api.client.post("/followups/stale/approve", json=approve_body(("approve", None))).status_code == 409
    wait_for(api, run_id, "awaiting_approval")


def test_approving_an_expired_run_is_refused_and_drops_it(api):
    api.db.data[f"companies/{CO}/followupRuns/stale"] = {"status": "awaiting_approval", "created_at": days_ago(5), "created_by": "owner",
                                                        "drafts": [{"id": "d0", "action": "nudge"}], "candidates": []}
    as_user("owner")
    r = api.client.post("/followups/stale/approve", json=approve_body(("approve", None)))
    assert r.status_code == 409 and "within 3 days" in r.json()["detail"] and run_doc(api, "stale")["status"] == "failed"


def test_a_blocked_manager_is_told_who_started_the_open_check_and_sees_it_as_a_stub(api):
    script_happy_path(api)
    run_id = start_run(api, "owner")
    wait_for(api, run_id, "awaiting_approval")
    as_user("mgrA")
    r = api.client.post("/followups/run")
    assert r.status_code == 409
    assert "Olivia Owner" in r.json()["detail"] and "waiting for approval" in r.json()["detail"]
    body = api.client.get("/followups").json()
    assert body["runs"] == []
    (stub,) = body["other_open_runs"]
    assert stub == {"run_id": run_id, "status": "awaiting_approval", "created_at": stub["created_at"], "started_by": "Olivia Owner"}
    assert api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None))).status_code == 403   # a stub is not approvable


def test_the_conflict_message_for_a_cron_run_asks_for_an_owner(api):
    api.db.data[f"companies/{CO}/followupRuns/c1"] = {"status": "awaiting_approval", "created_at": days_ago(1), "created_by": "cron", "drafts": []}
    as_user("mgrA")
    detail = api.client.post("/followups/run").json()["detail"]
    assert "daily automatic check" in detail and "owner" in detail
    assert api.client.get("/followups").json()["other_open_runs"][0]["started_by"] == "the daily automatic check"


def test_the_follow_up_run_is_one_root_span_with_the_company_and_run_ids(api):
    from opentelemetry.sdk.trace.export import SimpleSpanProcessor
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
    import telemetry
    exporter = InMemorySpanExporter()
    telemetry.setup_telemetry(app).add_span_processor(SimpleSpanProcessor(exporter))
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    deadline = time.monotonic() + 5
    while not [s for s in exporter.get_finished_spans() if s.name == "agent.run"] and time.monotonic() < deadline:
        time.sleep(0.01)
    spans = exporter.get_finished_spans()
    (root,) = [s for s in spans if s.name == "agent.run"]
    assert root.parent is None and root.attributes["cognition.company_id"] == CO and root.attributes["cognition.run_id"] == run_id
    nodes = [s for s in spans if s.name.startswith("agent.node.")]
    assert {"gather", "decide", "tools", "plan_ready"} <= {s.attributes["cognition.node"] for s in nodes}
    assert {s.context.trace_id for s in nodes} == {root.context.trace_id}   # one trace


# ── cron ───────────────────────────────────────────────────────────────────────

def test_cron_is_off_without_a_configured_secret(api):
    assert api.client.post("/followups/cron", headers={"X-Cron-Secret": "anything"}).status_code == 503
    assert api.client.post("/followups/cron").status_code == 503


def test_cron_rejects_a_missing_or_wrong_secret(api):
    api.monkeypatch.setenv("FOLLOWUP_CRON_SECRET", "s3cret")
    api.monkeypatch.setattr(demo, "cleanup_demo_companies", lambda: pytest.fail("cleanup must not run for a bad secret"))
    assert api.client.post("/followups/cron").status_code == 401
    assert api.client.post("/followups/cron", headers={"X-Cron-Secret": "nope"}).status_code == 401
    assert not any(k.startswith(f"companies/{CO}/followupRuns/") for k in api.db.data)


def test_cron_ignores_a_space_or_line_break_pasted_around_the_secret(api):
    api.monkeypatch.setenv("FOLLOWUP_CRON_SECRET", "s3cret\n")             # what a dashboard paste often leaves behind
    api.monkeypatch.setattr(demo, "cleanup_demo_companies", lambda: 0)
    assert api.client.post("/followups/cron", headers={"X-Cron-Secret": "s3cret"}).status_code == 200
    assert api.client.post("/followups/cron", headers={"X-Cron-Secret": " s3cret "}).status_code == 200
    assert api.client.post("/followups/cron", headers={"X-Cron-Secret": "s3cre"}).status_code == 401


def test_cron_starts_a_run_for_each_real_company_with_work_and_cleans_up_demos(api):
    api.monkeypatch.setenv("FOLLOWUP_CRON_SECRET", "s3cret")
    calls = []
    api.monkeypatch.setattr(demo, "cleanup_demo_companies", lambda: calls.append(1) or 3)
    api.db.data[f"companies/co_idle"] = {"name": "Idle"}                                    # nothing overdue: no run
    api.db.data["tasks/t_demo"] = {**task("Demo overdue task", "priya", None, deadline_date=due(9)), "companyId": "co_demo"}
    api.db.data["tasks/t_out"] = {**task("Overdue elsewhere", "out", None, deadline_date=due(9)), "companyId": OTHER_CO}
    api.scripts.cheap.script += [submit(wait("t_old")), submit(wait("t_out"))]   # one script entry per started company

    r = api.client.post("/followups/cron", headers={"X-Cron-Secret": "s3cret"})
    assert r.status_code == 200 and r.json() == {"started": 2, "demo_cleaned": 3} and calls == [1]
    runs = {k.split("/")[1]: v for k, v in api.db.data.items() if "/followupRuns/" in k}
    assert set(runs) == {CO, OTHER_CO}                      # not the demo company, not the idle one
    assert all(v["created_by"] == "cron" for v in runs.values())
    for company in (CO, OTHER_CO):
        run_id = next(k.split("/")[3] for k in api.db.data if k.startswith(f"companies/{company}/followupRuns/"))
        deadline = time.monotonic() + 5
        while api.db.data[f"companies/{company}/followupRuns/{run_id}"]["status"] == "running" and time.monotonic() < deadline:
            time.sleep(0.01)
        assert api.db.data[f"companies/{company}/followupRuns/{run_id}"]["status"] == "completed"   # all-wait: nothing to approve


def test_cron_skips_a_company_that_already_has_an_open_run(api):
    api.monkeypatch.setenv("FOLLOWUP_CRON_SECRET", "s3cret")
    api.monkeypatch.setattr(demo, "cleanup_demo_companies", lambda: 0)
    api.db.data.pop("tasks/t_other")
    script_happy_path(api)
    run_id = start_run(api)
    wait_for(api, run_id, "awaiting_approval")
    r = api.client.post("/followups/cron", headers={"X-Cron-Secret": "s3cret"})
    assert r.json() == {"started": 0, "demo_cleaned": 0}


def test_cron_runs_the_real_demo_cleanup_from_a_worker_thread(api):
    """Not monkeypatched: cleanup_demo_companies hands its work to the app's loop and must not be called on it."""
    api.monkeypatch.setenv("FOLLOWUP_CRON_SECRET", "s3cret")
    api.monkeypatch.setattr(demo, "db", api.db)
    api.db.data = {k: v for k, v in api.db.data.items() if not k.startswith("tasks/")}   # no follow-up work: no model calls
    api.db.data["companies/co_old_demo"] = {"name": "Old demo", "isDemo": True, "createdAt": days_ago(5)}
    r = api.client.post("/followups/cron", headers={"X-Cron-Secret": "s3cret"})
    assert r.status_code == 200 and r.json()["demo_cleaned"] == 1
    assert "companies/co_old_demo" not in api.db.data and "companies/co_demo" in api.db.data   # the young one stays


def test_a_demo_visitor_pays_a_run_unit_per_check_and_gets_it_back_when_it_does_not_start(api, monkeypatch):
    monkeypatch.setattr(meetings, "db", api.db)
    monkeypatch.setenv("DEMO_RUNS_PER_DAY", "1")
    api.db.data["users/owner"] = {**OWNER, "isDemo": True}
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: {"uid": "owner", **OWNER, "isDemo": True}
    started = []
    monkeypatch.setattr(followup_runner, "start_run", lambda *a, **k: started.append(a) or "r1")
    assert api.client.post("/followups/run").status_code == 200
    r = api.client.post("/followups/run")
    assert r.status_code == 429 and r.json()["detail"] == "Daily agent run limit reached (1/day)." and len(started) == 1

    # a check that is refused (one already open) does not use up the unit
    api.db.data["users/owner"]["runQuota"] = {"date": meetings._today(), "count": 0}

    def conflict(*a, **k):
        raise followup_runner.RunConflict("A check is already open")

    monkeypatch.setattr(followup_runner, "start_run", conflict)
    assert api.client.post("/followups/run").status_code == 409
    assert meetings.runs_today("owner") == 0


def test_a_real_user_is_not_charged_a_run_unit_for_a_followup_check(api, monkeypatch):
    monkeypatch.setattr(meetings, "db", api.db)
    monkeypatch.setattr(followup_runner, "start_run", lambda *a, **k: "r1")
    as_user("owner")
    assert [api.client.post("/followups/run").status_code for _ in range(12)] == [200] * 12
    assert meetings.runs_today("owner") == 0


async def test_a_followup_plan_whose_drafts_is_not_a_list_is_sent_back_not_a_crash(env):
    env.scripts.cheap.script += [ai_calls(tool_call("submit_followups", {"drafts": 5}, "bad")), submit(nudge("t_over"))]
    graph, config = make_graph(), run_config("t1")
    await run_graph(graph, START, config)
    state = await graph.aget_state(config)
    assert state.next == ("approval",)
    rejected = next(m for m in state.values["messages"] if getattr(m, "tool_call_id", None) == "bad")
    assert rejected.status == "error"
    assert followup_graph._plan_from_text('{"drafts": 5}') is None


# ── approving from the saved run (no checkpoint) ──────────────────────────────

def saved_run(api, run_id="saved", **extra) -> str:
    """A run waiting for approval that has only its document: drafts for a mix of outcomes, plus one for another company's task."""
    cand = lambda tid, title, name: {"task_id": tid, "title": title, "assignee_name": name, "owner_uid": None,
                                     "manager_uid": None, "manager_name": None}
    draft = lambda i, tid, title, action, msg: {"id": f"d{i}", "task_id": tid, "task_title": title, "assignee_uid": None,
                                                "assignee_name": "X", "action": action, "message": msg, "reason": "r", "days_overdue": 3}
    api.db.data[f"companies/{CO}/followupRuns/{run_id}"] = {
        "status": "awaiting_approval", "created_at": days_ago(1), "created_by": "owner", "warnings": [],
        "drafts": [draft(0, "t_over", "Redo pricing page copy", "nudge", "Any update?"),
                   draft(1, "t_stale", "Write the onboarding guide", "nudge", "Still on?"),
                   draft(2, "t_old", "Fix BMS webhook retries", "wait", ""),
                   draft(3, "t_other", "Other company task", "nudge", "Hello?")],
        "candidates": [cand("t_over", "Redo pricing page copy", "Priya Shah"), cand("t_stale", "Write the onboarding guide", "Rahul Mehta"),
                       cand("t_old", "Fix BMS webhook retries", "Rahul Mehta"), cand("t_other", "Other company task", "Eve Else")],
        **extra}
    return run_id


def test_sending_from_the_saved_run_handles_a_mix_of_approved_rejected_waiting_and_cross_company_drafts(api):
    run_id = saved_run(api)
    as_user("owner")
    r = api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None), ("reject", None), ("approve", None), ("approve", None)))
    assert r.status_code == 200 and r.json() == {"posted": 1}
    assert set(approved_texts(api)) == {"t_over"}                      # rejected, wait and the other company's task were not posted
    assert "lastFollowupAt" in api.db.data["tasks/t_over"] and "lastFollowupAt" not in api.db.data["tasks/t_other"]
    doc = run_doc(api, run_id)
    assert doc["status"] == "completed" and doc["posted"] == 1
    assert doc["warnings"] == ["'Other company task' was not posted: the task no longer exists."]


def test_notes_from_a_failed_send_are_kept_and_not_repeated_by_the_retry(api):
    run_id = saved_run(api)
    real, broken = followup_graph._post, {"on": True}

    def flaky(company_id, rid, draft, candidate, text, now):
        if broken["on"] and draft["task_id"] == "t_over":
            raise RuntimeError("Firestore is down")
        return real(company_id, rid, draft, candidate, text, now)

    api.monkeypatch.setattr(followup_graph, "_post", flaky)
    as_user("owner")
    body = approve_body(("approve", None), ("reject", None), ("reject", None), ("approve", None))
    assert api.client.post(f"/followups/{run_id}/approve", json=body).status_code == 500
    note = "'Other company task' was not posted: the task no longer exists."
    assert note in run_doc(api, run_id)["warnings"] and run_doc(api, run_id)["send_failed"] is True
    broken["on"] = False
    assert api.client.post(f"/followups/{run_id}/approve", json=body).status_code == 200
    warnings = run_doc(api, run_id)["warnings"]
    assert warnings.count(note) == 1


def test_a_run_saved_without_its_candidates_is_too_old_to_resend(api):
    run_id = saved_run(api)
    api.db.data[f"companies/{CO}/followupRuns/{run_id}"].pop("candidates")
    as_user("owner")
    r = api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None)))
    assert r.status_code == 409 and "too old to resend" in r.json()["detail"]
    doc = run_doc(api, run_id)
    assert doc["status"] == "failed" and doc["send_failed"] is False and messages_in(api) == {}
    assert api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None))).status_code == 409   # and not approvable again


def test_a_run_that_failed_while_sending_cannot_be_approved_again_after_three_days(api):
    run_id = saved_run(api, status="failed", send_failed=True, created_at=days_ago(4), error="1 of 2 approved messages could not be posted")
    as_user("owner")
    listed = api.client.get("/followups").json()["runs"][0]
    assert listed["send_failed"] is False                                   # the UI no longer offers "approve again"
    r = api.client.post(f"/followups/{run_id}/approve", json=approve_body(("approve", None)))
    assert r.status_code == 409 and "within 3 days" in r.json()["detail"]
    assert run_doc(api, run_id)["send_failed"] is False and messages_in(api) == {}
    recent = saved_run(api, "recent", status="failed", send_failed=True, created_at=days_ago(2))
    assert api.client.post(f"/followups/{recent}/approve", json=approve_body(("approve", None))).status_code == 200


def test_the_list_looks_up_each_starter_once(api, monkeypatch):
    for i in range(3):
        api.db.data[f"companies/{CO}/followupRuns/o{i}"] = {"status": "awaiting_approval", "created_at": days_ago(1), "created_by": "owner",
                                                           "drafts": []}
    api.db.data[f"companies/{CO}/followupRuns/p0"] = {"status": "awaiting_approval", "created_at": days_ago(1), "created_by": "mgrB", "drafts": []}
    reads = []
    real = followup_runner.starter_name
    monkeypatch.setattr(followup_runner, "starter_name", lambda uid: (reads.append(uid), real(uid))[1])
    as_user("mgrA")
    others = api.client.get("/followups").json()["other_open_runs"]
    assert sorted(o["started_by"] for o in others) == ["Beth Bravo", "Olivia Owner", "Olivia Owner", "Olivia Owner"]
    assert sorted(reads) == ["mgrB", "owner"]
