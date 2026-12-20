"""The company knowledge and lessons API against the in-memory LangGraph store (hashing embedder) and a fake Firestore."""
import asyncio
import json

import pytest
from fastapi.testclient import TestClient

import auth_middleware
from agent import actions, memory, tools
from agent.schemas import KnowledgeEntryIn, Lesson
from main import app
from routes import knowledge
from tests.fake_firestore import FakeDb

CO, OTHER_CO = "co_1", "co_2"
OWNER = {"uid": "owner", "name": "Olivia Owner", "role": "pm", "companyId": CO}
MGR = {"uid": "mgr", "name": "Alan Alpha", "role": "manager", "companyId": CO}
EMP = {"uid": "emp", "name": "Priya Shah", "role": "employee", "companyId": CO}
OTHER_OWNER = {"uid": "eve", "name": "Eve Else", "role": "pm", "companyId": OTHER_CO}


@pytest.fixture
def env(monkeypatch):
    for var in ("GEMINI_API_KEYS", "GEMINI_API_KEY", "DATABASE_URL"):
        monkeypatch.delenv(var, raising=False)
    memory.reset_memory_for_tests()
    fake = FakeDb()
    monkeypatch.setattr(knowledge, "db", fake)
    client = TestClient(app)   # no lifespan: the store is created lazily, in memory
    yield client, fake
    app.dependency_overrides.clear()
    memory.reset_memory_for_tests()


def as_user(user):
    app.dependency_overrides[auth_middleware.get_current_profile] = lambda: user


def entry(term="OKR", meaning="Objectives and key results", kind="acronym", aliases=()):
    return {"kind": kind, "term": term, "aliases": list(aliases), "meaning": meaning}


def terms(client):
    return [i["term"] for i in client.get("/knowledge").json()["items"]]


def log(fake):
    return sorted((d for p, d in fake.data.items() if p.startswith(f"companies/{CO}/knowledgeLog/")), key=lambda d: d["at"])


async def lookup(terms_, company=CO):
    return json.loads(await tools.lookup_company_knowledge(terms_, company, memory.get_store()))


def test_crud_round_trip(env):
    client, fake = env
    as_user(OWNER)
    r = client.post("/knowledge", json=entry("OKR", aliases=["okrs"]))
    assert r.status_code == 200
    item = r.json()
    assert item["key"] == "okr" and item["source"] == "manual" and item["aliases"] == ["okrs"] and item["created_at"]
    assert set(item) == {"key", "kind", "term", "aliases", "meaning", "source", "created_at"}

    assert client.get("/knowledge").json() == {"items": [item]}   # the alias record is not listed

    r = client.put("/knowledge/okr", json=entry("OKR", "Goals and results", aliases=["okrs"]))
    assert r.status_code == 200
    updated = r.json()
    assert updated["meaning"] == "Goals and results" and updated["created_at"] == item["created_at"]
    assert client.get("/knowledge").json()["items"] == [updated]

    assert client.delete("/knowledge/okr").json() == {"ok": True}
    assert client.get("/knowledge").json() == {"items": []}
    assert [e["action"] for e in log(fake)] == ["create", "update", "delete"]
    assert all(e["by"] == "owner" and e["key"] == "okr" for e in log(fake))


def test_items_are_sorted_by_term(env):
    client, _ = env
    as_user(MGR)
    for term in ("Zeta", "alpha", "Mu"):
        client.post("/knowledge", json=entry(term, kind="other"))
    assert terms(client) == ["alpha", "Mu", "Zeta"]


def test_duplicate_term_is_409(env):
    client, fake = env
    as_user(OWNER)
    assert client.post("/knowledge", json=entry("OKR")).status_code == 200
    assert client.post("/knowledge", json=entry("okr", "again")).status_code == 409
    assert client.post("/knowledge", json=entry("O.K.R", "again")).status_code == 409   # same normalized key
    assert len(log(fake)) == 1


def test_unusable_term_is_422(env):
    client, _ = env
    as_user(OWNER)
    assert client.post("/knowledge", json=entry("!!!")).status_code == 422


