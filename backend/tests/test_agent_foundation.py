"""Agent foundation: deterministic helpers, Gemini key pool, memory, read tools and write actions."""
import asyncio
import json
from datetime import date, datetime, timedelta, timezone
from typing import Annotated

import httpx
import pytest
from google.genai.errors import ClientError, ServerError
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AnyMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.tools import ToolException
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.prebuilt import ToolNode
from langgraph.store.memory import InMemoryStore
from pydantic import ValidationError
from typing_extensions import TypedDict

from agent import actions, llm, memory, prompts, tools, runner
from agent.deterministic import find_similar_tasks, normalize_term
from agent.schemas import ActionPlan, ApprovalDecision, KnowledgeEntryIn, Lesson, PlannedAction
from tests.fake_firestore import FakeDb

CO, OTHER_CO = 'co_1', 'co_2'
TODAY = datetime.now(timezone.utc).date()


@pytest.fixture(autouse=True)
def clean_state(monkeypatch):
    for var in ('GEMINI_API_KEYS', 'GEMINI_API_KEY', 'DATABASE_URL', 'LLM_MODEL', 'LLM_MODEL_CHEAP'):
        monkeypatch.delenv(var, raising=False)
    memory.reset_memory_for_tests()
    llm.set_model_factory(None)
    yield
    llm.set_model_factory(None)
    memory.reset_memory_for_tests()


@pytest.fixture
def store():
    return memory.get_store()


@pytest.fixture
def fake_db(monkeypatch):
    fake = FakeDb()
    monkeypatch.setattr(tools, 'db', fake)
    monkeypatch.setattr(actions, 'db', fake)
    return fake


# ── Deterministic helpers ─────────────────────────────────────────────────────

@pytest.mark.parametrize('raw, expected', [
    ('  B.M.S ', 'bms'), ('Q3  Review', 'q3 review'), ('R&D-Team!', 'r&d-team'), ('', ''), ('Café  Ops', 'café ops'),
])
def test_normalize_term(raw, expected):
    assert normalize_term(raw) == expected


def test_find_similar_tasks_matches_reworded_titles_and_ignores_unrelated():
    tasks = [
        {'id': 'a', 'title': 'Fix BMS webhook retries', 'description': ''},
        {'id': 'b', 'title': 'Plan the offsite dinner', 'description': 'Book a restaurant'},
        {'id': 'c', 'title': 'Update docs', 'description': 'Document the BMS webhook fix and retry behaviour'},
    ]
    found = find_similar_tasks('BMS webhook fix', tasks)
    assert [t['id'] for t, _ in found][0] == 'a'
    assert 'b' not in [t['id'] for t, _ in found]
    assert all(score >= 0.5 for _, score in found)
    assert [s for _, s in found] == sorted((s for _, s in found), reverse=True)
    assert find_similar_tasks('BMS webhook fix', tasks, limit=1) == found[:1]
    assert find_similar_tasks('Quarterly tax filing', tasks) == []


# ── Schemas ───────────────────────────────────────────────────────────────────

def test_schema_limits():
    with pytest.raises(ValidationError):
        PlannedAction(item_index=0, kind='create', reason='x' * 301)
    with pytest.raises(ValidationError):
        PlannedAction(item_index=0, kind='nope', reason='ok')
    with pytest.raises(ValidationError):
        Lesson(text='x' * 201, kind='other')
    with pytest.raises(ValidationError):
        KnowledgeEntryIn(kind='acronym', term='', meaning='m')
    with pytest.raises(ValidationError):
        KnowledgeEntryIn(kind='acronym', term='t', meaning='m', aliases=['a'] * 11)
    with pytest.raises(ValidationError):
        ApprovalDecision(action_id='a1', decision='maybe')
    plan = ActionPlan(actions=[PlannedAction(item_index=0, kind='skip', task_id='t1', reason='duplicate')])
    assert plan.unknown_terms == [] and plan.actions[0].owner_name == 'unassigned'


# ── Key pool ──────────────────────────────────────────────────────────────────

class FakeChat(BaseChatModel):
    """Answers 'key N', or raises the error configured for key N."""
    key_index: int
    errors: dict = {}

    @property
    def _llm_type(self) -> str:
        return 'fake'

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        CALLS.append(self.key_index)
        if self.key_index in self.errors:
            raise self.errors[self.key_index]
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=f'key {self.key_index}'))])


CALLS: list[int] = []
QUOTA = ClientError(429, {'error': {'code': 429, 'message': 'quota', 'status': 'RESOURCE_EXHAUSTED'}})


def use_fake_keys(n_keys, errors=None):
    CALLS.clear()
    llm.set_model_factory(lambda name, tier, temp, i: FakeChat(key_index=i, errors=errors or {}), n_keys=n_keys)


def test_is_quota_error():
    assert llm.is_quota_error(QUOTA)
    assert llm.is_quota_error(RuntimeError('429 Too Many Requests'))
    assert llm.is_quota_error(RuntimeError('RESOURCE_EXHAUSTED: quota'))
    wrapped = ValueError('wrapped')
    wrapped.__cause__ = QUOTA
    assert llm.is_quota_error(wrapped)
    unrelated = ValueError('during handling')
    unrelated.__context__ = QUOTA   # only an explicit cause counts, not incidental context
    assert not llm.is_quota_error(unrelated)
    assert not llm.is_quota_error(ValueError('bad request, 4290 tokens'))
    assert not llm.is_quota_error(ClientError(400, {'error': {'code': 400, 'message': 'bad', 'status': 'INVALID_ARGUMENT'}}))


async def test_pool_rotates_to_the_next_key_on_quota_error():
    use_fake_keys(2, {0: QUOTA})
    runnable = llm.get_runnable('main')
    out = await runnable.ainvoke('hi')
    assert out.content == 'key 1'
    assert llm.key_index_of(out) == 1
    assert CALLS == [0, 1]
    assert llm._is_cooling(0, llm.model_name('main')) and not llm._is_cooling(1, llm.model_name('main'))

    # The key that failed is now tried last, so the next call goes straight to key 1
    CALLS.clear()
    assert (await runnable.ainvoke('again')).content == 'key 1'
    assert CALLS == [1]


