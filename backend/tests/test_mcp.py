"""The MCP server: auth, tool list, company scoping, roles, and the propose-only write.

Driven by the real `mcp` streamable-HTTP client over httpx2's ASGI transport (no sockets), against a small FastAPI
app that mounts the gateway exactly as main.py does, with an in-memory LangGraph store and a fake Firestore."""
import contextlib
import json
from datetime import datetime, timedelta, timezone

import httpx2
import pytest
from fastapi import FastAPI
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

import access
import auth_middleware
import mcp_server
from agent import actions, memory, tools
from agent.schemas import KnowledgeEntryIn
from routes import extension, meetings
from tests.fake_firestore import FakeDb

CO, OTHER_CO = "co_1", "co_2"
TODAY = datetime.now(timezone.utc).date()
PAST, FUTURE = (TODAY - timedelta(days=5)).isoformat(), (TODAY + timedelta(days=5)).isoformat()

USERS = {
    "owner": {"name": "Olivia Owner", "role": "pm", "companyId": CO},
    "mgr": {"name": "Alan Alpha", "role": "manager", "companyId": CO},
    "emp": {"name": "Anika Rao", "role": "employee", "companyId": CO, "managerId": "mgr"},
    "emp2": {"name": "Ben Other", "role": "employee", "companyId": CO, "managerId": "mgr2"},
    "mgr2": {"name": "Mia Second", "role": "manager", "companyId": CO},
    "eve": {"name": "Eve Else", "role": "pm", "companyId": OTHER_CO},
}


def task(title, owner_uid, owner_name, company=CO, deadline=PAST, status="pending", **extra):
    return {"title": title, "owner_uid": owner_uid, "assigned_to": owner_name.lower(), "companyId": company,
            "deadline_date": deadline, "deadline": deadline, "status": status, "validated": "approved",
            "teamManagerId": extra.pop("teamManagerId", "mgr"), **extra}


TASKS = {
    "t1": task("Ship onboarding page", "emp", "Anika Rao"),
    "t2": task("Fix billing export", "emp2", "Ben Other", teamManagerId="mgr2"),
    "t3": task("Write release notes", "emp", "Anika Rao", deadline=FUTURE),
    "t4": task("Old finished work", "emp", "Anika Rao", status="done"),
    "t5": task("Eve secret roadmap", "eve", "Eve Else", company=OTHER_CO),
}


@pytest.fixture
def env(monkeypatch):
    for var in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    memory.reset_memory_for_tests()
    data = {f"users/{uid}": u for uid, u in USERS.items()}
    data |= {f"tasks/{tid}": t for tid, t in TASKS.items()}
    data |= {"meetings/m1": {"companyId": CO, "title": "Planning", "teamManagerId": "mgr", "memberUids": ["emp"]},
             "meetings/m2": {"companyId": CO, "title": "Billing sync", "teamManagerId": "mgr2", "memberUids": ["emp2"]}}
    fake = FakeDb(data)
    for module in (extension, meetings, access, auth_middleware, tools, mcp_server):
        monkeypatch.setattr(module, "db", fake)
    yield fake
    memory.reset_memory_for_tests()


def issue_token(fake, uid, token=None):
    token = token or f"mos_ext_{uid}"
    fake.data[f"extensionTokens/{extension._hash(token)}"] = {
        "uid": uid, "companyId": USERS[uid]["companyId"], "createdAt": datetime.now(timezone.utc), "lastUsedAt": None}
    return token


@contextlib.asynccontextmanager
async def running_app():
    @contextlib.asynccontextmanager
    async def lifespan(_app):
        async with mcp_server.gateway.run():   # what main.py's lifespan does
            yield

    app = FastAPI(lifespan=lifespan)
    mcp_server.mount(app)
    async with app.router.lifespan_context(app):
        yield app


def http(app, token=None):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test", headers=headers)


@contextlib.asynccontextmanager
async def connect(app, token):
    async with Client(streamable_http_client("http://test/mcp", http_client=http(app, token))) as client:
        yield client


async def call(client, name, **args):
    result = await client.call_tool(name, args)
    text = result.content[0].text
    return result.is_error, (text if result.is_error else json.loads(text))


async def seed_knowledge():
    store = memory.get_store()
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(term="BMS", kind="acronym", aliases=[], meaning="Billing Management System"))
    await actions.save_knowledge(store, OTHER_CO, KnowledgeEntryIn(term="BMS", kind="acronym", aliases=[], meaning="Bacon Markets Syndicate"))


