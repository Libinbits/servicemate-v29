"""Validate structured NLU output and apply session-aware business checks."""
from __future__ import annotations

import json
from datetime import date, time
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from servicemate.config import CFG
from servicemate.core.models import Intent, IntentType, Parsed, Session, SessionState
from servicemate.nlu import dates
from servicemate.tools import gateway


class _IntentOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    type: IntentType
    pet: str | None = None
    service: str | None = None
    date: str | None = None
    time: str | None = None
    booking_ref: str | None = None
    fact: str | None = None
    query: str | None = None

    @field_validator("service")
    @classmethod
    def valid_service(cls, value: str | None) -> str | None:
        """Normalize and validate a configured grooming service."""
        if value is None:
            return None
        normalized = value.lower().replace(" ", "_").replace("-", "_")
        if normalized not in CFG["rules"]["service_minutes"]:
            raise ValueError("service is not supported")
        return normalized


class _ParsedOutput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    intents: list[_IntentOutput]
    # Ignored: missing details are computed in code (_missing_for). Small models sometimes write
    # objects here ({"intent": "cancel", "field": "pet"}); that must not reject a good parse.
    missing: Any = None
    fallback_question: str | None = None


def _validation_errors(exc: ValidationError) -> list[str]:
    """Convert schema errors into concise prompt-safe messages."""
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"]) or "response"
        messages.append(f"{location}: {error['msg']}")
    return messages


def _pets(state: SessionState, session: Session) -> tuple[list[dict] | None, str | None]:
    """Return cached pets or load them through the data gateway."""
    cached = state.slots.get("pets")
    if isinstance(cached, list):
        return cached, None
    result = gateway.call("get_my_pets", {}, session, state)
    if result.status != "ok" or not isinstance(result.data, list):
        return None, "I could not verify the pet against your account."
    state.slots["pets"] = result.data
    return result.data, None


def _merged_intent(model: _IntentOutput, slots: dict) -> dict:
    """Fill omitted intent fields from previously collected session slots."""
    values = model.model_dump()
    for field in ("pet", "service", "date", "time", "booking_ref"):
        if values[field] is None and slots.get(field) is not None:
            values[field] = slots[field]
    return values


def _missing_for(intent: Intent) -> list[str]:
    """Return required details still absent for an actionable intent."""
    if intent.type == "book":
        return [field for field in ("pet", "service", "date", "time")
                if getattr(intent, field) is None]
    if intent.type == "check_slots":
        return [field for field in ("pet", "service", "date")
                if getattr(intent, field) is None]
    if intent.type == "cancel" and intent.booking_ref is None and intent.date is None:
        return ["booking_ref"]
    return []


def validate(raw: str, state: SessionState,
             session: Session) -> tuple[Parsed | None, list[str]]:
    """Return a validated Parsed result and any repairable errors."""
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        return None, ["response must be valid JSON"]
    try:
        output = _ParsedOutput.model_validate(payload)
    except ValidationError as exc:
        return None, _validation_errors(exc)

    validated: list[Intent] = []
    errors: list[str] = []
    pets: list[dict] | None = None

    for model in output.intents:
        values = _merged_intent(model, state.slots)
        if values["date"] is not None:
            resolved = dates.resolve(str(values["date"]), session.date)
            if resolved is None:
                errors.append("date: could not resolve the requested date")
            else:
                values["date"] = resolved
                if date.fromisoformat(resolved) < date.fromisoformat(session.date):
                    errors.append("date: requested date is before the session date")
        if values["time"] is not None:
            resolved_time = dates.resolve_time(str(values["time"]))
            if resolved_time is None:
                errors.append("time: use a valid time such as 14:00")
            else:
                values["time"] = resolved_time
                opening = time.fromisoformat(CFG["rules"]["open"])
                closing = time.fromisoformat(CFG["rules"]["close"])
                if not opening <= time.fromisoformat(resolved_time) < closing:
                    errors.append("time: requested time is outside opening hours")
                elif (values["date"] == session.now[:10] and
                      time.fromisoformat(resolved_time) < time.fromisoformat(session.now[11:16])):
                    errors.append("time: requested time is before the session time")

        try:
            intent = Intent(**values)
        except TypeError as exc:
            errors.append(f"intent: {exc}")
            continue

        if intent.pet is not None:
            if pets is None:
                pets, pets_error = _pets(state, session)
                if pets_error:
                    errors.append(pets_error)
            if pets is not None:
                matched = next((pet for pet in pets
                                if str(pet.get("name", "")).casefold() ==
                                intent.pet.casefold()), None)
                if matched is None:
                    errors.append("pet: the named pet is not on this account")
                else:
                    intent.pet = matched["name"]

        validated.append(intent)

    missing: list[str] = []
    for intent in validated:
        for field in _missing_for(intent):
            if field not in missing:
                missing.append(field)

    if errors:
        return None, errors
    return Parsed(intents=validated, missing=missing,
                  fallback_question=output.fallback_question), []
