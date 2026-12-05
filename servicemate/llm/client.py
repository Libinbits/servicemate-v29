# STUB — owner: C — replace with the real implementation
"""LLM client. Stub: always answers from llm/fake.py and logs the call."""
from __future__ import annotations

import time

from servicemate.config import CFG
from servicemate.core.models import LLMResponse, Session
from servicemate.llm import fake
from servicemate.obs import logger


def chat(messages: list[dict], *, kind: str, session: Session,
         tools: list[dict] | None = None) -> LLMResponse:
    """Return the model's reply: text or one tool call (never executed here), tokens, latency."""
    t0 = time.perf_counter()
    resp = fake.respond(messages, kind=kind, tools=tools)
    resp.latency_ms = int((time.perf_counter() - t0) * 1000)
    prompt = CFG["prompts"].get(kind, kind)
    logger.llm(session, kind, prompt, "fake", resp.prompt_tokens, resp.completion_tokens,
               resp.latency_ms)
    return resp
