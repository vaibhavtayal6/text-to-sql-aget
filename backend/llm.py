"""The LLM adapter: the ONLY file that knows about Gemini or Ollama.

The agent loop (agent.py) talks to a tiny interface:

    session = new_session(system_prompt, tool_specs)
    turn = session.send("question ...")        # -> Turn(text, calls, tokens)
    turn = session.send([ToolResult, ...])     # results of the calls it asked for
    turn = session.send([..., "note"], allow_tools=False)   # force a text answer

Why an adapter?
    * The loop stays readable: no SDK types, no Content/Part plumbing.
    * Tests replace the LLM with a scripted fake (test_agent.py), so the loop's
      logic is tested offline, deterministically and for free.
    * Switching provider means writing one new Session class. OpenAICompatSession
      (below) is exactly that: the same loop runs on a LOCAL model via Ollama.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol

from config import settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolCall:
    id: str | None          # Gemini 3 pairs each response with its call by id
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    payload: dict[str, Any]


@dataclass(frozen=True)
class Turn:
    """One model reply: EITHER tool calls (keep looping) OR final text (stop)."""
    text: str
    calls: list[ToolCall] = field(default_factory=list)
    tokens: int = 0


class LLMError(RuntimeError):
    """The model API failed after retries (quota, auth, outage)."""


Message = str | list[ToolResult | str]   # text, or tool results (+ optional text notes)


class Session(Protocol):
    def send(self, message: Message, allow_tools: bool = True) -> Turn: ...


SessionFactory = Callable[[str, list[dict[str, Any]]], Session]


class GeminiSession:
    """One conversation with Gemini. Holds the full message history, because
    the API is stateless: every call re-sends everything so far."""

    def __init__(self, client, models: list[str], system_prompt: str, tool_specs: list[dict[str, Any]]):
        from google.genai import types

        self._types, self._client = types, client
        self._models = list(models)  # first = preferred; the rest are fallbacks
        self.model: str | None = None  # the model that actually answered (pinned after first reply)
        self._history: list = []
        self._config = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(name=s["name"], description=s["description"],
                                          parameters_json_schema=s["parameters"]) for s in tool_specs])],
            # The SDK can run Python functions for you ("automatic function calling").
            # We DISABLE it: our loop must see every call to guard it, count it and stop it.
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

    def send(self, message: Message, allow_tools: bool = True) -> Turn:
        types = self._types
        parts = [types.Part.from_text(text=item) if isinstance(item, str) else
                 types.Part.from_function_response(name=item.call.name, response=item.payload, id=item.call.id)
                 for item in ([message] if isinstance(message, str) else message)]
        self._history.append(types.Content(role="user", parts=parts))

        config = self._config
        if not allow_tools:  # mode NONE: the model CANNOT call tools, so it must answer in text
            config = config.model_copy(update={"tool_config": types.ToolConfig(
                function_calling_config=types.FunctionCallingConfig(mode="NONE"))})
        response = self._generate(config)

        usage = response.usage_metadata
        tokens = (usage.total_token_count or 0) if usage else 0
        candidate = response.candidates[0] if response.candidates else None
        if candidate is None or candidate.content is None:
            return Turn(text="", tokens=tokens)  # blocked / empty: the loop decides what to do

        # Append the model's turn VERBATIM. Gemini 3 attaches "thought signatures"
        # to its parts; dropping or rebuilding them breaks multi-step tool use.
        self._history.append(candidate.content)
        content_parts = candidate.content.parts or []
        calls = [ToolCall(p.function_call.id, p.function_call.name, dict(p.function_call.args or {}))
                 for p in content_parts if p.function_call]
        text = "".join(p.text for p in content_parts if p.text and not getattr(p, "thought", False))
        return Turn(text=text, calls=calls, tokens=tokens)

    def _generate(self, config):
        """Call the preferred model; on overload/quota errors fall back to the next.

        Fallback is only allowed BEFORE the first model reply. After that the
        session is pinned: Gemini 3 thought signatures in the history belong to
        the model that produced them, so switching mid-conversation is unsafe.
        """
        from google.genai import errors

        candidates = [self.model] if self.model else self._models
        for i, model in enumerate(candidates):
            started = time.perf_counter()
            try:
                response = self._client.models.generate_content(
                    model=model, contents=self._history, config=config)
                usage = response.usage_metadata
                log.info("%s answered in %.1fs (%s tokens)", model, time.perf_counter() - started,
                         usage.total_token_count if usage else "?")
                self.model = model
                return response
            except errors.APIError as e:  # the SDK already retried transient errors once
                log.warning("%s failed after %.1fs: %s %s", model, time.perf_counter() - started, e.code, e.status)
                if e.code in _FALLBACK_CODES and i + 1 < len(candidates):
                    continue
                raise LLMError(f"Gemini API error ({model}): {e}") from e
            except Exception as e:  # network down, timeout...
                raise LLMError(f"Gemini request failed ({model}): {e}") from e
        raise LLMError("No Gemini model configured.")


_FALLBACK_CODES = {429, 500, 503, 504}  # quota, server error, overloaded, deadline


def gemini_session_factory(models: list[str] | None = None) -> SessionFactory:
    """Create the API client ONCE (connection pooling) and hand out sessions."""
    if not settings.gemini_api_key:
        raise LLMError("GEMINI_API_KEY is not set: copy .env.example to .env and paste your key.")
    from google import genai
    from google.genai import types

    client = genai.Client(
        api_key=settings.gemini_api_key,
        # Fail FAST, then fall back: 2 attempts x 45 s per model. (4 x 90 s made users
        # wait ~5 minutes for an error during an outage - we measured it.)
        http_options=types.HttpOptions(timeout=45_000, retry_options=types.HttpRetryOptions(attempts=2)),
    )
    chain = models or [settings.gemini_model, *settings.gemini_fallback_models]
    return lambda system_prompt, tool_specs: GeminiSession(client, chain, system_prompt, tool_specs)


class OpenAICompatSession:
    """One conversation with any OpenAI-compatible chat API: Ollama, LM Studio,
    llama.cpp server, vLLM. Used for LOCAL mode, where no data leaves the machine.

    Same contract as GeminiSession, different wire format:
      * history is a list of {"role": ..., "content": ...} messages;
      * tool results go back as role="tool" messages carrying the call's id;
      * allow_tools=False -> the tools are simply not sent, so the model must answer in text.
    """

    def __init__(self, base_url: str, model: str, system_prompt: str, tool_specs: list[dict[str, Any]],
                 *, timeout_s: float = 300, post: Callable[..., Any] | None = None):
        import requests

        self.model, self._url, self._timeout = model, f"{base_url}/v1/chat/completions", timeout_s
        self._post = post or requests.post  # injectable: tests pass a fake, no server needed
        self._tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                         "parameters": t["parameters"]}} for t in tool_specs]
        self._history: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]

    def send(self, message: Message, allow_tools: bool = True) -> Turn:
        for item in ([message] if isinstance(message, str) else message):
            if isinstance(item, str):
                self._history.append({"role": "user", "content": item})
            else:
                self._history.append({"role": "tool", "tool_call_id": item.call.id or item.call.name,
                                      "name": item.call.name, "content": json.dumps(item.payload, default=str)})
        body: dict[str, Any] = {"model": self.model, "messages": self._history, "temperature": 0}
        if allow_tools:
            body["tools"] = self._tools

        started = time.perf_counter()
        try:
            response = self._post(self._url, json=body, timeout=self._timeout)
            response.raise_for_status()
            data = response.json()
        except Exception as e:  # server not running, model not pulled, timeout...
            raise LLMError(f"Local model request failed ({self.model} at {self._url}): {e}. "
                           f"Is Ollama running, and did you `ollama pull {self.model}`?") from e
        usage = data.get("usage") or {}
        tokens = int(usage.get("total_tokens") or 0)
        log.info("%s answered in %.1fs (%s tokens)", self.model, time.perf_counter() - started, tokens)

        choices = data.get("choices") or []
        if not choices:
            return Turn(text="", tokens=tokens)
        reply = choices[0].get("message") or {}
        self._history.append({k: v for k, v in reply.items() if k in ("role", "content", "tool_calls")}
                             | {"role": "assistant"})
        calls = []
        for i, c in enumerate(reply.get("tool_calls") or []):
            fn = c.get("function") or {}
            args = fn.get("arguments") or {}
            if isinstance(args, str):  # OpenAI format sends a JSON string; some servers a dict
                try:
                    args = json.loads(args or "{}")
                except json.JSONDecodeError:
                    args = {"_raw": args}  # Toolbox reports BadArguments -> the model retries
            calls.append(ToolCall(c.get("id") or f"call_{i}", fn.get("name", ""), args))
        return Turn(text=reply.get("content") or "", calls=calls, tokens=tokens)


def ollama_session_factory(model: str | None = None) -> SessionFactory:
    model = model or settings.ollama_model
    return lambda system_prompt, tool_specs: OpenAICompatSession(
        settings.ollama_base_url, model, system_prompt, tool_specs)


def session_factory(provider: str | None = None) -> SessionFactory:
    """Pick the LLM backend from config (LLM_PROVIDER) or an explicit override."""
    provider = (provider or settings.llm_provider).lower()
    if provider == "gemini":
        return gemini_session_factory()
    if provider == "ollama":
        return ollama_session_factory()
    raise LLMError(f"Unknown LLM_PROVIDER '{provider}': use 'gemini' or 'ollama'.")