async def test_exactly_the_six_tools_and_no_company_argument(env):
    token = issue_token(env, "mgr")
    async with running_app() as app, connect(app, token) as client:
        listed = (await client.list_tools()).tools
    assert sorted(t.name for t in listed) == sorted([
        "lookup_company_knowledge", "search_past_decisions", "search_open_tasks",
        "get_member_workload", "list_overdue_tasks", "propose_task"])
    for t in listed:
        assert t.description
        assert not {p for p in t.input_schema.get("properties", {}) if "company" in p.lower() or "tenant" in p.lower()}, t.name


async def test_knowledge_is_scoped_to_the_tokens_company(env):
    await seed_knowledge()
    mine, theirs = issue_token(env, "mgr"), issue_token(env, "eve")
    async with running_app() as app:
        async with connect(app, mine) as client:
            err, out = await call(client, "lookup_company_knowledge", terms=["BMS"])
        assert not err and out["BMS"]["entries"][0]["meaning"] == "Billing Management System"
        async with connect(app, theirs) as client:
            err, out = await call(client, "lookup_company_knowledge", terms=["bms"])
        assert not err and out["bms"]["entries"][0]["meaning"] == "Bacon Markets Syndicate"


async def test_search_open_tasks_is_scoped_by_company_and_by_role(env):
    async with running_app() as app:
        async with connect(app, issue_token(env, "owner")) as client:
            err, out = await call(client, "search_open_tasks", queries=["Ship onboarding page"])
            assert not err and [t["task_id"] for t in out["Ship onboarding page"]] == ["t1"]
            err, out = await call(client, "search_open_tasks", queries=["Eve secret roadmap"])
            assert not err and out["Eve secret roadmap"] == []   # the other company's task is invisible
            err, out = await call(client, "search_open_tasks", queries=["Fix billing export"], owner_name="Ben Other")
            assert [t["task_id"] for t in out["Fix billing export"]] == ["t2"]
            err, msg = await call(client, "search_open_tasks", queries=["x"], owner_name="Nobody Here")
            assert err and "Nobody Here" in msg
        async with connect(app, issue_token(env, "emp")) as client:   # an employee sees only their own tasks
            err, out = await call(client, "search_open_tasks", queries=["Fix billing export"])
            assert out["Fix billing export"] == []
        async with connect(app, issue_token(env, "eve")) as client:
            err, out = await call(client, "search_open_tasks", queries=["Ship onboarding page", "Eve secret roadmap"])
            assert out["Ship onboarding page"] == [] and [t["task_id"] for t in out["Eve secret roadmap"]] == ["t5"]


async def test_list_overdue_tasks_follows_the_access_rules(env):
    async with running_app() as app:
        seen = {}
        for uid in ("owner", "mgr", "emp", "eve"):
            async with connect(app, issue_token(env, uid)) as client:
                err, out = await call(client, "list_overdue_tasks")
                assert not err
                seen[uid] = {t["task_id"] for t in out["tasks"]}
                assert out["total"] == len(out["tasks"])
    assert seen == {"owner": {"t1", "t2"}, "mgr": {"t1"}, "emp": {"t1"}, "eve": {"t5"}}


async def test_overdue_tasks_are_sorted_with_days_overdue(env):
    env.data["tasks/t6"] = task("Even later", "emp", "Anika Rao", deadline=(TODAY - timedelta(days=30)).isoformat())
    async with running_app() as app, connect(app, issue_token(env, "owner")) as client:
        err, out = await call(client, "list_overdue_tasks")
    assert [t["task_id"] for t in out["tasks"]] == ["t6", "t1", "t2"] and out["tasks"][0]["days_overdue"] == 30


async def test_workload_resolves_names_and_hides_other_people_from_employees(env):
    async with running_app() as app:
        async with connect(app, issue_token(env, "mgr")) as client:
            err, out = await call(client, "get_member_workload", names=["Anika"])
            assert not err and out["Anika"]["name"] == "Anika Rao" and out["Anika"]["open"] == 2 and out["Anika"]["overdue"] == 1
            err, msg = await call(client, "get_member_workload", names=["Zed Nobody"])
            assert err and "Zed Nobody" in msg
        async with connect(app, issue_token(env, "emp")) as client:
            err, out = await call(client, "get_member_workload", names=["Anika Rao"])
            assert not err and out["Anika Rao"]["open"] == 2
            err, msg = await call(client, "get_member_workload", names=["Ben Other"])
            assert err and "own workload" in msg


