# STUB — owner: B — replace with the real implementation
"""The only way agent code reaches data. Stub: dispatch, no faults, no retries."""
from __future__ import annotations

import inspect

from servicemate.core.models import Result, Session, SessionState
from servicemate.obs import logger
from servicemate.tools import booking, catalog

TOOLS = {
    "get_faq": catalog.get_faq,
    "get_my_pets": catalog.get_my_pets,
    "check_slots": booking.check_slots,
    "get_my_bookings": booking.get_my_bookings,
    "book_grooming": booking.book_grooming,
    "cancel_booking": booking.cancel_booking,
}


def call(tool: str, args: dict, session: Session, state: SessionState,
         idem_key: str | None = None) -> Result:
    """Run one tool for this session's customer. Returns a Result (ok/refused/unavailable/error)."""
    if tool in state.blocked_tools:
        return Result("unavailable", tool, error="service temporarily unavailable")
    fn = TOOLS.get(tool)
    if fn is None:
        logger.tool(session, tool, 1, "error", error="unknown tool")
        return Result("error", tool, error=f"unknown tool {tool}")
    injected = {"customer_id": session.customer_id, "idem_key": idem_key, "now": session.now}
    params = inspect.signature(fn).parameters
    kwargs = {**(args or {}), **{k: v for k, v in injected.items() if k in params}}
    try:
        data = fn(**kwargs)
    except (TypeError, ValueError) as e:
        logger.tool(session, tool, 1, "error", error=str(e))
        return Result("error", tool, error=str(e))
    logger.tool(session, tool, 1, "ok")
    return Result("ok", tool, data=data)