def test_pool_works_synchronously_too():
    use_fake_keys(2, {0: QUOTA})
    assert llm.get_runnable('cheap').invoke('hi').content == 'key 1'


async def test_pool_raises_quota_exhausted_when_every_key_fails_then_fails_fast():
    use_fake_keys(3, {0: QUOTA, 1: QUOTA, 2: RuntimeError('429 slow down')})
    runnable = llm.get_runnable('main')
    with pytest.raises(llm.QuotaExhausted):
        await runnable.ainvoke('hi')
    assert CALLS == [0, 1, 2] * 2   # every key on the main model, then every key on the cheap one
    CALLS.clear()
    with pytest.raises(llm.QuotaExhausted):
        await runnable.ainvoke('hi')
    assert CALLS == []   # every key is cooling down: no calls are wasted


async def test_pool_does_not_rotate_on_other_errors():
    use_fake_keys(2, {0: ValueError('bad prompt')})
    with pytest.raises(ValueError, match='bad prompt'):
        await llm.get_runnable('main').ainvoke('hi')
    assert CALLS == [0] and not llm._is_cooling(0, llm.model_name('main'))


async def test_pool_cooldown_expires():
    use_fake_keys(2, {0: QUOTA})
    runnable = llm.get_runnable('main')
    await runnable.ainvoke('hi')
    llm._cooldowns[(0, llm.model_name('main'))] = 0.0   # long ago
    CALLS.clear()
    await runnable.ainvoke('hi')
    assert CALLS[0] == 0


async def test_pool_applies_build_to_every_key():
    use_fake_keys(2, {0: QUOTA})
    out = await llm.get_runnable('main', lambda m: m | StrOutputParser()).ainvoke('hi')
    assert out == 'key 1'


async def test_key_tracking_survives_outputs_without_metadata():
    use_fake_keys(2, {0: QUOTA})
    holder = llm.start_key_tracking()
    assert await llm.get_runnable('main', lambda m: m | StrOutputParser()).ainvoke('hi') == 'key 1'
    assert holder == [1]


UNAVAILABLE = ServerError(503, {'error': {'code': 503, 'message': 'high demand', 'status': 'UNAVAILABLE'}})


class TierChat(FakeChat):
    """Like FakeChat, for one tier: answers with the tier name and the tools it was given, or hangs."""
    tier: str
    hang: bool = False

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=tools, **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        CALLS.append((self.tier, self.key_index))
        if self.key_index in self.errors:
            raise self.errors[self.key_index]
        text = f"{self.tier} {kwargs.get('tools', '')}".strip()
        return ChatResult(generations=[ChatGeneration(message=AIMessage(content=text))])

    async def _agenerate(self, messages, stop=None, run_manager=None, **kwargs):
        if self.hang:
            CALLS.append((self.tier, self.key_index))
            await asyncio.sleep(30)
        return self._generate(messages, stop, run_manager, **kwargs)


def use_tiers(main_error=None, cheap_error=None, hang=False, n_keys=3):
    CALLS.clear()
    errors = {'main': main_error, 'cheap': cheap_error}
    llm.set_model_factory(lambda name, tier, temp, i: TierChat(
        key_index=i, tier=tier, hang=hang and tier == 'main',
        errors={k: errors[tier] for k in range(n_keys)} if errors[tier] else {}), n_keys=n_keys)


def test_is_overload_error():
    assert llm.is_overload_error(UNAVAILABLE)
    assert llm.is_overload_error(TimeoutError())
    assert llm.is_overload_error(httpx.ReadTimeout('slow'))
    wrapped = ValueError('wrapped')
    wrapped.__cause__ = ServerError(504, {'error': {'status': 'DEADLINE_EXCEEDED'}})
    assert llm.is_overload_error(wrapped)
    assert not llm.is_overload_error(QUOTA)
    assert not llm.is_overload_error(ValueError('bad prompt, 5030 tokens'))


async def test_overloaded_main_tries_one_more_key_then_the_cheap_model_and_is_skipped_after(caplog):
    use_tiers(main_error=UNAVAILABLE)
    out = await llm.get_runnable('main').ainvoke('hi')
    assert out.content == 'cheap'
    assert llm.served_model_of(out) == llm.model_name('cheap')
    assert CALLS == [('main', 0), ('main', 1), ('cheap', 0)]
    assert [r.levelname for r in caplog.records if r.name == 'agent.llm'] == ['WARNING']
    CALLS.clear()
    assert (await llm.get_runnable('main').ainvoke('again')).content == 'cheap'
    assert CALLS == [('cheap', 0)]
    llm._overloaded[llm.model_name('main')] = 0.0   # the cooldown has passed
    CALLS.clear()
    await llm.get_runnable('main').ainvoke('later')
    assert CALLS[0] == ('main', 0)


def test_overload_falls_back_synchronously_too():
    use_tiers(main_error=UNAVAILABLE, n_keys=1)
    assert llm.get_runnable('main').invoke('hi').content == 'cheap'
    assert CALLS == [('main', 0), ('cheap', 0)]


async def test_hanging_main_times_out_and_the_cheap_model_answers(monkeypatch):
    monkeypatch.setenv('LLM_TIMEOUT_SECONDS', '0.05')
    use_tiers(hang=True, n_keys=2)
    out = await asyncio.wait_for(llm.get_runnable('main').ainvoke('hi'), 5)
    assert out.content == 'cheap'
    assert CALLS == [('main', 0), ('main', 1), ('cheap', 0)]


async def test_fallback_keeps_bound_tools():
    use_tiers(main_error=UNAVAILABLE)
    out = await llm.get_runnable('main', lambda m: m.bind_tools(['lookup'])).ainvoke('hi')
    assert out.content == "cheap ['lookup']"


async def test_both_tiers_overloaded_rotates_every_cheap_key_then_raises():
    use_tiers(main_error=UNAVAILABLE, cheap_error=UNAVAILABLE)
    with pytest.raises(llm.ModelOverloaded) as caught:
        await llm.get_runnable('main').ainvoke('hi')
    assert caught.value.__cause__ is UNAVAILABLE
    assert [t for t, _ in CALLS] == ['main'] * 2 + ['cheap'] * 3
    assert runner._classify(caught.value, 'extract') == ('llm', runner.OVERLOADED_MESSAGE)


