"""Gemini key pool and model routing.

`get_runnable` returns one runnable per call site that tries each API key in turn. A key that hits
a quota error (429 / RESOURCE_EXHAUSTED) is parked for KEY_COOLDOWN_SECONDS and the next key is used;
when every key is parked or fails, `QuotaExhausted` is raised (but see below). Keys are only ever referred to by index.

When every key is out of quota on the main model, the call goes to the cheap model, which has its own quota; the parked
keys keep later calls there until their cooldown ends. `QuotaExhausted` is raised only when the cheap model is out too.

Every async call is bounded by LLM_TIMEOUT_SECONDS. An overloaded main model (503, 504 or a timeout) gets one more
key, then the call goes to the cheap model, and later calls skip the main one for OVERLOAD_COOLDOWN_SECONDS. If the
cheap model is overloaded on every key too, `ModelOverloaded` is raised.
"""
import asyncio
import logging
import os
import re
import time
from contextvars import ContextVar
from typing import Any, Callable, Literal

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage
from langchain_core.runnables import Runnable, RunnableLambda

log = logging.getLogger(__name__)

Tier = Literal["main", "cheap"]
DEFAULT_MODELS = {"main": "gemini-3.6-flash", "cheap": "gemini-3.1-flash-lite"}
MODEL_ENV = {"main": "LLM_MODEL", "cheap": "LLM_MODEL_CHEAP"}
KEY_COOLDOWN_SECONDS = float(os.getenv("KEY_COOLDOWN_SECONDS", "60"))

# (key_index, model) -> time.monotonic() at which the key may be used again
_cooldowns: dict[tuple[int, str], float] = {}
# main model -> time.monotonic() until which it is considered overloaded
_overloaded: dict[str, float] = {}
# Telemetry: see start_key_tracking()
_key_tracker: ContextVar[list | None] = ContextVar("key_tracker", default=None)
# Test hook: (model_name, tier, temperature, key_index) -> chat model, plus how many fake keys to simulate
_factory: Callable[[str, str, float, int], BaseChatModel] | None = None
_factory_keys = 1


class QuotaExhausted(Exception):
    """Every Gemini key is cooling down or failed with a quota error."""


class ModelOverloaded(Exception):
    """The model did not answer (503 / 504 / timeout) on the keys tried."""


class _KeyOverloadError(Exception):
    """One key got an overload error; the cause says which."""


class _KeyQuotaError(QuotaExhausted):
    """One key hit its quota. If it escapes the fallback chain, no key was left to try."""


def set_model_factory(factory: Callable[[str, str, float, int], BaseChatModel] | None, n_keys: int = 1) -> None:
    """Test hook: build models with `factory(model_name, tier, temperature, key_index)` instead of Gemini,
    treating each of `n_keys` indexes as one API key. `None` restores the real thing."""
    global _factory, _factory_keys
    _factory, _factory_keys = factory, n_keys
    _cooldowns.clear()
    _overloaded.clear()


def _timeout_seconds() -> float:
    return float(os.getenv("LLM_TIMEOUT_SECONDS") or 45)


def _api_keys() -> list[str]:
    raw = os.getenv("GEMINI_API_KEYS") or os.getenv("GEMINI_API_KEY") or ""
    return [k.strip() for k in raw.split(",") if k.strip()]


# URL credentials are an `@` in the authority, before the first `/`, `?` or `#` after the scheme (`https://token@host`,
# `postgres://user:p@ss/word@db`); a path like `https://medium.com/@user/post` or a query like `?email=a@b.com` is not one.
# The second form catches a password that contains `/`, `?` or `#` (`postgres://user:pa/ss@db`, `https://user:p#ss@host`), but not a
# port (`host:8080/@x`).
_URL_CREDENTIALS = r"\b\w+://(?:[^/\s?#]*@|[^/\s?#@:]+:(?!\d+(?:[/?#\s]|$))(?:[^/\s@]*/\S*?@|[^/\s@?#]*[?#][^/\s@]*@))\S+"
_SECRET_PATTERN = re.compile(rf"AIza[0-9A-Za-z_\-]{{20,}}|{_URL_CREDENTIALS}|Bearer\s+\S+|(?i:key|token|password|secret)=\S+")


def scrub_secrets(text: str) -> str:
    """`text` with the configured API keys, Google-style keys, bearer tokens, `key=...` pairs and URLs that carry
    credentials replaced, so it is safe to log or show."""
    for key in _api_keys():
        text = text.replace(key, "[key]")
    return _SECRET_PATTERN.sub("[hidden]", text)


def describe_exc(exc: BaseException) -> str:
    """`ExceptionType: message` with secrets removed: what to log instead of a raw exception or traceback."""
    return scrub_secrets(f"{type(exc).__name__}: {exc}")