async def test_workload_says_when_a_person_is_outside_the_viewers_team(env):
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        err, out = await call(client, "get_member_workload", names=["Anika Rao", "Ben Other"])
    assert not err and out["Anika Rao"]["open"] == 2
    assert out["Ben Other"] == {"name": "Ben Other", "visible": False, "note": "Not visible to you: this person is outside your team."}
    async with running_app() as app, connect(app, issue_token(env, "owner")) as client:
        err, out = await call(client, "get_member_workload", names=["Ben Other"])
    assert not err and out["Ben Other"]["open"] == 1 and "visible" not in out["Ben Other"]


async def test_the_bearer_scheme_is_case_insensitive_and_spans_carry_the_company_not_the_email(env, monkeypatch):
    seen = []
    real = mcp_server.telemetry.tool_span

    def spy(*a, **k):
        cm = real(*a, **k)

        class Wrap:
            def __enter__(self):
                span = cm.__enter__()
                orig = span.set_attribute
                span.set_attribute = lambda key, value: (seen.append((key, value)), orig(key, value))[1]
                return span

            def __exit__(self, *exc):
                return cm.__exit__(*exc)
        return Wrap()

    monkeypatch.setattr(mcp_server.telemetry, "tool_span", spy)
    token = issue_token(env, "mgr")
    async with running_app() as app:
        async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as c:
            r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                             headers={"Authorization": f"bearer {token}", "Accept": "application/json, text/event-stream"})
        assert r.status_code == 200, r.text
        async with connect(app, token) as client:
            await call(client, "list_overdue_tasks")
    assert ("cognition.company_id", CO) in seen and not any("@" in str(v) for _, v in seen)


async def test_past_decisions_only_from_meetings_the_user_may_see(env):
    store = memory.get_store()
    await actions.save_decisions_to_memory(store, CO, "m1", "Planning", "2026-01-05", [
        {"title": "Adopt weekly demos", "description": "Every Friday", "type": "decision"}])
    await actions.save_decisions_to_memory(store, CO, "m2", "Billing sync", "2026-01-06", [
        {"title": "Adopt weekly billing audits", "description": "Every Monday", "type": "decision"}])
    async with running_app() as app:
        async with connect(app, issue_token(env, "owner")) as client:
            err, out = await call(client, "search_past_decisions", query="adopt weekly", limit=5)
            assert not err and {d["meeting_title"] for d in out} == {"Planning", "Billing sync"}
        async with connect(app, issue_token(env, "emp")) as client:
            err, out = await call(client, "search_past_decisions", query="adopt weekly")
            assert [d["meeting_title"] for d in out] == ["Planning"]
        async with connect(app, issue_token(env, "eve")) as client:
            err, out = await call(client, "search_past_decisions", query="adopt weekly")
            assert out == []


async def test_decision_search_finds_visible_matches_even_when_hidden_ones_outrank_them(env):
    store = memory.get_store()
    hidden = [{"title": "billing audit", "description": f"billing audit billing audit {i}", "type": "decision"} for i in range(60)]
    await actions.save_decisions_to_memory(store, CO, "m2", "Billing sync", "2026-01-06", hidden)
    await actions.save_decisions_to_memory(store, CO, "m1", "Planning", "2026-01-05", [
        {"title": "Audit rollout", "description": "who runs the billing audit rollout plan", "type": "decision"}])
    top = await store.asearch(("co_1", "decisions"), query="billing audit", limit=50)
    assert all(h.value["meeting_id"] == "m2" for h in top)   # the visible decision really is outranked by 50+
    async with running_app() as app:
        async with connect(app, issue_token(env, "emp")) as client:
            err, out = await call(client, "search_past_decisions", query="billing audit", limit=3)
        assert not err and [d["meeting_title"] for d in out] == ["Planning"]
        async with connect(app, issue_token(env, "mgr")) as client:
            err, out = await call(client, "search_past_decisions", query="billing audit", limit=3)
        assert not err and [d["meeting_title"] for d in out] == ["Planning"]
        async with connect(app, issue_token(env, "owner")) as client:
            err, out = await call(client, "search_past_decisions", query="billing audit", limit=3)
        assert [d["meeting_title"] for d in out] == ["Billing sync"] * 3