async def test_alias_is_found_by_the_agent_tool(env):
    client, _ = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("Project Phoenix", "The billing rewrite", kind="project", aliases=["PHX"]))
    found = (await lookup(["PHX"]))["PHX"]
    assert found["found"] and found["match"] == "exact"
    assert found["entries"][0]["term"] == "Project Phoenix" and found["entries"][0]["meaning"] == "The billing rewrite"


async def test_update_with_a_term_change_moves_the_key_and_old_aliases(env):
    client, _ = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("Project Phoenix", "The billing rewrite", kind="project", aliases=["PHX", "Firebird"]))
    r = client.put("/knowledge/project phoenix", json=entry("Project Falcon", "The billing rewrite", kind="project", aliases=["PHX", "FLC"]))
    assert r.status_code == 200 and r.json()["key"] == "project falcon"
    assert terms(client) == ["Project Falcon"]
    assert client.put("/knowledge/project phoenix", json=entry("Project Falcon")).status_code == 404   # old key is gone

    assert (await lookup(["Project Phoenix"]))["Project Phoenix"]["match"] != "exact"   # the old term is no longer an exact hit
    store = memory.get_store()
    ns = memory.knowledge_ns(CO)
    assert await store.aget(ns, "firebird") is None                              # dropped alias
    assert (await store.aget(ns, "phx")).value["alias_of"] == "project falcon"   # kept alias follows the entry
    assert (await store.aget(ns, "flc")).value["alias_of"] == "project falcon"
    assert (await lookup(["FLC"]))["FLC"]["entries"][0]["term"] == "Project Falcon"


async def test_rename_keeping_the_old_name_as_an_alias(env):
    client, _ = env
    as_user(OWNER)
    created = client.post("/knowledge", json=entry("Project Phoenix", "The billing rewrite", kind="project", aliases=["PHX"])).json()
    r = client.put("/knowledge/project phoenix", json=entry("Project Falcon", "The billing rewrite", kind="project",
                                                          aliases=["Project Phoenix", "PHX"]))
    assert r.status_code == 200 and r.json()["key"] == "project falcon" and r.json()["created_at"] == created["created_at"]
    assert terms(client) == ["Project Falcon"]
    for name in ("Project Phoenix", "PHX"):
        found = (await lookup([name]))[name]
        assert found["found"] and found["match"] == "exact" and found["entries"][0]["term"] == "Project Falcon"
    record = await memory.get_store().aget(memory.knowledge_ns(CO), "project phoenix")
    assert record.value == {"alias_of": "project falcon", "text": "Project Phoenix"}


def test_update_errors(env):
    client, _ = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("OKR"))
    client.post("/knowledge", json=entry("KPI", "Key performance indicator"))
    assert client.put("/knowledge/missing", json=entry("X")).status_code == 404
    assert client.put("/knowledge/okr", json=entry("KPI")).status_code == 409    # rename onto an existing entry
    assert sorted(terms(client)) == ["KPI", "OKR"]


def test_update_keeps_the_learned_source(env):
    client, _ = env
    as_user(OWNER)
    asyncio.run(actions.save_knowledge(memory.get_store(), CO, KnowledgeEntryIn(**entry("SLA", "Service level agreement")), source="learned"))
    assert client.put("/knowledge/sla", json=entry("SLA", "Service level agreement (contract)")).json()["source"] == "learned"


async def test_delete_removes_the_aliases(env):
    client, _ = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("Project Phoenix", "The billing rewrite", kind="project", aliases=["PHX"]))
    assert client.delete("/knowledge/project phoenix").json() == {"ok": True}
    assert await memory.get_store().aget(memory.knowledge_ns(CO), "phx") is None
    assert client.delete("/knowledge/project phoenix").status_code == 404
    assert client.delete("/knowledge/phx").status_code == 404   # an alias key is not an entry