async def test_quota_on_every_main_key_is_answered_by_the_cheap_model():
    use_tiers(main_error=QUOTA)
    out = await llm.get_runnable('main').ainvoke('hi')
    assert out.content == 'cheap' and llm.served_model_of(out) == llm.model_name('cheap')
    assert [t for t, _ in CALLS] == ['main'] * 3 + ['cheap']
    CALLS.clear()
    assert (await llm.get_runnable('main').ainvoke('again')).content == 'cheap'
    assert CALLS == [('cheap', 0)]   # the main keys are parked, so no call is wasted on them


def test_quota_on_main_falls_back_synchronously_too():
    use_tiers(main_error=QUOTA, n_keys=1)
    assert llm.get_runnable('main').invoke('hi').content == 'cheap'
    assert CALLS == [('main', 0), ('cheap', 0)]


async def test_quota_on_both_models_is_the_clear_quota_error():
    use_tiers(main_error=QUOTA, cheap_error=QUOTA)
    with pytest.raises(llm.QuotaExhausted) as caught:
        await llm.get_runnable('main').ainvoke('hi')
    assert [t for t, _ in CALLS] == ['main'] * 3 + ['cheap'] * 3
    assert runner._classify(caught.value, 'extract') == ('quota', runner.QUOTA_MESSAGE)


def test_the_minutes_prompt_does_not_ask_for_invented_next_steps():
    text = prompts.summary_user('Sync', [], [], [], [], 'hello')
    assert 'No next steps were discussed.' in text and '2-4 bullet points' not in text


async def test_no_key_configured_fails_when_invoked_not_when_built():
    runnable = llm.get_runnable('main')
    with pytest.raises(RuntimeError, match='No Gemini API key configured'):
        await runnable.ainvoke('hi')


def test_keys_and_models_come_from_the_environment(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY', 'single')
    assert llm._api_keys() == ['single']
    monkeypatch.setenv('GEMINI_API_KEYS', 'a, b ,,c')
    assert llm._api_keys() == ['a', 'b', 'c']
    assert llm.model_name('main') == 'gemini-3.6-flash' and llm.model_name('cheap') == 'gemini-3.1-flash-lite'
    monkeypatch.setenv('LLM_MODEL', 'gemini/gemini-x')
    assert llm.model_name('main') == 'gemini-x'


def test_real_models_are_built_one_per_key_with_low_retries(monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEYS', 'key-a,key-b')
    name, models = llm._build_models('main', 0.2)
    assert name == 'gemini-3.6-flash' and len(models) == 2
    assert all(m.max_retries == 1 and m.temperature == 0.2 for m in models)
    assert llm.get_runnable('main') is not None   # building the pool needs no network


# ── Memory ────────────────────────────────────────────────────────────────────

async def test_memory_is_lazy_and_in_memory_without_database_url(store):
    assert memory.get_store() is store and memory.get_checkpointer() is memory.get_checkpointer()
    memory.reset_memory_for_tests()
    await memory.init_memory()
    assert isinstance(memory.get_store(), InMemoryStore)
    assert memory.get_store() is not store


async def test_init_memory_replaces_lazily_created_instances_when_database_url_is_set(monkeypatch):
    events = []

    class FakePool:
        @staticmethod
        async def check_connection(conn):   # the real pool's connection test, passed as `check=`
            return None

        def __init__(self, url, **kwargs):
            assert kwargs['check'] is FakePool.check_connection   # a stale Neon connection is tested before it is used
            events.append(('pool', url, kwargs['kwargs']['autocommit']))

        async def open(self):
            events.append('open')

        async def close(self):
            events.append('close')

    class FakePg:
        def __init__(self, pool, **kwargs):
            self.pool, self.kwargs = pool, kwargs

        async def setup(self):
            events.append(f'setup {type(self).__name__}')

    class FakeSaver(FakePg):
        pass

    class FakeStore(FakePg):
        pass

    import langgraph.checkpoint.postgres.aio as saver_mod
    import langgraph.store.postgres.aio as store_mod
    import psycopg_pool
    monkeypatch.setattr(psycopg_pool, 'AsyncConnectionPool', FakePool)
    monkeypatch.setattr(saver_mod, 'AsyncPostgresSaver', FakeSaver)
    monkeypatch.setattr(store_mod, 'AsyncPostgresStore', FakeStore)

    lazy_store, lazy_saver = memory.get_store(), memory.get_checkpointer()   # e.g. a graph compiled at import time
    monkeypatch.setenv('DATABASE_URL', 'postgresql://example/db')
    await memory.init_memory()
    store, saver = memory.get_store(), memory.get_checkpointer()
    assert isinstance(store, FakeStore) and isinstance(saver, FakeSaver)
    assert store is not lazy_store and saver is not lazy_saver
    assert store.pool is saver.pool   # one shared pool
    assert store.kwargs['index']['fields'] == ['text']
    assert events == [('pool', 'postgresql://example/db', True), 'open', 'setup FakeSaver', 'setup FakeStore']

    await memory.init_memory()   # a second call does nothing
    assert memory.get_store() is store and len(events) == 4
    await memory.close_memory()
    assert events[-1] == 'close'


async def test_lazy_getters_warn_when_database_url_is_set(monkeypatch, caplog):
    monkeypatch.setenv('DATABASE_URL', 'postgresql://example/db')
    with caplog.at_level('WARNING', logger='agent.memory'):
        memory.get_store()
        memory.get_checkpointer()
    assert sum('before init_memory()' in r.message for r in caplog.records) == 2


async def test_store_embeds_the_text_field(store):
    await store.aput(memory.knowledge_ns(CO), 'k1', {'text': 'Falcon relaunch plan', 'other': 'zzz'})
    await store.aput(memory.knowledge_ns(CO), 'k2', {'text': 'Tax filing deadlines'})
    hits = await store.asearch(memory.knowledge_ns(CO), query='falcon relaunch', limit=2)
    assert hits[0].key == 'k1' and hits[0].score > 0.8
    assert memory.knowledge_ns(CO) == (CO, 'knowledge') and memory.lessons_ns(CO) == (CO, 'lessons')
    assert memory.decisions_ns(CO) == (CO, 'decisions')


def test_hashing_embedder_is_deterministic_and_normalized():
    emb = memory.HashingEmbeddings(64)
    a, b = emb.embed_query('Fix BMS webhook'), emb.embed_documents(['fix bms webhook'])[0]
    assert a == b and len(a) == 64 and abs(sum(v * v for v in a) - 1) < 1e-9
    assert emb.embed_query('') == [0.0] * 64


# ── Read tools ────────────────────────────────────────────────────────────────

async def call(tool_name, store=None, **args):
    tool = next(t for t in tools.READ_TOOLS if t.name == tool_name)
    if store is not None:
        args['store'] = store
    return json.loads(await tool.ainvoke(args))


def test_read_tools_are_exported_in_order():
    assert [t.name for t in tools.READ_TOOLS] == [
        'lookup_company_knowledge', 'search_past_decisions', 'search_open_tasks', 'search_roster',
        'get_member_workload', 'resolve_deadline', 'verify_quote',
    ]


@pytest.mark.parametrize('tool', tools.READ_TOOLS, ids=lambda t: t.name)
def test_llm_visible_schema_hides_injected_arguments(tool):
    visible = set(tool.tool_call_schema.model_json_schema()['properties'])
    assert visible and not visible & {'company_id', 'state', 'store', 'transcript', 'roster', 'meeting_date'}
    # ...while the full input schema still has them, so ToolNode can inject them
    assert set(tool.get_input_schema().model_json_schema()['properties']) > visible


async def test_knowledge_exact_alias_semantic_and_missing(store):
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(
        kind='acronym', term='BMS', aliases=['Building Mgmt'], meaning='Building management system'), source='manual')
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='project', term='Project Falcon', meaning='mobile relaunch'))
    await actions.save_lesson(store, CO, Lesson(text='Zebra tasks always go to Priya', kind='ownership'),
                              source_meeting_id='m1', created_by='pm')
    await actions.save_knowledge(store, OTHER_CO, KnowledgeEntryIn(kind='acronym', term='ZED', meaning='other company only'))

    out = await call('lookup_company_knowledge', store, terms=['b.m.s', 'Building Mgmt', 'falcon project', 'zebra tasks', 'ZED'],
                     company_id=CO)
    assert out['b.m.s']['match'] == 'exact' and out['b.m.s']['entries'] == [
        {'term': 'BMS', 'kind': 'acronym', 'meaning': 'Building management system', 'source': 'manual'}]
    assert out['Building Mgmt']['match'] == 'exact' and out['Building Mgmt']['entries'][0]['term'] == 'BMS'
    assert out['falcon project']['match'] == 'semantic' and out['falcon project']['entries'][0]['term'] == 'Project Falcon'
    assert out['zebra tasks'] == {'found': False, 'match': None, 'entries': [],
                                  'lessons': [{'text': 'Zebra tasks always go to Priya'}]}
    assert out['ZED']['found'] is False   # another company's knowledge is never visible


