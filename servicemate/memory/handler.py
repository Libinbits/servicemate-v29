"""Handle memory intents: save, update, forget and recall preferences."""
from __future__ import annotations

import re
from dataclasses import asdict

from servicemate.core.models import Parsed, Pending, Session, SessionState
from servicemate.memory import long_term, privacy


_GROOMERS = ("Anu", "Ravi", "Meera")
_TIME_PREFS = ("morning", "afternoon", "evening")


def handle(parsed: Parsed, state: SessionState, session: Session) -> str:
    """Route parsed memory intents and return a reply for this turn."""
    for intent in parsed.intents:
        if intent.type == "save_preference":
            fact = _fact_from_text(intent.fact)
            if fact is None:
                return "Please tell me which groomer or time preference to remember."
            return _ask_save(state, fact)

        if intent.type == "update_preference":
            fact = _fact_from_text(intent.fact)
            if fact is None:
                return "Please tell me the preference you want to change."
            return _ask_save(state, fact)

        if intent.type == "forget":
            key = _key_from_text(intent.fact)
            if key is None:
                return "Please tell me which preference to forget: groomer or time."
            long_term.forget(session.customer_id, key, state)
            label = "groomer preference" if key == "groomer_pref" else "time preference"
            return f"Done, I've forgotten your {label}."

        if intent.type == "recall_memory":
            return privacy.remember_answer(session.customer_id)

    return "I can save, update, forget or recall your grooming preferences."


def _ask_save(state: SessionState, fact: dict) -> str:
    """Set a save-memory pending action and return a consent question."""
    pending = Pending(
        kind="save_memory",
        facts=[fact],
        summary=_fact_summary(fact),
    )
    state.pending = asdict(pending)
    if fact["key"] == "groomer_pref":
        return f"Shall I remember that you prefer {fact['value']}?"
    if fact["key"] == "time_pref":
        return f"Shall I remember that you prefer {fact['value'].lower()} slots?"
    return f"Shall I remember that preference: {fact['value']}?"


def _fact_summary(fact: dict) -> str:
    """Return one human-readable summary for an extracted fact."""
    if fact["key"] == "groomer_pref":
        return f"prefer {fact['value']}"
    if fact["key"] == "time_pref":
        return f"prefer {fact['value'].lower()} slots"
    return f"{fact['key'].replace('_', ' ')} = {fact['value']}"


def _fact_from_text(text: str | None) -> dict | None:
    """Infer one preference fact from free-text parsed memory intent data."""
    lowered = (text or "").lower()
    if not lowered:
        return None

    for groomer in _GROOMERS:
        if re.search(rf"\b{groomer.lower()}\b", lowered):
            return {"key": "groomer_pref", "value": groomer,
                    "kind": "preference"}

    for time_pref in _TIME_PREFS:
        if re.search(rf"\b{time_pref}\b", lowered):
            return {"key": "time_pref", "value": time_pref.capitalize(),
                    "kind": "preference"}

    parts = [part.strip() for part in re.split(r"[:=]", text or "", maxsplit=1)]
    if len(parts) == 2:
        key = re.sub(r"[^a-z0-9]+", "_", parts[0].lower()).strip("_")
        if key and parts[1]:
            return {"key": key, "value": parts[1].strip(), "kind": "preference"}
    return None


def _key_from_text(text: str | None) -> str | None:
    """Infer the long-term fact key to forget from an intent fact."""
    lowered = (text or "").lower()
    if "groomer" in lowered:
        return "groomer_pref"
    if "morning" in lowered or "afternoon" in lowered or "evening" in lowered:
        return "time_pref"
    if "time" in lowered:
        return "time_pref"

    for groomer in _GROOMERS:
        if re.search(rf"\b{groomer.lower()}\b", lowered):
            return "groomer_pref"
    return None