async def test_propose_task_creates_a_pending_task_that_needs_review(env):
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        err, out = await call(client, "propose_task", title="Draft the Q3 plan", description="Outline goals",
                              owner_name="Anika", deadline_text="2030-01-15", meeting_id="m1")
    assert not err and out["validated"] == "pending" and out["owner"] == "Anika Rao" and out["deadline_date"] == "2030-01-15"
    saved = env.data[f"tasks/{out['task_id']}"]
    assert saved["validated"] == "pending"
    assert (saved["source"], saved["needs_review"], saved["review_reason"]) == (
        "mcp", True, "Proposed via MCP; needs manager approval")
    assert (saved["owner_uid"], saved["companyId"], saved["meeting_id"], saved["teamManagerId"], saved["status"]) == (
        "emp", CO, "m1", "mgr", "pending")
    assert saved["deadline_date"] == "2030-01-15" and saved["createdBy"] == "mgr" and "validatedBy" not in saved


async def test_propose_task_without_meeting_or_owner_and_with_duplicates(env):
    async with running_app() as app, connect(app, issue_token(env, "owner")) as client:
        err, out = await call(client, "propose_task", title="Ship onboarding page", description="",
                              owner_name="unassigned", deadline_text="whenever")
    assert not err and out["owner"] is None and out["possible_duplicates"][0]["task_id"] == "t1"
    saved = env.data[f"tasks/{out['task_id']}"]
    assert saved["owner_uid"] is None and saved["assigned_to"] == "unassigned" and saved["deadline_date"] is None
    assert saved["meeting_id"] is None and saved["validated"] == "pending"


async def test_propose_task_rejects_bad_owner_meeting_and_input(env):
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        before = {k for k in env.data if k.startswith("tasks/")}
        err, msg = await call(client, "propose_task", title="Do it", description="", owner_name="Ghost Person", deadline_text="Friday")
        assert err and "Ghost Person" in msg
        err, msg = await call(client, "propose_task", title="Do it", description="", owner_name="Anika",
                              deadline_text="Friday", meeting_id="m_other")
        assert err and "Meeting not found" in msg
        err, msg = await call(client, "propose_task", title="x" * 500, description="", owner_name="Anika", deadline_text="Friday")
        assert err
        assert {k for k in env.data if k.startswith("tasks/")} == before


async def test_a_manager_who_only_attended_a_meeting_cannot_attach_tasks_to_it(env):
    env.data["meetings/m3"] = {"companyId": CO, "title": "Other team", "teamManagerId": "mgr2", "memberUids": ["mgr"]}
    assert access.meeting_view({"uid": "mgr", **USERS["mgr"]}, env.data["meetings/m3"]) == access.MEMBER
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        before = {k for k in env.data if k.startswith("tasks/")}
        err, msg = await call(client, "propose_task", title="Attach me", description="", owner_name="Anika",
                              deadline_text="Friday", meeting_id="m3")
        assert err and "manager or the owner" in msg
        assert {k for k in env.data if k.startswith("tasks/")} == before
    async with running_app() as app, connect(app, issue_token(env, "owner")) as client:   # the owner may
        err, out = await call(client, "propose_task", title="Attach me", description="", owner_name="Anika",
                              deadline_text="Friday", meeting_id="m3")
        assert not err and env.data[f"tasks/{out['task_id']}"]["teamManagerId"] == "mgr2"


async def test_blank_and_padded_titles(env):
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        before = {k for k in env.data if k.startswith("tasks/")}
        err, _ = await call(client, "propose_task", title="     ", description="", owner_name="Anika", deadline_text="Friday")
        assert err and {k for k in env.data if k.startswith("tasks/")} == before
        err, out = await call(client, "propose_task", title="   Padded title  ", description="", owner_name="  Anika ", deadline_text="Friday")
        assert not err and env.data[f"tasks/{out['task_id']}"]["title"] == "Padded title"


async def test_an_employee_token_cannot_propose_tasks(env):
    async with running_app() as app, connect(app, issue_token(env, "emp")) as client:
        err, msg = await call(client, "propose_task", title="Sneaky task", description="", owner_name="Anika Rao", deadline_text="Friday")
    assert err and "Only managers and owners" in msg
    assert not any(t.get("title") == "Sneaky task" for k, t in env.data.items() if k.startswith("tasks/"))


