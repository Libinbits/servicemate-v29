"""Shared pytest fixtures (owner A).

Every test gets its own seeded SQLite DB and log folder (autouse), fake LLM mode on, and
CFG restored afterwards. `scripted_llm` replaces the LLM with a fixed list of answers so
agent tests do not depend on the canned answers in llm/fake.py.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from servicemate.config import CFG
from servicemate.core import state_store
from servicemate.core.models import LLMResponse, Session, ToolCall
from servicemate.db import seed
from servicemate.llm import client
from servicemate.obs import logger


@pytest.fixture(autouse=True)
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Seed a temp DB, send logs to a temp folder, turn fake mode on. Returns the temp dir."""
    saved = copy.deepcopy(CFG)
    CFG["app"]["db_path"] = str(tmp_path / "test.db")
    CFG["app"]["log_dir"] = str(tmp_path / "logs")
    CFG["app"]["fake"] = True
    seed.reset()
    logger.set_turn(0)
    yield tmp_path
    CFG.clear()
    CFG.update(saved)


@pytest.fixture
def session() -> Session:
    """Return a new session for C001 (Asha, Bruno) on 2026-12-01 at 10:00."""
    return Session(id=state_store.new_session_id(), customer_id="C001", customer_name="Asha",
                   date="2026-12-01", now="2026-12-01T10:00", exp="test")


@pytest.fixture
def state(session: Session):
    """Return a fresh, saved SessionState for the `session` fixture."""
    return state_store.load_or_create(session.customer_id, session)


def parse_answer(*intents: dict, missing: list[str] | None = None) -> str:
    """Return the JSON text a parse call would return for these intents."""
    return json.dumps({"intents": list(intents), "missing": missing or []})


@pytest.fixture
def scripted_llm(monkeypatch: pytest.MonkeyPatch):
    """Replace llm.client.chat with fixed answers per kind.

    Usage: llm = scripted_llm(parse=[parse_answer({...})], agent=[ToolCall(...), "text"])
    Agent items: ToolCall -> tool call, str -> final text. Parse items: JSON text.
    A kind with no script falls back to the real (stub/fake) client.
    `llm.calls` records (kind, [tool names offered]) for every scripted call.
    """
    real_chat = client.chat

    def install(**scripts: list):
        queues = {kind: list(items) for kind, items in scripts.items()}

        def chat(messages, *, kind, session, tools=None):
            if kind not in queues:
                return real_chat(messages, kind=kind, session=session, tools=tools)
            if not queues[kind]:
                raise AssertionError(f"scripted_llm: no {kind} answer left")
            item = queues[kind].pop(0)
            chat.calls.append((kind, [t["function"]["name"] for t in tools or []]))
            logger.llm(session, kind, "scripted", "scripted", 1, 1, 0)
            if isinstance(item, ToolCall):
                return LLMResponse("", item, 1, 1, 0)
            return LLMResponse(item, None, 1, 1, 0)

        chat.calls = []
        chat.queues = queues
        monkeypatch.setattr(client, "chat", chat)
        return chat

    return install


@pytest.fixture
def read_log(app: Path):
    """Return a function that reads every JSON line written to the test log folder."""
    def read() -> list[dict]:
        lines = []
        for f in sorted((app / "logs").glob("*.jsonl")):
            lines += [json.loads(line) for line in f.read_text().splitlines() if line]
        return lines
    return read