def test_bulk_parsing(env):
    client, fake = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("OKR"))
    text = "\n".join([
        "SLA: Service level agreement",
        "QBR - Quarterly business review",
        "",
        "Project Phoenix - The billing rewrite: phase one",   # the first separator wins
        "e-commerce: Online store",                          # a hyphen without spaces is not a separator
        "okr: duplicate of an existing term",
        "no separator here",
        "EMPTY:",
        "TOOLONGACRONYM: eleven letters",
        "Q3: Third quarter",
        "SLA: duplicate inside the text",
    ])
    r = client.post("/knowledge/bulk", json={"text": text})
    assert r.status_code == 200
    assert r.json() == {"created": 6, "skipped": ["okr: duplicate of an existing term", "no separator here", "EMPTY:",
                                                    "SLA: duplicate inside the text"]}
    by_term = {i["term"]: i for i in client.get("/knowledge").json()["items"]}
    assert by_term["SLA"]["kind"] == "acronym" and by_term["QBR"]["kind"] == "acronym" and by_term["Q3"]["kind"] == "acronym"
    assert by_term["TOOLONGACRONYM"]["kind"] == "other"   # more than 6 characters
    assert by_term["Project Phoenix"]["kind"] == "other" and by_term["Project Phoenix"]["meaning"] == "The billing rewrite: phase one"
    assert by_term["e-commerce"]["meaning"] == "Online store"
    assert by_term["SLA"]["meaning"] == "Service level agreement"   # the first line won
    assert len([e for e in log(fake) if e["action"] == "create"]) == 7   # OKR plus six bulk entries


def test_bulk_caps_entries_per_call_and_text_size(env):
    client, _ = env
    as_user(OWNER)
    lines = [f"term{i}: meaning {i}" for i in range(210)]
    r = client.post("/knowledge/bulk", json={"text": "\n".join(lines)}).json()
    assert r["created"] == 200 and r["skipped"] == lines[200:]
    assert len(client.get("/knowledge").json()["items"]) == 200
    assert client.post("/knowledge/bulk", json={"text": "x" * 20_001}).status_code == 422
    assert client.post("/knowledge/bulk", json={"text": "\n".join(lines[200:])}).json()["created"] == 10   # the rest on a second call


async def seed_lessons(company=CO):
    store = memory.get_store()
    keys = []
    for text in ("Ask who owns vendor tasks", "Treat 'EOD' as 5pm", "Split scope into phases"):
        saved = await actions.save_lesson(store, company, Lesson(text=text, kind="other", keywords=["x"]),
                                          source_meeting_id="m1", created_by="owner")
        keys.append(saved["key"])
    return keys


async def test_lessons_list_newest_first_and_delete(env):
    client, fake = env
    as_user(MGR)
    k1, k2, k3 = await seed_lessons()
    items = client.get("/knowledge/lessons").json()["items"]
    assert [i["text"] for i in items] == ["Split scope into phases", "Treat 'EOD' as 5pm", "Ask who owns vendor tasks"]
    assert set(items[0]) == {"key", "text", "kind", "keywords", "source_meeting_id", "created_by", "created_at"}
    assert items[0]["source_meeting_id"] == "m1" and items[0]["created_by"] == "owner"

    assert client.delete(f"/knowledge/lessons/{k2}").json() == {"ok": True}
    assert [i["key"] for i in client.get("/knowledge/lessons").json()["items"]] == [k3, k1]
    assert client.delete(f"/knowledge/lessons/{k2}").status_code == 404
    assert log(fake)[-1]["action"] == "delete_lesson" and log(fake)[-1]["key"] == k2


async def test_employee_can_read_but_not_write(env):
    client, fake = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("OKR"))
    (lesson_key, *_) = await seed_lessons()

    as_user(EMP)
    assert terms(client) == ["OKR"]
    assert len(client.get("/knowledge/lessons").json()["items"]) == 3
    assert client.post("/knowledge", json=entry("KPI")).status_code == 403
    assert client.put("/knowledge/okr", json=entry("OKR", "changed")).status_code == 403
    assert client.delete("/knowledge/okr").status_code == 403
    assert client.post("/knowledge/bulk", json={"text": "KPI: indicator"}).status_code == 403
    assert client.delete(f"/knowledge/lessons/{lesson_key}").status_code == 403
    as_user(OWNER)
    assert terms(client) == ["OKR"] and len(client.get("/knowledge/lessons").json()["items"]) == 3
    assert len(log(fake)) == 1


