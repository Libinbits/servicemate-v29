# STUB — owner: C — replace with the real implementation
"""Customer message -> Parsed. Stub: one LLM call, json.loads, no validation."""
from __future__ import annotations

import json

from servicemate.core.models import Intent, Parsed, Session, SessionState
from servicemate.llm import client
from servicemate.memory import budget


def parse(text: str, state: SessionState, session: Session) -> Parsed:
    """Return the Parsed intents, missing details and fallback question for `text`."""
    messages = budget.build("parse", state, session, text)
    resp = client.chat(messages, kind="parse", session=session)
    d = json.loads(resp.text)
    return Parsed(intents=[Intent(**i) for i in d.get("intents", [])],
                  missing=d.get("missing", []),
                  fallback_question=d.get("fallback_question"))
