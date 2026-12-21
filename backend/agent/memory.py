"""LangGraph memory: a checkpointer (short-term, per run) and a store (long-term, per company).

With DATABASE_URL both live in Postgres (the store embeds each value's "text" field with pgvector).
Without it they are in-memory, which is what local development and the tests use.
"""
import hashlib
import logging
import math
import os
import re
from contextlib import AsyncExitStack

from langchain_core.embeddings import Embeddings
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.store.base import BaseStore
from langgraph.store.memory import InMemoryStore

from agent.llm import api_keys, describe_exc, is_quota_error

log = logging.getLogger(__name__)

EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
EMBEDDING_DIMS = int(os.getenv("EMBEDDING_DIMS", "768"))

_checkpointer: BaseCheckpointSaver | None = None
_store: BaseStore | None = None
_stack: AsyncExitStack | None = None
_initialized = False   # set only by init_memory, so lazily created in-memory singletons never count
_warned_no_key = False
_fallbacks = 0         # texts embedded by the local stand-in because every Gemini key was out of quota


def knowledge_ns(company_id: str) -> tuple[str, str]:
    return (company_id, "knowledge")


def lessons_ns(company_id: str) -> tuple[str, str]:
    return (company_id, "lessons")


def decisions_ns(company_id: str) -> tuple[str, str]:
    return (company_id, "decisions")


def documents_ns(company_id: str) -> tuple[str, str]:
    """Chunks of the company's uploaded documents (agent/documents.py)."""
    return (company_id, "documents")


def task_vectors_ns(company_id: str) -> tuple[str, str]:
    """The cached embedding of each open task, so a search by meaning does not embed it again (agent/tools.py)."""
    return (company_id, "task_vectors")


def fallback_count() -> int:
    """Grows each time the local stand-in embedder was used instead of Gemini. A caller that must not keep such a
    vector compares it before and after."""
    return _fallbacks


async def put_texts(store: BaseStore, ops: list, size: int = 100) -> None:
    """Save many values in few embedding requests (at most `size` per batch). Equal texts go in separate batches:
    the in-memory store raises when one batch holds the same text twice."""
    while ops:
        batch, rest, seen = [], [], set()
        for op in ops:
            text = op.value["text"]
            (rest if text in seen or len(batch) == size else batch).append(op)
            seen.add(text)
        await store.abatch(batch)
        ops = rest


class HashingEmbeddings(Embeddings):
    """Deterministic local embedder: a bag of hashed words, normalized. Needs no key or network,
    and gives texts that share words a high cosine similarity."""

    def __init__(self, dims: int = EMBEDDING_DIMS):
        self.dims = dims

    def embed_query(self, text: str) -> list[float]:
        vec = [0.0] * self.dims
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dims] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        return [v / norm for v in vec] if norm else vec

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self.embed_query(t) for t in texts]


def _gemini_embeddings(key: str) -> Embeddings:
    from langchain_google_genai import GoogleGenerativeAIEmbeddings
    return GoogleGenerativeAIEmbeddings(model=EMBEDDING_MODEL, api_key=key, output_dimensionality=EMBEDDING_DIMS)