async def test_an_acronym_is_only_matched_exactly_so_psr_never_borrows_the_meaning_of_bms(store):
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='acronym', term='BMS', meaning='Battery Management System'), source='manual')
    out = await call('lookup_company_knowledge', store, terms=['PSR', 'BMS', 'battery management'], company_id=CO)
    assert out['PSR']['found'] is False and out['PSR']['entries'] == []     # unknown: the agent can ask for it to be added
    assert out['BMS']['match'] == 'exact'
    assert out['battery management']['match'] == 'semantic'                  # a phrase may still match by meaning



async def test_knowledge_treats_a_missing_score_as_a_match():
    class NoScoreStore:
        async def aget(self, ns, key):
            return None

        async def asearch(self, ns, *, query, limit):
            from langgraph.store.base import SearchItem
            now = datetime.now(timezone.utc)
            if ns[1] == 'knowledge':
                return [SearchItem(ns, 'k', {'term': 'K', 'kind': 'other', 'meaning': 'm', 'text': 'K: m'}, now, now, None)]
            return []

    out = await call('lookup_company_knowledge', NoScoreStore(), terms=['anything'], company_id=CO)
    assert out['anything']['found'] and out['anything']['match'] == 'semantic'


async def test_past_decisions(store):
    await actions.save_decisions_to_memory(store, CO, 'm1', 'Pricing sync', '2026-09-30T10:00:00',
                                           [{'title': 'Adopt usage pricing', 'description': 'Move to usage based pricing', 'type': 'decision'},
                                            {'title': 'Churn risk', 'description': 'Large client may leave', 'type': 'risk'}])
    out = await call('search_past_decisions', store, query='usage based pricing', company_id=CO, limit=1)
    assert len(out) == 1 and out[0]['type'] == 'decision' and out[0]['meeting_title'] == 'Pricing sync'
    assert out[0]['text'] == 'Adopt usage pricing: Move to usage based pricing' and out[0]['score'] > 0.5
    assert await call('search_past_decisions', store, query='usage pricing', company_id=OTHER_CO) == []


def seed_tasks(fake):
    base = {'companyId': CO, 'meeting_id': 'm1', 'status': 'pending', 'validated': 'approved', 'assigned_to': 'anika rao', 'owner_uid': 'u1'}
    fake.data.update({
        'tasks/t1': {**base, 'title': 'Fix BMS webhook retries', 'deadline': '2026-01-01', 'deadline_date': (TODAY - timedelta(days=3)).isoformat(), 'progress': 40},
        'tasks/t2': {**base, 'title': 'Fix BMS webhook timeouts', 'status': 'done'},
        'tasks/t3': {**base, 'title': 'BMS webhook fix again', 'validated': 'rejected'},
        'tasks/t4': {**base, 'title': 'Fix BMS webhook retries', 'companyId': OTHER_CO},
        'tasks/t5': {**base, 'title': 'Plan the offsite', 'owner_uid': 'u2', 'deadline_date': (TODAY + timedelta(days=9)).isoformat()},
        'tasks/t6': {**base, 'title': 'Write the Q3 report', 'owner_uid': 'u1', 'deadline': 'next sprint'},
    })