def test_a_caller_without_a_company_is_rejected(env):
    client, _ = env
    as_user({"uid": "u", "name": "No Company", "role": "pm"})
    assert client.get("/knowledge").status_code == 403


async def test_tenant_isolation(env):
    client, fake = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("OKR", aliases=["okrs"]))
    (lesson_key, *_) = await seed_lessons()

    as_user(OTHER_OWNER)
    assert client.get("/knowledge").json() == {"items": []}
    assert client.get("/knowledge/lessons").json() == {"items": []}
    assert client.delete("/knowledge/okr").status_code == 404
    assert client.put("/knowledge/okr", json=entry("OKR", "hijacked")).status_code == 404
    assert client.delete(f"/knowledge/lessons/{lesson_key}").status_code == 404
    assert client.post("/knowledge", json=entry("OKR", "mine")).status_code == 200   # same term is free in another company
    assert (await lookup(["okrs"], OTHER_CO))["okrs"]["found"] is False

    as_user(OWNER)
    assert [i["meaning"] for i in client.get("/knowledge").json()["items"]] == ["Objectives and key results"]
    assert len(client.get("/knowledge/lessons").json()["items"]) == 3
    assert await memory.get_store().aget(memory.knowledge_ns(CO), "okrs") is not None
    assert not any(p.startswith(f"companies/{OTHER_CO}/knowledgeLog/") and d["action"] != "create" for p, d in fake.data.items())


async def test_listing_pages_past_a_hundred_records(env):
    client, _ = env
    as_user(OWNER)
    store = memory.get_store()
    for i in range(130):   # more raw records than one page, with aliases counting as records
        await actions.save_knowledge(store, CO, KnowledgeEntryIn(
            **entry(f"term {i:03d}", f"meaning {i}", kind="other", aliases=[f"alias {i:03d}"])))
    items = client.get("/knowledge").json()["items"]
    assert len(items) == 130 and items[0]["term"] == "term 000" and items[-1]["term"] == "term 129"


async def test_lists_are_capped(env, monkeypatch):
    client, _ = env
    as_user(OWNER)
    monkeypatch.setattr(knowledge, "MAX_ITEMS", 2)
    for term in ("c", "a", "b"):
        client.post("/knowledge", json=entry(term, kind="other"))
    await seed_lessons()
    assert terms(client) == ["a", "b"]
    assert len(client.get("/knowledge/lessons").json()["items"]) == 2


def test_the_list_says_when_it_was_cut_short(env, monkeypatch):
    client, _ = env
    as_user(OWNER)
    client.post("/knowledge", json=entry("OKR"))
    client.post("/knowledge", json=entry("KPI", "Key performance indicator"))
    assert "truncated" not in client.get("/knowledge").json()
    monkeypatch.setattr(knowledge, "MAX_ITEMS", 1)
    body = client.get("/knowledge").json()
    assert len(body["items"]) == 1 and body["truncated"] is True
    monkeypatch.setattr(knowledge, "MAX_ITEMS", 500)
    monkeypatch.setattr(knowledge, "MAX_RAW_RECORDS", 100)   # one page of raw records is read, and it is full only when 100 exist
    assert "truncated" not in client.get("/knowledge").json()
    monkeypatch.setattr(knowledge, "MAX_RAW_RECORDS", 2)
    assert client.get("/knowledge").json()["truncated"] is True


def test_a_failed_log_write_after_a_committed_change_is_logged_not_raised(env, monkeypatch, caplog):
    client, fake = env
    as_user(OWNER)

    class BrokenDb:
        def collection(self, *_):
            raise RuntimeError("firestore down: key=AIzaSyA1234567890abcdefghijklmnopqrstu")

    monkeypatch.setattr(knowledge, "db", BrokenDb())
    with caplog.at_level("WARNING", logger="routes.knowledge"):
        r = client.post("/knowledge", json=entry("OKR"))
    assert r.status_code == 200 and r.json()["term"] == "OKR"
    monkeypatch.setattr(knowledge, "db", fake)
    assert terms(client) == ["OKR"]   # the entry itself was saved
    assert [rec for rec in caplog.records if "knowledge log" in rec.getMessage()] and "AIza" not in caplog.text
