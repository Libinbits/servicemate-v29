"""The only way agent code reaches data (challenge 4: unreliable back-end).

call() = blocked? -> validate args -> ownership -> up to N attempts with injected faults.
Transient failures are retried; business-rule refusals never are. After N failures in a
row the tool is blocked for the session and the caller gets an honest "unavailable".
Writes carry the idem_key saved with the pending action, so a retry after a lost reply
returns the same booking instead of creating a second one.
"""
from __future__ import annotations

import inspect
import random
import re
import time
from datetime import date as _date

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from servicemate.config import CFG
from servicemate.core.models import Result, Session, SessionState
from servicemate.obs import logger
from servicemate.tools import booking, catalog
from servicemate.tools.rules import BusinessRuleError

TOOLS = {
    "get_faq": catalog.get_faq,
    "get_my_pets": catalog.get_my_pets,
    "check_slots": booking.check_slots,
    "get_my_bookings": booking.get_my_bookings,
    "book_grooming": booking.book_grooming,
    "cancel_booking": booking.cancel_booking,
}
WRITE_TOOLS = {"book_grooming", "cancel_booking"}
UNAVAILABLE = "service temporarily unavailable"


class TransientError(Exception):
    """A simulated back-end failure (timeout / 503). Safe to retry."""


# --- argument validation ------------------------------------------------------------------


class _Args(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


def _service(v: str) -> str:
    v = v.lower().replace(" ", "_").replace("-", "_")
    if v not in CFG["rules"]["service_minutes"]:
        raise ValueError(f"service must be one of {', '.join(CFG['rules']['service_minutes'])}")
    return v


def _pet_id(v: str) -> str:
    v = v.upper()
    if not re.fullmatch(r"P\d{3}", v):
        raise ValueError("pet_id looks like P001 (use get_my_pets)")
    return v


class _FaqArgs(_Args):
    query: str = Field(min_length=1)


class _NoArgs(_Args):
    pass


class _CheckSlotsArgs(_Args):
    date: str
    service: str
    pet_id: str
    time: str | None = None

    @field_validator("date")
    @classmethod
    def check_date(cls, v: str) -> str:
        return _date.fromisoformat(v).isoformat()

    @field_validator("time")
    @classmethod
    def check_time(cls, v: str | None) -> str | None:
        if not v:
            return None
        if not re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v):
            raise ValueError("time must be HH:MM, 24-hour")
        return v

    @field_validator("service")
    @classmethod
    def check_service(cls, v: str) -> str:
        return _service(v)

    @field_validator("pet_id")
    @classmethod
    def check_pet(cls, v: str) -> str:
        return _pet_id(v)


class _BookingsArgs(_Args):
    status: str = "upcoming"

    @field_validator("status")
    @classmethod
    def check_status(cls, v: str) -> str:
        if v not in ("upcoming", "all"):
            raise ValueError("status must be 'upcoming' or 'all'")
        return v


class _BookArgs(_Args):
    pet_id: str
    slot_id: str
    service: str

    @field_validator("service")
    @classmethod
    def check_service(cls, v: str) -> str:
        return _service(v)

    @field_validator("pet_id")
    @classmethod
    def check_pet(cls, v: str) -> str:
        return _pet_id(v)


class _CancelArgs(_Args):
    booking_ref: str

    @field_validator("booking_ref")
    @classmethod
    def check_ref(cls, v: str) -> str:
        v = v.upper()
        if not re.fullmatch(r"B\d{4}", v):
            raise ValueError("booking_ref looks like B1234 (use get_my_bookings)")
        return v


ARGS = {"get_faq": _FaqArgs, "get_my_pets": _NoArgs, "check_slots": _CheckSlotsArgs,
        "get_my_bookings": _BookingsArgs, "book_grooming": _BookArgs,
        "cancel_booking": _CancelArgs}


def _validate(tool: str, args: dict) -> dict:
    """Return cleaned args. Raises ValueError with a short, model-readable message."""
    try:
        return ARGS[tool](**(args or {})).model_dump(exclude_none=True)
    except ValidationError as e:
        problems = "; ".join(f"{'.'.join(map(str, err['loc'])) or 'args'}: {err['msg']}"
                             for err in e.errors())
        raise ValueError(f"invalid arguments for {tool}: {problems}") from None