def api_keys() -> list[str]:
    """The configured Gemini API keys, in order."""
    return _api_keys()


def first_api_key() -> str | None:
    keys = _api_keys()
    return keys[0] if keys else None


def model_name(tier: Tier) -> str:
    name = os.getenv(MODEL_ENV[tier]) or DEFAULT_MODELS[tier]
    return name.strip().removeprefix("gemini/")   # the old LiteLLM-style ids


def is_quota_error(exc: BaseException) -> bool:
    """True for HTTP 429 / RESOURCE_EXHAUSTED, from google-genai, langchain-google-genai or their cause chain."""
    from google.genai.errors import APIError
    from langchain_core.exceptions import ModelRateLimitError

    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, ModelRateLimitError):
            return True
        if isinstance(exc, APIError) and (exc.code == 429 or exc.status == "RESOURCE_EXHAUSTED"):
            return True
        if re.search(r"\b429\b|RESOURCE_EXHAUSTED", str(exc)):
            return True
        exc = exc.__cause__
    return False


def is_overload_error(exc: BaseException) -> bool:
    """True for HTTP 503 / 504, UNAVAILABLE, DEADLINE_EXCEEDED or a timeout, anywhere in the cause chain."""
    import httpx
    from google.genai.errors import APIError
    from langchain_core.exceptions import ModelTimeoutError

    seen = set()
    while exc is not None and id(exc) not in seen:
        seen.add(id(exc))
        if isinstance(exc, (TimeoutError, httpx.TimeoutException, ModelTimeoutError)):
            return True
        if isinstance(exc, APIError) and (exc.code in (503, 504) or exc.status in ("UNAVAILABLE", "DEADLINE_EXCEEDED")):
            return True
        if re.search(r"\b50[34]\b|\bUNAVAILABLE\b|DEADLINE_EXCEEDED", str(exc)):
            return True
        exc = exc.__cause__
    return False


def served_model_of(output: Any) -> str | None:
    """The model that actually answered (it differs from the requested tier's after a fallback)."""
    if isinstance(output, dict):
        output = output.get("raw")
    return getattr(output, "response_metadata", {}).get("pool_model") if isinstance(output, AIMessage) else None


def key_index_of(output: Any) -> int | None:
    """Which key (by index) served this model output, as recorded in its response metadata."""
    if isinstance(output, dict):
        output = output.get("raw")
    return getattr(output, "response_metadata", {}).get("key_index") if isinstance(output, AIMessage) else None


def start_key_tracking() -> list:
    """Call before invoking a runnable; afterwards `holder[0]` is the index of the key that served the
    last call, even when the output carries no metadata (e.g. `with_structured_output` without `include_raw`).
    A mutable holder is used because context-var writes made inside runnables don't propagate back to the caller."""
    holder: list = [None]
    _key_tracker.set(holder)
    return holder


def _tag(output: Any, index: int, model: str) -> None:
    holder = _key_tracker.get()
    if holder is not None:
        holder[0] = index
    message = output.get("raw") if isinstance(output, dict) else output
    if isinstance(message, AIMessage):
        message.response_metadata["key_index"] = index
        message.response_metadata["pool_model"] = model


def _is_cooling(index: int, model: str) -> bool:
    return _cooldowns.get((index, model), 0.0) > time.monotonic()


def _per_key(index: int, model: str, runnable: Runnable) -> Runnable:
    """Wrap one key's runnable: bound its time, tag its output with the key index, and turn quota and overload
    errors into _KeyQuotaError / _KeyOverloadError."""
    def park(exc: Exception):
        _cooldowns[(index, model)] = time.monotonic() + KEY_COOLDOWN_SECONDS
        log.warning("Gemini key #%d hit its quota on %s; cooling down for %ss", index, model, KEY_COOLDOWN_SECONDS)
        raise _KeyQuotaError(f"Gemini key #{index} quota exhausted") from exc

    def classify(exc: Exception):
        if is_quota_error(exc):
            park(exc)
        if is_overload_error(exc):
            raise _KeyOverloadError(f"Gemini key #{index}: {model} is overloaded") from exc

    def call(value, config):
        try:
            out = runnable.invoke(value, config)
        except Exception as exc:
            classify(exc)
            raise
        _tag(out, index, model)
        return out

    async def acall(value, config):
        try:
            out = await asyncio.wait_for(runnable.ainvoke(value, config), _timeout_seconds())
        except Exception as exc:
            classify(exc)
            raise
        _tag(out, index, model)
        return out

    return RunnableLambda(call, afunc=acall, name=f"gemini_key_{index}")


