"""Load a case, seed a fresh fake Firestore and in-memory store from it, and run the meeting graph to the approval interrupt.

Only the language model (and, in live mode, the embedding model) is real. Firestore is `evals._fake_firestore.FakeDb`.
Nothing here writes to the real database, and the graph is stopped at the approval step, so no task is ever created.
"""
import asyncio
import json
import logging
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.memory import InMemoryStore

import demo_data
from agent import actions as act
from agent import graph as graph_module
from agent import memory, tools
from agent.deterministic import task_doc_id
from agent.graph import build_meeting_graph, run_config
from agent.schemas import KnowledgeEntryIn
from evals._fake_firestore import FakeDb

CASES_DIR = Path(__file__).parent / "cases"
COMPANY_ID = "eval_co"
MEETING_ID = "eval_meeting"
PAST_MEETING_ID = "eval_past_meeting"
OWNER_UID = "eval_owner"
DEMO = "demo"   # in a case file: "use demo_data's version of this section"
SEED_ATTEMPTS = 3
SEED_BACKOFF_SECONDS = (1.0, 3.0)   # waits between the attempts

log = logging.getLogger(__name__)


def case_ids() -> list[str]:
    return sorted(p.stem for p in CASES_DIR.glob("*.json"))


def load_case(case_id: str) -> dict:
    """A case with its transcript, participants and title filled in from the referenced demo sample (if any)."""
    path = CASES_DIR / f"{case_id}.json"
    if not path.exists():
        raise SystemExit(f"Unknown case '{case_id}'. Available: {', '.join(case_ids())}")
    case = json.loads(path.read_text())
    case.setdefault("id", case_id)
    if sample_id := case.get("sample_id"):
        sample = next((s for s in demo_data.SAMPLES if s["id"] == sample_id), None)
        if sample is None:
            raise ValueError(f"Case {case_id} refers to the unknown demo sample '{sample_id}'")
        for key in ("transcript", "participants", "title"):
            case.setdefault(key, sample[key])
    return case


def _section(case: dict, key: str, demo_value):
    value = case.get(key, [])
    return demo_value if value == DEMO else value


def meeting_dt(case: dict) -> datetime:
    return datetime.fromisoformat(case["meeting_date"])


def _nice_date(d: datetime) -> str:
    return f"{d:%A}, {d:%B} {d.day}, {d.year} ({d.date().isoformat()})"


def _render(text: str, meeting: datetime) -> str:
    """Same placeholder as routes/demo.py: the Q3 review is 21 days after the (fixed) meeting date."""
    return text.replace("{q3_review}", _nice_date(meeting + timedelta(days=21)))


def knowledge_terms(case: dict) -> list[str]:
    """Every term and alias in the case's knowledge base."""
    return [name for e in _section(case, "knowledge", demo_data.KNOWLEDGE) for name in [e["term"], *e.get("aliases", [])]]


def open_task_titles(case: dict) -> list[str]:
    return [t["title"] for t in _section(case, "open_tasks", demo_data.TASKS)]


def uid_of(key: str) -> str:
    return f"eval_{key}"


def task_id_of(title: str) -> str:
    """The id the seeded open task with this title gets (the dry-run scripts need it for update and skip)."""
    return task_doc_id(PAST_MEETING_ID, title)


def roster_of(case: dict) -> list[dict]:
    """The roster in the shape the agent receives: {uid, name, role, jobTitle, managerId?}."""
    out = []
    for p in _section(case, "roster", demo_data.ROSTER):
        member = {"uid": uid_of(p["key"]), "name": p["name"], "role": p["role"], "jobTitle": p.get("jobTitle", "")}
        if p.get("manager"):
            member["managerId"] = uid_of(p["manager"])
        out.append(member)
    return out


