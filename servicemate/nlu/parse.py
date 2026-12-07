"""Parse customer messages into validated intents with one repair attempt."""
from __future__ import annotations

import json
import re
from datetime import date

from servicemate.config import CFG, path
from servicemate.core.models import Parsed, Session, SessionState
from servicemate.llm import client
from servicemate.memory import budget
from servicemate.nlu.validator import validate
from servicemate.obs import logger

_FEW_SHOT = re.compile(r"<!-- FEW_SHOT -->(.*?)<!-- /FEW_SHOT -->", re.DOTALL)


def _prompt(kind: str, state: SessionState, session: Session) -> str:
    """Load and render a C-owned prompt with current session context."""
    prompt_name = CFG.get("prompts", {}).get(kind, f"{kind}.md")
    prompt_path = path(f"prompts/{prompt_name}")
    text = prompt_path.read_text(encoding="utf-8")
    if kind == "parse":
        if CFG.get("prompts", {}).get("few_shot", True):
            text = _FEW_SHOT.sub(lambda match: match.group(1).strip(), text)
        else:
            text = _FEW_SHOT.sub("", text)
    values = {
        "{session_date}": session.date,
        "{weekday}": date.fromisoformat(session.date).strftime("%A"),
        "{opening_hours}": f"{CFG['rules']['open']}-{CFG['rules']['close']}",
        "{customer_pets}": json.dumps(state.slots.get("pets", []), ensure_ascii=False),
        "{collected_details}": json.dumps(
            {key: value for key, value in state.slots.items() if key != "pets"},
            ensure_ascii=False,
        ),
    }
    for placeholder, value in values.items():
        text = text.replace(placeholder, value)
    return text.strip()


def _messages(kind: str, state: SessionState, session: Session,
              user_content: str) -> list[dict]:
    """Build budgeted messages and attach the selected C prompt."""
    messages = budget.build(kind, state, session, user_content)
    prompt = _prompt(kind, state, session)
    if kind == "repair":
        try:
            repair_context = json.loads(user_content)
        except json.JSONDecodeError:
            repair_context = {}
        for key in ("customer_message", "previous_output", "errors"):
            prompt = prompt.replace(
                "{" + key + "}",
                json.dumps(repair_context.get(key, ""), ensure_ascii=False)
                if key == "errors" else str(repair_context.get(key, "")),
            )
    if messages and messages[0].get("role") == "system":
        existing = messages[0].get("content") or ""
        messages[0]["content"] = f"{prompt}\n\nSession context:\n{existing}"
    else:
        messages.insert(0, {"role": "system", "content": prompt})
    return messages


def _fallback_question() -> str:
    """Return a plain clarification after structured parsing and repair fail."""
    return ("Sorry, I couldn't understand that request. Please rephrase it with the "
            "grooming or booking details you want help with.")


def _valid_json(text: str) -> bool:
    """Return whether text is syntactically valid JSON."""
    try:
        json.loads(text)
    except (TypeError, json.JSONDecodeError):
        return False
    return True


def _repair_content(text: str, raw: str, errors: list[str]) -> str:
    """Serialize repair context without exposing internal exception details."""
    return json.dumps(
        {"customer_message": text, "previous_output": raw, "errors": errors},
        ensure_ascii=False,
    )


def parse(text: str, state: SessionState, session: Session) -> Parsed:
    """Return validated intents, missing details, or a fallback question."""
    messages = _messages("parse", state, session, text)
    response = client.chat(messages, kind="parse", session=session)
    first_json_valid = _valid_json(response.text)
    parsed, errors = validate(response.text, state, session)
    if not errors and parsed is not None:
        logger.event(session, "recovery", stage="ok", valid_json=first_json_valid,
                     repaired=False, fallback=False)
        return parsed

    logger.event(session, "recovery", stage="repair", errors=errors,
                 valid_json=first_json_valid, repaired=False, fallback=False)
    repair_messages = _messages(
        "repair", state, session, _repair_content(text, response.text, errors)
    )
    repaired_response = client.chat(repair_messages, kind="repair", session=session)
    repaired, repair_errors = validate(repaired_response.text, state, session)
    if not repair_errors and repaired is not None:
        logger.event(session, "recovery", stage="repaired", valid_json=first_json_valid,
                     repaired=True, fallback=False)
        return repaired

    logger.event(session, "recovery", stage="fallback", errors=repair_errors,
                 valid_json=first_json_valid, repaired=False, fallback=True)
    return Parsed(intents=[], fallback_question=_fallback_question())
