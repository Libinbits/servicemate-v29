"""OpenAI-compatible LLM client."""
from __future__ import annotations

import json
import os
import time
from typing import Any

from servicemate.config import CFG
from servicemate.core.models import LLMResponse, Session, ToolCall
from servicemate.llm import fake
from servicemate.obs import logger

_DEFAULT_PROMPTS = {
    "repair": "repair.md",
    "extract": "memory_extract.md",
    "summary": "summarize.md",
}


def _prompt_name(kind: str) -> str:
    """Return the configured prompt label for a call kind."""
    configured = CFG.get("prompts", {}).get(kind)
    if configured:
        return str(configured)
    return _DEFAULT_PROMPTS.get(kind, f"{kind}.md")


def _encoding(model: str):
    """Return a tiktoken encoding suitable for counting this model's text."""
    import tiktoken

    try:
        return tiktoken.encoding_for_model(model)
    except KeyError:
        return tiktoken.get_encoding("cl100k_base")


def _message_text(value: Any) -> str:
    """Convert message content to stable text for fallback token estimation."""
    if isinstance(value, str):
        return value
    if value is None:
        return ""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _estimate_tokens(messages: list[dict], model: str, completion: str = "") -> tuple[int, int]:
    """Estimate input and output tokens with tiktoken when usage is unavailable."""
    encoding = _encoding(model)
    text = "\n".join(
        f"{message.get('role', '')} {_message_text(message.get('content'))} "
        f"{_message_text(message.get('tool_calls'))}"
        for message in messages
    )
    return len(encoding.encode(text)), len(encoding.encode(completion))


def _tool_call(message: Any) -> ToolCall | None:
    """Convert the first provider tool call into the shared ToolCall contract."""
    calls = getattr(message, "tool_calls", None) or []
    if not calls:
        return None
    call = calls[0]
    function = call.function
    try:
        args = json.loads(function.arguments or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"LLM returned invalid JSON arguments for tool {function.name}") from exc
    if not isinstance(args, dict):
        raise ValueError(f"LLM returned non-object arguments for tool {function.name}")
    return ToolCall(name=function.name, args=args, call_id=call.id or "")


def _log_estimated_usage(session: Session, kind: str, model: str) -> None:
    """Mark tokenizer-derived usage in the structured recovery log."""
    logger.event(session, "recovery", stage="token_estimate", kind=kind,
                 model=model, est=True)


def chat(messages: list[dict], *, kind: str, session: Session,
         tools: list[dict] | None = None) -> LLMResponse:
    """Return text or one tool call with usage and latency; never execute the tool."""
    if kind not in CFG["generation"]:
        raise ValueError(f"unknown LLM call kind: {kind}")
    prompt = _prompt_name(kind)
    if CFG.get("app", {}).get("fake", False):
        started = time.perf_counter()
        response = fake.respond(messages, kind=kind, tools=tools)
        response.latency_ms = int((time.perf_counter() - started) * 1000)
        logger.llm(session, kind, prompt, "fake", response.prompt_tokens,
                   response.completion_tokens, response.latency_ms)
        return response

    from openai import APIError, OpenAI

    model_config = CFG["models"].get(session.model)
    if model_config is None:
        raise ValueError(f"unknown model configured for session: {session.model}")
    generation = CFG["generation"][kind]
    api_key_env = model_config["api_key_env"]
    api_key = os.environ.get(api_key_env)
    if not api_key:
        raise RuntimeError(f"environment variable {api_key_env} is required for model {session.model}")

    client = OpenAI(base_url=model_config["base_url"], api_key=api_key, max_retries=0)
    request: dict[str, Any] = {
        "model": model_config["model"],
        "messages": messages,
        "temperature": generation["temperature"],
        "max_tokens": generation["max_tokens"],
    }
    if generation.get("json", False):
        request["response_format"] = {"type": "json_object"}
    if tools is not None:
        request["tools"] = tools

    for attempt in range(2):
        started = time.perf_counter()
        try:
            response = client.chat.completions.create(**request)
        except APIError:
            elapsed = int((time.perf_counter() - started) * 1000)
            in_tokens, _ = _estimate_tokens(messages, model_config["model"])
            logger.llm(session, kind, prompt, model_config["model"], in_tokens, 0, elapsed)
            _log_estimated_usage(session, kind, model_config["model"])
            if attempt == 1:
                raise
            continue

        elapsed = int((time.perf_counter() - started) * 1000)
        choice = response.choices[0].message
        text = choice.content or ""
        tool_call = _tool_call(choice)
        usage = response.usage
        if usage is None or usage.prompt_tokens is None or usage.completion_tokens is None:
            completion_text = text
            if tool_call is not None:
                completion_text += json.dumps(tool_call.args, ensure_ascii=False)
            prompt_tokens, completion_tokens = _estimate_tokens(
                messages, model_config["model"], completion_text
            )
            estimated = True
        else:
            prompt_tokens = usage.prompt_tokens
            completion_tokens = usage.completion_tokens
            estimated = False
        logger.llm(session, kind, prompt, model_config["model"], prompt_tokens,
                   completion_tokens, elapsed)
        if estimated:
            _log_estimated_usage(session, kind, model_config["model"])
        return LLMResponse(text=text, tool_call=tool_call, prompt_tokens=prompt_tokens,
                           completion_tokens=completion_tokens, latency_ms=elapsed)

    raise RuntimeError("LLM request retry loop exited unexpectedly")