async def test_a_demoted_user_keeps_the_token_but_loses_write_access(env):
    token = issue_token(env, "mgr")
    env.data["users/mgr"] = {**USERS["mgr"], "role": "employee"}
    async with running_app() as app, connect(app, token) as client:
        err, msg = await call(client, "propose_task", title="Sneaky task", description="", owner_name="Anika Rao", deadline_text="Friday")
    assert err and "Only managers and owners" in msg


async def test_input_limits_are_enforced(env):
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        for name, args in [("lookup_company_knowledge", {"terms": []}),
                           ("lookup_company_knowledge", {"terms": ["a"] * 11}),
                           ("search_past_decisions", {"query": "x", "limit": 11}),
                           ("search_open_tasks", {"queries": ["x" * 121]}),
                           ("get_member_workload", {"names": []})]:
            err, _ = await call(client, name, **args)
            assert err, (name, args)


async def test_each_request_uses_its_own_token(env):
    """Two users interleaved over one app: nothing leaks between requests."""
    async with running_app() as app:
        async with connect(app, issue_token(env, "emp")) as emp, connect(app, issue_token(env, "owner")) as owner:
            for _ in range(2):
                assert {t["task_id"] for t in (await call(emp, "list_overdue_tasks"))[1]["tasks"]} == {"t1"}
                assert {t["task_id"] for t in (await call(owner, "list_overdue_tasks"))[1]["tasks"]} == {"t1", "t2"}


async def test_tool_errors_do_not_leak_secrets(env, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "sk-super-secret-key-123")

    async def boom(*a, **k):
        raise RuntimeError("upstream said key=sk-super-secret-key-123 is bad")
    monkeypatch.setattr(tools, "lookup_company_knowledge", boom)
    async with running_app() as app, connect(app, issue_token(env, "mgr")) as client:
        err, msg = await call(client, "lookup_company_knowledge", terms=["BMS"])
    assert err and "sk-super-secret-key-123" not in msg and "upstream" not in msg and "lookup_company_knowledge" in msg


async def test_missing_or_bad_tokens_get_401_before_reaching_mcp(env):
    issue_token(env, "mgr")
    async with running_app() as app:
        for headers in ({}, {"Authorization": "Bearer mos_ext_nope"}, {"Authorization": "Bearer firebase-id-token"},
                        {"Authorization": "mos_ext_mgr"}):
            async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as c:
                r = await c.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=headers)
            assert r.status_code == 401, headers
            assert r.headers["www-authenticate"] == "Bearer"


async def test_the_gateway_answers_503_when_not_running(env):
    app = FastAPI()
    mcp_server.mount(app)
    headers = {"Authorization": f"Bearer {issue_token(env, 'mgr')}"}
    async with httpx2.AsyncClient(transport=httpx2.ASGITransport(app=app), base_url="http://test") as c:
        assert (await c.post("/mcp", json={}, headers=headers)).status_code == 503
        assert (await c.post("/mcp", json={})).status_code == 401


async def test_the_app_can_start_twice(env):
    token = issue_token(env, "mgr")
    for _ in range(2):
        async with running_app() as app, connect(app, token) as client:
            assert len((await client.list_tools()).tools) == 6


def test_main_mounts_mcp_and_its_lifespan_starts_the_gateway(monkeypatch):
    from fastapi.testclient import TestClient
    import main
    from agent import runner
    assert {"/mcp", "/mcp/"} <= {getattr(r, "path", None) for r in main.app.routes}
    client = TestClient(main.app)   # no lifespan needed for auth: it runs before MCP
    assert client.post("/mcp", json={}).status_code == 401
    assert client.post("/mcp/", json={}, headers={"Authorization": "Bearer mos_ext_nope"}).status_code == 401

    async def nothing(*a, **k):
        return None
    for name in ("init_runner", "sweep_stale_runs"):
        monkeypatch.setattr(runner, name, lambda *a, **k: None)
    monkeypatch.setattr(runner, "shutdown_runner", nothing)
    monkeypatch.setattr(main, "init_memory", nothing)
    monkeypatch.setattr(main, "close_memory", nothing)
    assert mcp_server.gateway._server is None
    with TestClient(main.app):
        assert mcp_server.gateway._server is not None
    assert mcp_server.gateway._server is None