async def test_search_open_tasks_excludes_done_rejected_and_other_companies(fake_db):
    seed_tasks(fake_db)
    out = await call('search_open_tasks', queries=['BMS webhook fix', 'plan offsite', 'unrelated gardening'], company_id=CO)
    assert [t['task_id'] for t in out['BMS webhook fix']] == ['t1']
    hit = out['BMS webhook fix'][0]
    assert hit['title'] == 'Fix BMS webhook retries' and hit['owner_uid'] == 'u1' and hit['progress'] == 40 and hit['score'] >= 0.5
    assert [t['task_id'] for t in out['plan offsite']] == ['t5']
    assert out['unrelated gardening'] == []

    mine = await call('search_open_tasks', queries=['Plan the offsite'], owner_uid='u1', company_id=CO)
    assert mine['Plan the offsite'] == []


ROSTER = [
    {'uid': 'u1', 'name': 'Priya Sharma', 'role': 'pm', 'jobTitle': 'Head of Product'},
    {'uid': 'u2', 'name': 'Rahul Verma', 'role': 'employee'},
    {'uid': 'u3', 'name': 'Rahul Gupta', 'role': 'employee'},
]


async def test_search_roster_matches_and_suggests_candidates():
    out = await call('search_roster', names=['priya', 'Rahul', 'Rahil Sen', 'Zed'], roster=ROSTER)
    assert out['priya'] == {'match': {'uid': 'u1', 'name': 'Priya Sharma', 'role': 'pm', 'jobTitle': 'Head of Product'}, 'candidates': []}
    assert out['Rahul']['match'] is None and {c['uid'] for c in out['Rahul']['candidates']} == {'u2', 'u3'}
    assert {c['uid'] for c in out['Rahil Sen']['candidates']} == {'u2', 'u3'}
    assert out['Zed'] == {'match': None, 'candidates': []}


async def test_member_workload(fake_db):
    seed_tasks(fake_db)
    out = await call('get_member_workload', uids=['u1', 'u2', 'u9'], company_id=CO)
    assert out['u1'] == {'open': 2, 'overdue': 1, 'titles': ['Fix BMS webhook retries', 'Write the Q3 report']}
    assert out['u2'] == {'open': 1, 'overdue': 0, 'titles': ['Plan the offsite']}
    assert out['u9'] == {'open': 0, 'overdue': 0, 'titles': []}


async def test_resolve_deadline_is_relative_to_the_meeting_date():
    out = await call('resolve_deadline', texts=['by Friday', 'end of month', 'not specified'], meeting_date='2026-09-30T10:00:00+00:00')
    assert out == {'by Friday': '2026-10-02', 'end of month': '2026-09-30', 'not specified': None}


async def test_verify_quote_checks_the_transcript():
    transcript = 'Priya: I will send the revised pricing page to Rahul by Friday. Rahul: sounds good.'
    out = await call('verify_quote', quotes=['send the revised pricing page to Rahul by Friday', 'we should buy a new office'],
                     transcript=transcript)
    assert out == {'send the revised pricing page to Rahul by Friday': True, 'we should buy a new office': False}


async def test_tool_failures_become_tool_exceptions(fake_db, store, monkeypatch):
    with pytest.raises(ToolException, match='company id'):
        await call('search_open_tasks', queries=['x'], company_id='')
    with pytest.raises(ToolException, match='meeting date'):
        await call('resolve_deadline', texts=['friday'], meeting_date='not a date')

    class Broken:
        def collection(self, name):
            raise RuntimeError('firestore is down')
    monkeypatch.setattr(tools, 'db', Broken())
    with pytest.raises(ToolException, match='firestore is down'):
        await call('get_member_workload', uids=['u1'], company_id=CO)

    class BrokenStore:
        async def aget(self, *a):
            raise RuntimeError('store is down')
    with pytest.raises(ToolException, match='store is down'):
        await call('lookup_company_knowledge', BrokenStore(), terms=['x'], company_id=CO)


@pytest.mark.parametrize('args', [{'terms': []}, {'terms': ['t'] * 11}, {'terms': ['x' * 121]}])
async def test_tool_inputs_are_bounded(store, args):
    with pytest.raises(ValidationError):
        await call('lookup_company_knowledge', store, company_id=CO, **args)


class GraphState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    company_id: str
    meeting_date: str
    transcript: str
    roster: list[dict]


async def test_toolnode_injects_state_and_store_and_returns_tool_errors_to_the_model(store, fake_db):
    seed_tasks(fake_db)
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='acronym', term='BMS', meaning='Building management system'))
    graph = StateGraph(GraphState)
    graph.add_node('tools', ToolNode(tools.READ_TOOLS, handle_tool_errors=True))
    graph.add_edge(START, 'tools')
    graph.add_edge('tools', END)
    app = graph.compile(store=store)

    calls = [
        {'name': 'lookup_company_knowledge', 'args': {'terms': ['BMS']}, 'id': 'c1', 'type': 'tool_call'},
        {'name': 'search_roster', 'args': {'names': ['Priya']}, 'id': 'c2', 'type': 'tool_call'},
        {'name': 'verify_quote', 'args': {'quotes': ['revised pricing page']}, 'id': 'c3', 'type': 'tool_call'},
        {'name': 'resolve_deadline', 'args': {'texts': ['today']}, 'id': 'c4', 'type': 'tool_call'},
        {'name': 'search_open_tasks', 'args': {'queries': ['BMS webhook fix']}, 'id': 'c5', 'type': 'tool_call'},
        {'name': 'get_member_workload', 'args': {'uids': ['u1']}, 'id': 'c6', 'type': 'tool_call'},
        {'name': 'search_past_decisions', 'args': {'query': 'pricing'}, 'id': 'c7', 'type': 'tool_call'},
    ]
    state = {'messages': [AIMessage(content='', tool_calls=calls)], 'company_id': CO, 'meeting_date': '2026-09-30T10:00:00+00:00',
             'transcript': 'we need the revised pricing page soon', 'roster': ROSTER}
    out = {m.tool_call_id: m for m in (await app.ainvoke(state))['messages'] if m.type == 'tool'}
    assert all(m.status == 'success' for m in out.values())
    assert json.loads(out['c1'].content)['BMS']['match'] == 'exact'
    assert json.loads(out['c2'].content)['Priya']['match']['uid'] == 'u1'
    assert json.loads(out['c3'].content) == {'revised pricing page': True}
    assert json.loads(out['c4'].content) == {'today': '2026-09-30'}
    assert [t['task_id'] for t in json.loads(out['c5'].content)['BMS webhook fix']] == ['t1']
    assert json.loads(out['c6'].content)['u1']['open'] == 2
    assert json.loads(out['c7'].content) == []

    bad = await app.ainvoke({**state, 'company_id': '', 'messages': [AIMessage(content='', tool_calls=[calls[4]])]})
    error = bad['messages'][-1]
    assert error.status == 'error' and 'company id' in error.content