def _ownership_problem(args: dict, customer_id: str) -> str | None:
    """Return a refusal reason if the args name another customer's pet or booking."""
    if "pet_id" in args:
        pet = catalog.get_pet(args["pet_id"])
        if pet is None or pet["customer_id"] != customer_id:
            return "I can't find that pet on your account."
    if "booking_ref" in args and booking.booking_owner(args["booking_ref"]) != customer_id:
        return f"I can't find booking {args['booking_ref']} on your account."
    return None


# --- fault injection ------------------------------------------------------------------------

_rng: random.Random | None = None
_forced: dict[str, int] = {}


def reset_faults() -> None:
    """Forget forced failures and restart the seeded generator (start of a run/case). Returns None."""
    global _rng
    _rng = None
    _forced.clear()


def force_failures(tool: str, fails: int) -> None:
    """Make the next `fails` attempts of `tool` fail, whatever the fault rate. Returns None."""
    _forced[tool] = fails


def _random() -> random.Random:
    global _rng
    if _rng is None:
        _rng = random.Random(CFG["reliability"]["seed"])
    return _rng


def _maybe_fail(tool: str) -> None:
    if _forced.get(tool, 0) > 0:
        _forced[tool] -= 1
        raise TransientError("forced failure (timeout)")
    rate = CFG["reliability"]["fault_rate"]
    if rate and _random().random() < rate:
        raise TransientError("back-end timeout")


# --- the call ------------------------------------------------------------------------------------


def call(tool: str, args: dict, session: Session, state: SessionState,
         idem_key: str | None = None) -> Result:
    """Run one tool for this session's customer. Returns a Result (ok/refused/unavailable/error).

    ok: data set, attempts = attempts used. refused: business rule or ownership (never retried).
    unavailable: tool blocked or failed max_consecutive_failures times. error: unknown tool / bad args.
    """
    if tool in state.blocked_tools:
        logger.event(session, "tool_blocked", tool=tool, skipped=True)
        return Result("unavailable", tool, error=UNAVAILABLE, attempts=0)
    fn = TOOLS.get(tool)
    if fn is None:
        logger.tool(session, tool, 1, "error", error="unknown tool")
        return Result("error", tool, error=f"unknown tool {tool}")
    try:
        clean = _validate(tool, args)
    except ValueError as e:
        logger.tool(session, tool, 1, "error", error=str(e))
        return Result("error", tool, error=str(e))
    if tool in WRITE_TOOLS and not idem_key:
        logger.tool(session, tool, 1, "error", error="write without idem_key")
        return Result("error", tool, error="write tools run only from a confirmed action")
    reason = _ownership_problem(clean, session.customer_id)
    if reason:
        logger.tool(session, tool, 1, "refused", error=reason)
        return Result("refused", tool, error=reason)

    rel = CFG["reliability"]
    max_tries, waits = rel["max_consecutive_failures"], rel["retry_waits_s"]
    injected = {"customer_id": session.customer_id, "idem_key": idem_key, "now": session.now}
    params = inspect.signature(fn).parameters
    kwargs = {**clean, **{k: v for k, v in injected.items() if k in params}}
    for attempt in range(1, max_tries + 1):
        try:
            _maybe_fail(tool)
            data = fn(**kwargs)
            if tool in WRITE_TOOLS and rel.get("fail_after_commit") and attempt == 1:
                raise TransientError("reply lost after commit")
        except BusinessRuleError as e:
            logger.tool(session, tool, attempt, "refused", error=str(e))
            return Result("refused", tool, error=str(e), attempts=attempt)
        except TransientError as e:
            logger.tool(session, tool, attempt, "fail", error=str(e))
            if attempt < max_tries and waits:
                time.sleep(waits[min(attempt - 1, len(waits) - 1)])
            continue
        except Exception as e:  # noqa: BLE001 — a real bug is reported, not retried
            logger.tool(session, tool, attempt, "error", error=f"{type(e).__name__}: {e}")
            return Result("error", tool, error="internal error", attempts=attempt)
        logger.tool(session, tool, attempt, "ok")
        if attempt > 1:
            logger.event(session, "recovery", tool=tool, attempts=attempt)
        return Result("ok", tool, data=data, attempts=attempt)

    state.blocked_tools.append(tool)
    logger.event(session, "tool_blocked", tool=tool, attempts=max_tries)
    return Result("unavailable", tool, error=UNAVAILABLE, attempts=max_tries)