def seed_db(case: dict) -> FakeDb:
    meeting = meeting_dt(case)
    roster_def = _section(case, "roster", demo_data.ROSTER)
    by_key = {p["key"]: p for p in roster_def}
    db = FakeDb()
    db.collection("companies").document(COMPANY_ID).set({"name": "Eval Co"})
    for p in roster_def:
        db.collection("users").document(uid_of(p["key"])).set(
            {"name": p["name"], "role": p["role"], "companyId": COMPANY_ID, "jobTitle": p.get("jobTitle", "")})
    db.collection("meetings").document(MEETING_ID).set(
        {"companyId": COMPANY_ID, "memberUids": [], "title": case.get("title", "Eval meeting")})
    db.collection("meetings").document(PAST_MEETING_ID).set(
        {"companyId": COMPANY_ID, "memberUids": [], "title": demo_data.PAST_MEETING["title"]})
    for t in _section(case, "open_tasks", demo_data.TASKS):
        due = (meeting + timedelta(days=t["days"])).date().isoformat()
        owner = by_key[t["owner"]]
        db.collection("tasks").document(task_id_of(t["title"])).set({
            "meeting_id": PAST_MEETING_ID, "title": t["title"], "description": t.get("description", ""),
            "assigned_to": owner["name"].lower(), "owner_uid": uid_of(t["owner"]),
            "deadline": due, "deadline_text": due, "deadline_date": due,
            "status": t.get("status", "pending"), "progress": t.get("progress", 0), "companyId": COMPANY_ID,
            "validated": "approved", "acceptance": "accepted", "source": "ai"})
    return db


async def seed_store(case: dict, store) -> None:
    meeting = meeting_dt(case)
    for entry in _section(case, "knowledge", demo_data.KNOWLEDGE):
        await act.save_knowledge(store, COMPANY_ID, KnowledgeEntryIn(
            kind=entry["kind"], term=entry["term"], aliases=entry.get("aliases", []),
            meaning=_render(entry["meaning"], meeting)), source="manual", created_at=meeting.isoformat())
    past = _section(case, "past_decisions", demo_data.PAST_MEETING["decisions"] + demo_data.PAST_MEETING["risks"])
    items = [{"title": d["title"], "description": d.get("description", ""), "type": d.get("type", "risk" if "severity" in d else "decision")}
             for d in past]
    if items:
        await act.save_decisions_to_memory(store, COMPANY_ID, PAST_MEETING_ID, demo_data.PAST_MEETING["title"],
                                           (meeting - timedelta(days=5)).isoformat(), items)


def initial_state(case: dict) -> dict:
    return {"meeting_id": MEETING_ID, "company_id": COMPANY_ID, "user_uid": OWNER_UID,
            "meeting_title": case.get("title", "Eval meeting"), "meeting_date": case["meeting_date"],
            "transcript": _render(case["transcript"], meeting_dt(case)), "participants": case["participants"],
            "roster": roster_of(case), "team_manager_id": None}


def make_store(embeddings) -> InMemoryStore:
    return InMemoryStore(index={"dims": memory.EMBEDDING_DIMS, "embed": embeddings, "fields": ["text"]})


async def seed_store_with_retry(case: dict, embeddings) -> InMemoryStore:
    """A freshly seeded store. Seeding embeds every knowledge entry and decision, which in live mode can hit a rate
    limit, so it is tried SEED_ATTEMPTS times with a growing pause, each time on an empty store."""
    for attempt in range(1, SEED_ATTEMPTS + 1):
        store = make_store(embeddings)
        try:
            await seed_store(case, store)
            return store
        except Exception as exc:
            if attempt == SEED_ATTEMPTS:
                raise RuntimeError(f"seeding the knowledge base failed {SEED_ATTEMPTS} times: {type(exc).__name__}") from exc
            wait = SEED_BACKOFF_SECONDS[min(attempt - 1, len(SEED_BACKOFF_SECONDS) - 1)]
            log.warning("Seeding case %s failed (%s); retrying in %ss", case["id"], type(exc).__name__, wait)
            await asyncio.sleep(wait)


async def run_case(case: dict, embeddings, store=None) -> dict:
    """Seed everything (unless a seeded `store` is passed in), run the graph until it stops at the approval interrupt and
    return {"state": final state values, "wall_seconds": ..., "stopped_at": next nodes}. The caller sets up the model
    (live Gemini, or a scripted one via `agent.llm.set_model_factory`)."""
    db = seed_db(case)
    store = store if store is not None else await seed_store_with_retry(case, embeddings)
    graph = build_meeting_graph(checkpointer=InMemorySaver(), store=store)
    config = run_config(f"eval-{case['id']}-{uuid.uuid4().hex[:8]}")

    modules = (graph_module, tools, act)
    saved = [m.db for m in modules]
    for m in modules:
        m.db = db
    try:
        started = time.perf_counter()
        await graph.ainvoke(initial_state(case), config)
        wall = time.perf_counter() - started
        snapshot = await graph.aget_state(config)
    finally:
        for m, old in zip(modules, saved):
            m.db = old
    return {"state": dict(snapshot.values), "wall_seconds": wall, "stopped_at": list(snapshot.next)}