# ── Write actions ─────────────────────────────────────────────────────────────

MEETING = {'teamManagerId': 'mgrA', 'title': 'Sprint sync'}


def test_create_task_writes_the_approved_task(fake_db):
    task_id = actions.create_task(company_id=CO, meeting=MEETING, meeting_id='m1', approved_by='Olivia', action={
        'title': ' Ship pricing page ', 'description': 'Redesign and ship it', 'owner_name': 'Anika Rao', 'owner_uid': 'u1',
        'deadline_text': 'by Friday', 'deadline_date': '2026-10-02', 'confidence': 85, 'confidence_breakdown': {'clarity': 25},
        'needs_review': False, 'review_reason': '', 'evidence_quote': 'ship the pricing page by Friday', 'speaker': 'Priya',
    })
    from agent.deterministic import task_doc_id
    assert task_id == task_doc_id('m1', 'Ship pricing page')
    t = fake_db.data[f'tasks/{task_id}']
    assert t['title'] == 'Ship pricing page' and t['assigned_to'] == 'anika rao' and t['owner_uid'] == 'u1'
    assert (t['deadline'], t['deadline_text'], t['deadline_date']) == ('2026-10-02', 'by Friday', '2026-10-02')
    assert t['confidence'] == 85.0 and t['confidence_breakdown'] == {'clarity': 25} and t['needs_review'] is False
    assert (t['status'], t['acceptance'], t['source']) == ('pending', 'pending', 'ai')
    assert (t['validated'], t['validatedBy']) == ('approved', 'Olivia') and t['validatedAt'] and t['createdAt']
    assert (t['companyId'], t['teamManagerId'], t['meeting_id']) == (CO, 'mgrA', 'm1')
    assert (t['followup_days'], t['escalate_to'], t['escalated_to']) == (None, None, None)
    assert t['evidence_quote'] == 'ship the pricing page by Friday' and t['speaker'] == 'Priya'


def test_create_task_without_a_deadline_or_owner_keeps_the_assemble_defaults(fake_db):
    task_id = actions.create_task(company_id=CO, meeting=MEETING, meeting_id='m1', approved_by='Olivia', action={'title': 'Do a thing'})
    t = fake_db.data[f'tasks/{task_id}']
    assert (t['assigned_to'], t['owner_uid'], t['deadline'], t['deadline_date']) == ('unassigned', None, 'not specified', None)


def test_replaying_create_task_leaves_the_task_as_it_is(fake_db):
    """A retry or resume replays execute: the task it made the first time must not be reset."""
    action = {'title': 'Ship pricing page', 'owner_name': 'Anika Rao', 'owner_uid': 'u1'}
    task_id = actions.create_task(company_id=CO, meeting=MEETING, meeting_id='m1', approved_by='Olivia', action=action)
    fake_db.data[f'tasks/{task_id}'].update(acceptance='accepted', status='done', progress=100)
    assert actions.create_task(company_id=CO, meeting=MEETING, meeting_id='m1', approved_by='Olivia', action=action) == task_id
    t = fake_db.data[f'tasks/{task_id}']
    assert (t['acceptance'], t['status'], t['progress']) == ('accepted', 'done', 100)


def test_replaying_update_task_does_not_log_the_mention_twice(fake_db):
    seed_tasks(fake_db)
    fake_db.data['users/u2'] = {'name': 'Rahul Verma', 'companyId': CO}
    args = dict(company_id=CO, task_id='t1', meeting_id='m2', meeting_title='Sync', by='AI', note='deadline moved',
                changes={'deadline_date': '2026-11-01', 'owner_uid': 'u2'})
    actions.update_task(**args)
    fake_db.data['tasks/t1']['acceptance'] = 'accepted'   # the new owner accepted before the replay
    before = len(fake_db.data['tasks/t1']['updates'])
    actions.update_task(**args)
    t = fake_db.data['tasks/t1']
    assert len(t['updates']) == before and t['acceptance'] == 'accepted'


def test_update_task_rejects_another_companys_task(fake_db):
    seed_tasks(fake_db)
    for task_id in ('t4', 'missing'):
        with pytest.raises(ValueError):
            actions.update_task(company_id=CO, task_id=task_id, meeting_id='m2', meeting_title='Sync', changes={}, note='n', by='AI')
    assert 'updates' not in fake_db.data['tasks/t4']


def test_update_task_applies_changes_logs_the_mention_and_resets_acceptance_on_a_new_owner(fake_db):
    seed_tasks(fake_db)
    fake_db.data['users/u2'] = {'name': 'Rahul Verma', 'companyId': CO}
    fake_db.data['tasks/t1'].update(acceptance='accepted', updates=[{'note': f'n{i}'} for i in range(25)])
    actions.update_task(company_id=CO, task_id='t1', meeting_id='m2', meeting_title='Sync', by='AI approved by Olivia', note='deadline moved',
                        changes={'deadline_date': '2026-11-01', 'deadline': '2026-11-01', 'owner_uid': 'u2', 'assigned_to': 'rahul verma',
                                 'status': 'done', 'companyId': 'hacked'})
    t = fake_db.data['tasks/t1']
    assert (t['deadline_date'], t['owner_uid'], t['assigned_to'], t['acceptance']) == ('2026-11-01', 'u2', 'rahul verma', 'pending')
    assert t['status'] == 'pending' and t['companyId'] == CO   # only whitelisted fields change
    assert len(t['updates']) == 20
    last = t['updates'][-1]
    assert last['note'] == "Mentioned again in 'Sync': deadline moved" and last['progress'] == 40 and last['by'] == 'AI approved by Olivia' and last['at']


