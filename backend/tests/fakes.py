"""A scripted chat model for testing the agent graph without Gemini.

Responses are consumed in order from `script`. Each is an AIMessage (plain chat or tool calls), a Pydantic
instance (what `with_structured_output` returns), a `ParseFailure`, or an Exception instance (raised).
"""
import json
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import RunnableLambda
from langchain_core.tools import BaseTool
from pydantic import BaseModel

USAGE = {"input_tokens": 100, "output_tokens": 20, "total_tokens": 120}


class ParseFailure:
    """A structured-output call whose answer could not be parsed. Like Gemini's json_schema mode, the raw
    message then carries the JSON text in `content` and no tool calls."""
    def __init__(self, error: str = "bad output", content: str = "not json"):
        self.error, self.content = error, content


def tool_call(name: str, args: dict, call_id: str | None = None) -> dict:
    return {"name": name, "args": args, "id": call_id or f"call_{name}", "type": "tool_call"}


def ai_calls(*calls: dict) -> AIMessage:
    return AIMessage(content="", tool_calls=list(calls))


class ScriptedChatModel(BaseChatModel):
    script: Any                      # shared list of responses, consumed from the front
    calls: Any                       # shared log: one dict per call
    bound_tools: list[str] = []
    tool_choice: Any = None
    tier: str = "main"

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def _next(self) -> Any:
        if not self.script:
            raise AssertionError(f"The {self.tier} script is exhausted: the graph made one model call too many")
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def _log(self, kind: str, messages: list[BaseMessage], **extra) -> None:
        self.calls.append({"kind": kind, "tier": self.tier, "tools": list(self.bound_tools), "tool_choice": self.tool_choice, "messages": list(messages), **extra})

    @staticmethod
    def _with_usage(message: AIMessage) -> AIMessage:
        return message if message.usage_metadata else message.model_copy(update={"usage_metadata": dict(USAGE)})

    def bind_tools(self, tools, **kwargs):
        names = [t.name if isinstance(t, BaseTool) else getattr(t, "__name__", str(t)) for t in tools]
        return self.model_copy(update={"bound_tools": names, "tool_choice": kwargs.get("tool_choice")})

    def with_structured_output(self, schema, *, include_raw: bool = False, **kwargs):
        async def call(messages, config=None):
            self._log("structured", messages, schema=schema.__name__)
            item = self._next()
            if isinstance(item, ParseFailure):
                raw, parsed, error = self._with_usage(AIMessage(content=item.content)), None, ValueError(item.error)
            else:
                assert isinstance(item, BaseModel), f"structured output needs a Pydantic instance, got {item!r}"
                raw, parsed, error = self._with_usage(AIMessage(content="")), item, None
            return {"raw": raw, "parsed": parsed, "parsing_error": error} if include_raw else parsed

        return RunnableLambda(call)

    def _response(self) -> AIMessage:
        item = self._next()
        assert isinstance(item, AIMessage), f"chat call needs an AIMessage, got {item!r}"
        return self._with_usage(item)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs) -> ChatResult:
        self._log("chat", messages)
        return ChatResult(generations=[ChatGeneration(message=self._response())])

    async def _astream(self, messages, stop=None, run_manager=None, **kwargs):
        self._log("chat", messages)
        message = self._response()
        words = (message.content if isinstance(message.content, str) else "").split(" ")
        for i, word in enumerate(words if len(words) > 1 else [message.content]):
            piece = AIMessageChunk(content=word + (" " if i < len(words) - 1 else ""))
            yield ChatGenerationChunk(message=piece)
        yield ChatGenerationChunk(message=AIMessageChunk(
            content="", usage_metadata=message.usage_metadata,
            tool_call_chunks=[{"name": tc["name"], "args": json.dumps(tc["args"]), "id": tc["id"], "index": i}
                              for i, tc in enumerate(message.tool_calls)]))


class ScriptSet:
    """One scripted model per tier, created once so every call site shares the script and the call log."""
    def __init__(self):
        self.calls: list[dict] = []
        self.main = ScriptedChatModel(script=[], calls=self.calls, tier="main")
        self.cheap = ScriptedChatModel(script=[], calls=self.calls, tier="cheap")

    def factory(self, model_name: str, tier: str, temperature: float, key_index: int) -> ScriptedChatModel:
        return self.main if tier == "main" else self.cheap

    def calls_for(self, tier: str, kind: str | None = None) -> list[dict]:
        return [c for c in self.calls if c["tier"] == tier and (kind is None or c["kind"] == kind)]