def _build_models(tier: Tier, temperature: float) -> tuple[str, list[BaseChatModel]]:
    name = model_name(tier)
    if _factory is not None:
        return name, [_factory(name, tier, temperature, i) for i in range(_factory_keys)]
    from langchain_google_genai import ChatGoogleGenerativeAI

    # max_retries=1 means a single attempt, so a 429 moves on to the next key at once.
    # `timeout` covers sync calls too; the API rejects deadlines under 10s.
    return name, [ChatGoogleGenerativeAI(model=name, api_key=key, temperature=temperature, max_retries=1,
                                         timeout=max(10.0, _timeout_seconds()))
                  for key in _api_keys()]


class _Pool:
    """One model over every configured key."""

    def __init__(self, tier: Tier, build: Callable[[BaseChatModel], Runnable] | None, temperature: float):
        self.name, models = _build_models(tier, temperature)
        self.runnables = [_per_key(i, self.name, build(m) if build else m) for i, m in enumerate(models)]

    def order(self) -> list[Runnable]:
        n = len(self.runnables)
        if all(_is_cooling(i, self.name) for i in range(n)):
            raise QuotaExhausted(f"All {n} Gemini key(s) are cooling down on {self.name}")
        # Keys that aren't cooling down first, in their configured order
        return [self.runnables[i] for i in sorted(range(n), key=lambda i: _is_cooling(i, self.name))]

    def failure(self, overload: BaseException | None, quota: BaseException | None) -> tuple[Exception, BaseException]:
        if overload is not None:
            return ModelOverloaded(f"{self.name} is overloaded or not responding"), overload.__cause__
        return QuotaExhausted(f"All {len(self.runnables)} Gemini key(s) hit their quota on {self.name}"), quota

    def invoke(self, value, config, max_overloads: int | None = None):
        overload, quota, overloads = None, None, 0
        for runnable in self.order():
            try:
                return runnable.invoke(value, config)
            except _KeyQuotaError as exc:
                quota = exc
            except _KeyOverloadError as exc:
                overload, overloads = exc, overloads + 1
                if overloads == max_overloads:
                    break
        error, cause = self.failure(overload, quota)
        raise error from cause

    async def ainvoke(self, value, config, max_overloads: int | None = None):
        overload, quota, overloads = None, None, 0
        for runnable in self.order():
            try:
                return await runnable.ainvoke(value, config)
            except _KeyQuotaError as exc:
                quota = exc
            except _KeyOverloadError as exc:
                overload, overloads = exc, overloads + 1
                if overloads == max_overloads:
                    break
        error, cause = self.failure(overload, quota)
        raise error from cause


def get_runnable(tier: Tier, build: Callable[[BaseChatModel], Runnable] | None = None, *,
                 temperature: float = 0.2) -> Runnable:
    """A runnable over every configured key. `build` is applied to each key's model, e.g.
    `lambda m: m.bind_tools(tools)` or `lambda m: m.with_structured_output(Model, include_raw=True)`."""
    pool = _Pool(tier, build, temperature)
    if not pool.runnables:
        def no_key(_value):
            raise RuntimeError("No Gemini API key configured. Set GEMINI_API_KEYS (comma-separated) or GEMINI_API_KEY.")
        return RunnableLambda(no_key, name="gemini_no_key")

    fallback = model_name("cheap") if tier == "main" and model_name("cheap") != pool.name else None

    def skip_main() -> bool:
        return fallback is not None and _overloaded.get(pool.name, 0.0) > time.monotonic()

    def fall_back(exc: ModelOverloaded) -> None:
        seconds = float(os.getenv("OVERLOAD_COOLDOWN_SECONDS") or 120)
        _overloaded[pool.name] = time.monotonic() + seconds
        log.warning("Gemini %s is overloaded (%s); using %s for %ss", pool.name,
                    describe_exc(exc.__cause__)[:200], fallback, seconds)

    def out_of_quota() -> None:
        log.warning("Every Gemini key is out of quota on %s; using %s", pool.name, fallback)

    def cheap() -> _Pool:
        return _Pool("cheap", build, temperature)

    # On the main tier an overload gets one more key before the cheap model; otherwise every key is tried
    limit = 2 if fallback else None

    def call(value, config):
        if not skip_main():
            try:
                return pool.invoke(value, config, limit)
            except ModelOverloaded as exc:
                if not fallback:
                    raise
                fall_back(exc)
            except QuotaExhausted:
                if not fallback:
                    raise
                out_of_quota()
        return cheap().invoke(value, config)

    async def acall(value, config):
        if not skip_main():
            try:
                return await pool.ainvoke(value, config, limit)
            except ModelOverloaded as exc:
                if not fallback:
                    raise
                fall_back(exc)
            except QuotaExhausted:
                if not fallback:
                    raise
                out_of_quota()
        return await cheap().ainvoke(value, config)

    return RunnableLambda(call, afunc=acall, name=f"gemini_{tier}")