def test_update_task_owner_change_mirrors_the_reassign_route(fake_db):
    seed_tasks(fake_db)
    fake_db.data['users/u1'] = {'name': 'Priya Sharma', 'companyId': CO}
    fake_db.data['users/u2'] = {'name': 'Rahul Verma', 'companyId': CO}
    fake_db.data['meetings/m1'] = {'companyId': CO, 'memberUids': ['u1']}   # the task's own meeting
    fake_db.data['meetings/m2'] = {'companyId': CO, 'memberUids': ['u1']}   # the meeting that mentioned it again
    fake_db.data['tasks/t1'].update(acceptance='declined', declineReason='too busy')
    actions.update_task(company_id=CO, task_id='t1', meeting_id='m2', meeting_title='Sync', changes={'owner_uid': 'u2'}, note='moved', by='AI')
    t = fake_db.data['tasks/t1']
    assert (t['owner_uid'], t['assigned_to'], t['acceptance']) == ('u2', 'rahul verma', 'pending')   # name looked up from users/u2
    assert 'declineReason' not in t
    assert fake_db.data['meetings/m1']['memberUids'] == ['u1', 'u2']
    assert fake_db.data['meetings/m2']['memberUids'] == ['u1', 'u2']

    # A meeting that doesn't exist doesn't break the update
    actions.update_task(company_id=CO, task_id='t1', meeting_id='gone', meeting_title='Sync',
                        changes={'owner_uid': 'u1', 'assigned_to': ' Priya Sharma '}, note='back', by='AI')
    assert fake_db.data['tasks/t1']['assigned_to'] == 'priya sharma'


def test_update_task_owner_must_be_a_member_of_the_company(fake_db):
    seed_tasks(fake_db)
    fake_db.data['users/ghost_co'] = {'name': 'Outsider', 'companyId': OTHER_CO}
    for uid in ('nobody', 'ghost_co'):
        with pytest.raises(ValueError, match='not a member'):
            actions.update_task(company_id=CO, task_id='t1', meeting_id='m1', meeting_title='Sync',
                                changes={'owner_uid': uid, 'assigned_to': 'someone'}, note='x', by='AI')
    assert fake_db.data['tasks/t1']['owner_uid'] == 'u1' and 'updates' not in fake_db.data['tasks/t1']


def test_update_task_unassigning_resets_acceptance_and_clears_the_decline(fake_db):
    seed_tasks(fake_db)
    fake_db.data['tasks/t1'].update(acceptance='declined', declineReason='too busy')
    actions.update_task(company_id=CO, task_id='t1', meeting_id='m1', meeting_title='Sync', changes={'owner_uid': ''}, note='nobody', by='AI')
    t = fake_db.data['tasks/t1']
    assert (t['owner_uid'], t['assigned_to'], t['acceptance']) == (None, 'unassigned', 'pending') and 'declineReason' not in t


def test_update_task_keeps_acceptance_when_the_owner_is_unchanged(fake_db):
    seed_tasks(fake_db)
    fake_db.data['tasks/t1']['acceptance'] = 'accepted'
    actions.update_task(company_id=CO, task_id='t1', meeting_id='m2', meeting_title='Sync', changes={'owner_uid': 'u1'}, note='again', by='AI')
    assert fake_db.data['tasks/t1']['acceptance'] == 'accepted'


async def test_save_lesson_skips_near_duplicates(store):
    first = await actions.save_lesson(store, CO, Lesson(text='Billing tasks go to Rahul Verma', kind='ownership', keywords=['billing']),
                                      source_meeting_id='m1', created_by='Olivia')
    assert first and first['text'] == 'Billing tasks go to Rahul Verma' and len(first['key']) == 12
    dup = await actions.save_lesson(store, CO, Lesson(text='Billing tasks go to Rahul Verma.', kind='ownership'), source_meeting_id='m2', created_by='x')
    assert dup is None
    other = await actions.save_lesson(store, CO, Lesson(text='Deadlines said as "next week" mean Friday', kind='deadline'),
                                      source_meeting_id='m2', created_by='x')
    assert other and len(await store.asearch(memory.lessons_ns(CO), query='tasks', limit=10)) == 2
    assert await actions.save_lesson(store, OTHER_CO, Lesson(text='Billing tasks go to Rahul Verma', kind='ownership'),
                                     source_meeting_id='m3', created_by='x')   # lessons are per company


async def test_save_knowledge_with_aliases_and_delete(store):
    ns = memory.knowledge_ns(CO)
    saved = await actions.save_knowledge(store, CO, KnowledgeEntryIn(
        kind='acronym', term='B.M.S', aliases=['Building Mgmt', 'bms', ' '], meaning='Building management system'))
    assert saved['key'] == 'bms' and saved['text'] == 'B.M.S: Building management system' and saved['source'] == 'manual'
    assert (await store.aget(ns, 'bms')).value['aliases'] == ['Building Mgmt', 'bms', ' ']
    alias = await store.aget(ns, 'building mgmt')
    assert alias.value == {'alias_of': 'bms', 'text': 'Building Mgmt'}

    # An alias never overwrites a real entry
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='client', term='Acme', aliases=['BMS'], meaning='A client'))
    assert (await store.aget(ns, 'bms')).value['term'] == 'B.M.S'

    assert await actions.delete_knowledge(store, CO, 'bms') is True
    assert await store.aget(ns, 'bms') is None and await store.aget(ns, 'building mgmt') is None
    assert await store.aget(ns, 'acme') is not None
    assert await actions.delete_knowledge(store, CO, 'bms') is False
    assert await actions.delete_knowledge(store, CO, 'nope') is False


