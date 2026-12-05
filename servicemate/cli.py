"""Command-line chat: python -m servicemate.cli [--customer 10 --date 2026-12-15 ...]

This is the only module that reads the real clock (to default the session date/time).
"""
from __future__ import annotations

import argparse
import re
import sys
from datetime import date as Date, datetime

from servicemate.agent import manager, templates
from servicemate.config import CFG, apply_overrides, path
from servicemate.core import state_store
from servicemate.core.models import Session
from servicemate.memory import long_term
from servicemate.obs import logger
from servicemate.tools import catalog

EXIT_WORDS = {"exit", "quit", "bye"}


def normalise_customer_id(raw: str) -> str | None:
    """Return "C010" for 10, C10, C-10, c010; None if the text is not a customer ID."""
    m = re.fullmatch(r"\s*[cC]?\s*-?\s*(\d{1,3})\s*", raw or "")
    return f"C{int(m.group(1)):03d}" if m and int(m.group(1)) > 0 else None


def session_now(session_date: str, time_arg: str | None, today: str, clock: str) -> str:
    """Return the session clock "YYYY-MM-DDTHH:MM": --time, else clock time if today, else 10:00."""
    hhmm = time_arg or (clock if session_date == today else "10:00")
    datetime.strptime(hhmm, "%H:%M")              # raises ValueError on a bad time
    return f"{session_date}T{hhmm}"


def parse_args(argv: list[str] | None) -> argparse.Namespace:
    """Return the parsed command-line flags."""
    ap = argparse.ArgumentParser(prog="servicemate.cli", description="ServiceMate chat")
    ap.add_argument("--customer", help="customer ID, e.g. 10, C10, C-10, c010")
    ap.add_argument("--date", help="session date YYYY-MM-DD (default: today)")
    ap.add_argument("--time", help="session time HH:MM")
    ap.add_argument("--model", help="model key from config.yaml (A, B, ...)")
    ap.add_argument("--fake", action="store_true", help="use canned LLM answers, no model")
    ap.add_argument("--exp", default="dev", help="experiment name written on every log line")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="override a config value, e.g. agent.max_steps=4 (repeatable)")
    return ap.parse_args(argv)


def _ask(prompt: str) -> str | None:
    try:
        return input(prompt)
    except EOFError:
        return None


def _pick_customer(flag: str | None) -> tuple[str, str] | None:
    """Return (customer_id, name) from the flag or by prompting; None to quit."""
    raw = flag
    while True:
        if raw is None:
            raw = _ask("Customer ID: ")
            if raw is None:
                return None
        cid = normalise_customer_id(raw)
        customer = catalog.get_customer(cid) if cid else None
        if customer:
            return cid, customer["name"]
        print(f"Sorry, I can't find customer {raw.strip()!r}. Please check the ID "
              "(for example 10 or C010).")
        if flag is not None:
            return None
        raw = None


def _pick_date(flag: str | None, today: str) -> str | None:
    """Return the session date from the flag or by prompting (Enter = today); None to quit."""
    raw = flag
    while True:
        if raw is None:
            raw = _ask(f"Session date [{today}]: ")
            if raw is None:
                return None
        raw = raw.strip() or today
        try:
            return Date.fromisoformat(raw).isoformat()
        except ValueError:
            print("Please type the date as YYYY-MM-DD.")
            if flag is not None:
                return None
            raw = None


def main(argv: list[str] | None = None) -> None:
    """Run the chat loop until "exit" or end of input. Returns None."""
    args = parse_args(argv)
    apply_overrides(args.set)
    if args.fake:
        CFG["app"]["fake"] = True
    if not path(CFG["app"]["db_path"]).exists():
        sys.exit("Database not found. Run: python -m servicemate.db.seed --reset")

    clock = datetime.now()
    today = clock.date().isoformat()
    picked = _pick_customer(args.customer)
    session_date = _pick_date(args.date, today) if picked else None
    if not picked or not session_date:
        return
    cid, name = picked

    returning = state_store.latest_for(cid) is not None
    session = Session(id=state_store.new_session_id(), customer_id=cid, customer_name=name,
                      date=session_date,
                      now=session_now(session_date, args.time, today, clock.strftime("%H:%M")),
                      model=args.model or CFG["default_model"], exp=args.exp)
    state = state_store.load_or_create(cid, session)
    logger.set_turn(state.turn)
    logger.event(session, "session", action="resume" if state.pending else "new")

    print("ServiceMate:", templates.greeting(name, state, long_term.list_all(cid), returning))
    while True:
        text = _ask("You: ")
        if text is None or text.strip().lower() in EXIT_WORDS:
            break
        if not text.strip():
            continue
        print("ServiceMate:", manager.handle_turn(session, state, text))


if __name__ == "__main__":
    main()
