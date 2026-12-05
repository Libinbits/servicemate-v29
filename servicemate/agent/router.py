"""Pure-code routing of a Parsed message. No LLM call, no side effects."""
from __future__ import annotations

from servicemate.config import CFG
from servicemate.core.models import Parsed

MEMORY_INTENTS = {"save_preference", "update_preference", "forget", "recall_memory"}
READ_ONLY_INTENTS = {"faq", "view_bookings", "check_slots"}


def route(parsed: Parsed) -> str:
    """Return "refuse" | "memory" | "workflow" | "react" for these intents.

    Out-of-scope intents are ignored when the message also has an in-scope ask.
    """
    types = [i.type for i in parsed.intents]
    in_scope = [t for t in types if t != "out_of_scope"]
    if not in_scope:
        return "refuse"
    if all(t in MEMORY_INTENTS for t in in_scope):
        return "memory"
    if len(in_scope) == 1 and in_scope[0] in READ_ONLY_INTENTS and CFG["agent"]["fast_path"]:
        return "workflow"
    return "react"