class FailoverEmbeddings(Embeddings):
    """Gemini embeddings over the whole key pool. A quota or rate error moves on to the next key (the one that worked
    is tried first next time). Only when every key is out of quota is the text embedded with the local hashing embedder
    (and a warning logged), so quota trouble does not break `guard` and knowledge writes. Any other error (a network
    failure, say) is tried once more on the same key (a quota error on that retry moves on to the next key), then raised: a hashing vector written into a store of Gemini
    vectors would silently poison its searches."""

    def __init__(self, keys: list[str], make=None):
        make = make or _gemini_embeddings   # looked up now, so tests can replace it
        self._embedders = [make(k) for k in keys]
        self._start = 0
        self._fallback = HashingEmbeddings()

    def _call(self, method: str, arg):
        n = len(self._embedders)
        for step in range(n):
            index = (self._start + step) % n
            try:
                out = getattr(self._embedders[index], method)(arg)
            except Exception as exc:
                if is_quota_error(exc):
                    log.warning("Embedding key #%d hit its quota; trying the next key", index)
                    continue
                log.warning("Embedding with key #%d failed (%s); trying once more", index, describe_exc(exc)[:300])
                try:
                    out = getattr(self._embedders[index], method)(arg)
                except Exception as again:
                    if is_quota_error(again):
                        log.warning("Embedding key #%d hit its quota on the retry; trying the next key", index)
                        continue
                    log.error("Embedding with key #%d failed again: %s", index, describe_exc(again)[:300])
                    raise
            self._start = index
            return out
        log.warning("Every Gemini key hit its quota for embeddings: using the local hashing embedder")
        global _fallbacks
        _fallbacks += 1
        return getattr(self._fallback, method)(arg)

    def embed_query(self, text: str) -> list[float]:
        return self._call("embed_query", text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._call("embed_documents", texts)


def get_embeddings() -> Embeddings:
    """Gemini embeddings over every configured key (failing over on quota errors), or the local hashing embedder when there is none."""
    global _warned_no_key
    keys = api_keys()
    if keys:
        return FailoverEmbeddings(keys)
    if not _warned_no_key:
        if os.getenv("DATABASE_URL"):
            log.warning("No Gemini API key configured: Postgres memory is using the local hashing embedder. "
                        "Vectors stored now are meaningless once a key is added; re-embed or clear them then.")
        else:
            log.warning("No Gemini API key configured: using the local hashing embedder for agent memory")
        _warned_no_key = True
    return HashingEmbeddings()


def _index_config() -> dict:
    # Every value this project stores has a "text" field; that is what gets embedded
    return {"dims": EMBEDDING_DIMS, "embed": get_embeddings(), "fields": ["text"]}


async def init_memory() -> None:
    """Create the checkpointer and store once, at app startup. Replaces any in-memory instances that
    were created lazily before startup. Calling it again does nothing."""
    global _checkpointer, _store, _stack, _initialized
    if _initialized:
        return
    url = os.getenv("DATABASE_URL")
    if not url:
        _checkpointer, _store, _initialized = InMemorySaver(), InMemoryStore(index=_index_config()), True
        return

    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
    from langgraph.store.postgres.aio import AsyncPostgresStore
    from psycopg.rows import dict_row
    from psycopg_pool import AsyncConnectionPool

    stack = AsyncExitStack()
    try:
        # One pool for both; autocommit/prepare_threshold/dict_row are what the saver and store require
        pool = AsyncConnectionPool(
            url, min_size=1, max_size=int(os.getenv("DB_POOL_MAX", "10")), open=False,
            # Neon suspends an idle database and drops its connections: test a connection before handing it out, retire
            # idle ones early, and keep live ones alive, so the first request after a quiet period does not fail
            check=AsyncConnectionPool.check_connection, max_idle=240, max_lifetime=1800,
            kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row,
                    "keepalives": 1, "keepalives_idle": 30, "keepalives_interval": 10, "keepalives_count": 3},
        )
        await pool.open()
        stack.push_async_callback(pool.close)
        saver, store = AsyncPostgresSaver(pool), AsyncPostgresStore(pool, index=_index_config())
        await saver.setup()
        await store.setup()
    except BaseException:
        await stack.aclose()
        raise
    _checkpointer, _store, _stack, _initialized = saver, store, stack, True


async def close_memory() -> None:
    """Release the Postgres pool (app shutdown) and drop the singletons."""
    global _stack
    stack, _stack = _stack, None
    if stack:
        await stack.aclose()
    reset_memory_for_tests()


def _warn_lazy(what: str) -> None:
    if os.getenv("DATABASE_URL"):
        log.warning("%s was requested before init_memory(): using in-memory state although DATABASE_URL is set", what)


def get_checkpointer() -> BaseCheckpointSaver:
    global _checkpointer
    if _checkpointer is None:
        _warn_lazy("The checkpointer")
        _checkpointer = InMemorySaver()
    return _checkpointer


def get_store() -> BaseStore:
    global _store
    if _store is None:
        _warn_lazy("The store")
        _store = InMemoryStore(index=_index_config())
    return _store


def reset_memory_for_tests() -> None:
    global _checkpointer, _store, _initialized
    _checkpointer = _store = None
    _initialized = False