async def test_resaving_knowledge_drops_aliases_that_no_longer_apply(store):
    ns = memory.knowledge_ns(CO)
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='acronym', term='BMS', aliases=['Old Name', 'Keeper'], meaning='v1'))
    await actions.save_knowledge(store, CO, KnowledgeEntryIn(kind='acronym', term='BMS', aliases=['Keeper', 'New Name'], meaning='v2'))
    assert await store.aget(ns, 'old name') is None
    assert (await store.aget(ns, 'keeper')).value['alias_of'] == 'bms' and (await store.aget(ns, 'new name')).value['alias_of'] == 'bms'
    assert (await store.aget(ns, 'bms')).value['meaning'] == 'v2'


async def test_search_open_tasks_is_limited_to_the_meetings_team_but_keeps_legacy_tasks(fake_db):
    fake_db.data.update({
        'tasks/tA': {'title': 'Fix BMS webhook retries', 'companyId': CO, 'status': 'pending', 'teamManagerId': 'mgrA'},
        'tasks/tB': {'title': 'Fix BMS webhook retries soon', 'companyId': CO, 'status': 'pending', 'teamManagerId': 'mgrB'},
        'tasks/tLegacy': {'title': 'Fix BMS webhook retries now', 'companyId': CO, 'status': 'pending'},
    })
    team = await call('search_open_tasks', queries=['Fix BMS webhook retries'], company_id=CO, team_manager_id='mgrA')
    assert sorted(t['task_id'] for t in team['Fix BMS webhook retries']) == ['tA', 'tLegacy']
    owner = await call('search_open_tasks', queries=['Fix BMS webhook retries'], company_id=CO, team_manager_id=None)
    assert {'tA', 'tB', 'tLegacy'} <= {t['task_id'] for t in owner['Fix BMS webhook retries']}


class _FakeEmbedder:
    def __init__(self, name, error=None):
        self.name, self.error, self.calls = name, error, 0

    def embed_query(self, text):
        self.calls += 1
        if self.error:
            raise self.error
        return [1.0, 0.0]

    def embed_documents(self, texts):
        return [self.embed_query(t) for t in texts]


def _quota():
    return RuntimeError("429 RESOURCE_EXHAUSTED: quota")


def test_embeddings_move_to_the_next_key_on_a_quota_error_and_remember_the_working_one(caplog):
    made = {}
    errors = {"k1": _quota(), "k2": None}

    def make(key):
        made[key] = _FakeEmbedder(key, errors[key])
        return made[key]

    emb = memory.FailoverEmbeddings(["k1", "k2"], make=make)
    assert emb.embed_query("hello") == [1.0, 0.0]
    assert made["k1"].calls == 1 and made["k2"].calls == 1
    assert emb.embed_documents(["a", "b"]) == [[1.0, 0.0], [1.0, 0.0]]
    assert made["k1"].calls == 1                                  # the key that worked is tried first now


def test_embeddings_fall_back_to_the_hashing_embedder_when_every_key_is_out_of_quota(caplog):
    emb = memory.FailoverEmbeddings(["k1", "k2"], make=lambda k: _FakeEmbedder(k, _quota()))
    vec = emb.embed_query("BMS webhook")
    assert len(vec) == memory.EMBEDDING_DIMS and any(vec)
    assert "Every Gemini key hit its quota" in caplog.text


def test_a_non_quota_embedding_error_is_retried_once_then_raised_never_hashed(caplog):
    broken = _FakeEmbedder("k1", ValueError("boom https://ghp_x@github.com"))
    emb = memory.FailoverEmbeddings(["k1", "k2"], make=lambda k: broken if k == "k1" else _FakeEmbedder(k))
    with pytest.raises(ValueError):
        emb.embed_documents(["a"])
    assert broken.calls == 2                                        # tried, retried once, then gave up (no hashing vector, no other key)
    assert "ghp_x" not in caplog.text and "key #0" in caplog.text


def test_a_non_quota_error_that_clears_on_the_retry_returns_the_real_vector():
    class Flaky(_FakeEmbedder):
        def embed_query(self, text):
            self.calls += 1
            if self.calls == 1:
                raise ConnectionError("network blip")
            return [1.0, 0.0]

    flaky = Flaky("k1")
    assert memory.FailoverEmbeddings(["k1"], make=lambda k: flaky).embed_query("x") == [1.0, 0.0] and flaky.calls == 2


class _Sequenced(_FakeEmbedder):
    def __init__(self, name, errors):
        super().__init__(name)
        self.errors = list(errors)

    def embed_query(self, text):
        self.calls += 1
        if self.errors:
            err = self.errors.pop(0)
            if err:
                raise err
        return [1.0, 0.0]


def test_a_quota_error_on_the_retry_moves_on_to_the_next_key_and_a_second_non_quota_error_raises(caplog):
    first = _Sequenced("k1", [ConnectionError("blip https://ghp_x@github.com"), _quota()])
    second = _Sequenced("k2", [])
    emb = memory.FailoverEmbeddings(["k1", "k2"], make=lambda k: first if k == "k1" else second)
    assert emb.embed_query("x") == [1.0, 0.0]
    assert first.calls == 2 and second.calls == 1 and "ghp_x" not in caplog.text

    again = _Sequenced("k1", [ConnectionError("blip"), ValueError("still broken")])
    emb = memory.FailoverEmbeddings(["k1", "k2"], make=lambda k: again if k == "k1" else _Sequenced("k2", []))
    with pytest.raises(ValueError):
        emb.embed_query("x")
    assert again.calls == 2

    # a quota error on the retry of the last key still ends in the hashing fallback only after every key is out of quota
    both = [_Sequenced("k1", [ConnectionError("blip"), _quota()]), _Sequenced("k2", [_quota()])]
    emb = memory.FailoverEmbeddings(["k1", "k2"], make=lambda k: both[0] if k == "k1" else both[1])
    assert len(emb.embed_query("x")) == memory.EMBEDDING_DIMS


def test_get_embeddings_uses_the_whole_key_pool(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEYS", "k1,k2")
    monkeypatch.setattr(memory, "_gemini_embeddings", lambda key: _FakeEmbedder(key))
    emb = memory.get_embeddings()
    assert isinstance(emb, memory.FailoverEmbeddings) and len(emb._embedders) == 2
