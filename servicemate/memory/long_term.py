"""Long-term memory (facts across sessions)."""
from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path

from servicemate.config import CFG, path
from servicemate.core.models import Pending, Session, SessionState
from servicemate.db import connection
from servicemate.llm import client
from servicemate.obs import logger


_PREFERENCE_WORDS = re.compile(
    r"\b(prefer|preferably|like|likes|usual|normally|always|morning|afternoon|evening|groomer|remember)\b",
    re.IGNORECASE,
)


def save(customer_id: str, facts: list[dict], session: Session) -> None:
    """Upsert consented facts for a customer and return None."""
    if not facts:
        return None

    with connection.get() as conn:
        for fact in facts:
            key = str(fact.get("key", "")).strip()
            value = str(fact.get("value", "")).strip()
            if not key or not value:
                continue
            kind = str(fact.get("kind", "preference")).strip() or "preference"
            existing = conn.execute(
                "SELECT 1 FROM memory_facts WHERE customer_id = ? AND key = ?",
                (customer_id, key),
            ).fetchone()
            conn.execute(
                "INSERT INTO memory_facts "
                "(customer_id, key, value, kind, consent, source_session, created_date, updated_date) "
                "VALUES (?, ?, ?, ?, 1, ?, ?, ?) "
                "ON CONFLICT(customer_id, key) DO UPDATE SET "
                "value = excluded.value, kind = excluded.kind, consent = 1, "
                "source_session = excluded.source_session, updated_date = excluded.updated_date",
                (customer_id, key, value, kind, session.id, session.date, session.date),
            )
            logger.event(session, "memory", op="update" if existing else "save", key=key)


def forget(customer_id: str, key: str, state: SessionState | None = None) -> int:
    """Delete a fact and remove its value/key from summaries and short-term state."""
    touched = 0
    with connection.get() as conn:
        row = conn.execute(
            "SELECT value FROM memory_facts WHERE customer_id = ? AND key = ?",
            (customer_id, key),
        ).fetchone()
        value = str(row["value"]) if row else ""

        deleted = conn.execute(
            "DELETE FROM memory_facts WHERE customer_id = ? AND key = ?",
            (customer_id, key),
        ).rowcount
        touched += deleted

        summaries = conn.execute(
            "SELECT session_id, summary FROM session_summaries WHERE customer_id = ?",
            (customer_id,),
        ).fetchall()
        for summary_row in summaries:
            cleaned = _remove_mentions(summary_row["summary"], key, value)
            if cleaned != summary_row["summary"]:
                conn.execute(
                    "UPDATE session_summaries SET summary = ? WHERE session_id = ?",
                    (cleaned, summary_row["session_id"]),
                )
                touched += 1

    if state is not None:
        if state.summary:
            state.summary = _remove_mentions(state.summary, key, value)
        for turn in state.history:
            content = turn.get("content")
            if isinstance(content, str):
                turn["content"] = _remove_mentions(content, key, value)

    return touched


def recall(customer_id: str, query: str, k: int = 5) -> list[dict]:
    """Return up to k facts ranked for this customer and ranking configuration."""
    if k <= 0:
        return []

    with connection.get() as conn:
        rows = conn.execute(
            "SELECT customer_id, key, value, kind, consent, source_session, "
            "created_date, updated_date FROM memory_facts WHERE customer_id = ?",
            (customer_id,),
        ).fetchall()

    facts = [dict(row) for row in rows]
    if CFG["memory"].get("ranking") == "recency":
        facts.sort(key=lambda fact: str(fact["updated_date"]), reverse=True)
        return facts[:k]

    query_terms = set(re.findall(r"[a-z0-9]+", (query or "").lower()))
    for fact in facts:
        text = f"{fact['key']} {fact['value']} {fact['kind']}".lower()
        fact_terms = set(re.findall(r"[A-Za-z0-9]+", text))
        overlap = (
            len(query_terms & fact_terms) / len(query_terms)
            if query_terms else 0.0
        )
        fact["_overlap"] = overlap

    ordered_dates = sorted(
        {str(fact["updated_date"]) for fact in facts},
        reverse=True,
    )
    date_rank = {date: index for index, date in enumerate(ordered_dates)}

    def score(fact: dict) -> float:
        if len(ordered_dates) <= 1:
            recency = 1.0
        else:
            recency = 1.0 - (date_rank[str(fact["updated_date"])] / (len(ordered_dates) - 1))
        return 0.7 * fact["_overlap"] + 0.3 * recency

    facts.sort(key=lambda fact: (score(fact), str(fact["updated_date"])), reverse=True)
    for fact in facts:
        fact.pop("_overlap", None)
    return facts[:k]


def list_all(customer_id: str) -> list[dict]:
    """Return every stored fact for one customer."""
    with connection.get() as conn:
        rows = conn.execute(
            "SELECT customer_id, key, value, kind, consent, source_session, "
            "created_date, updated_date FROM memory_facts WHERE customer_id = ? "
            "ORDER BY updated_date DESC, key ASC",
            (customer_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def offer_new_facts(state: SessionState, session: Session) -> str | None:
    """Extract consentable preference facts and set a save-memory pending action."""
    text = ""
    for turn in reversed(state.history):
        if turn.get("role") == "user":
            text = str(turn.get("content", ""))
            break
    if not text or not _PREFERENCE_WORDS.search(text):
        return None

    facts = _extract_facts(text, state, session)
    if not facts:
        return None

    existing = list_all(session.customer_id)
    existing_pairs = {(fact["key"], fact["value"].lower()) for fact in existing}
    facts = [
        fact for fact in facts
        if (fact["key"], fact["value"].lower()) not in existing_pairs
    ]
    if not facts:
        return None

    pending = Pending(kind="save_memory", facts=facts)
    summaries = []
    for fact in facts:
        value = fact["value"]
        if fact["key"] == "groomer_pref":
            summaries.append(f"prefer {value}")
        elif fact["key"] == "time_pref":
            summaries.append(f"{value.lower()} slots")
        else:
            summaries.append(f"{fact['key']} = {value}")
    pending.summary = " and ".join(summaries)
    state.pending = asdict(pending)

    if len(facts) == 2:
        groomer = next((f["value"] for f in facts if f["key"] == "groomer_pref"), None)
        time_pref = next((f["value"] for f in facts if f["key"] == "time_pref"), None)
        if groomer and time_pref:
            return f"Shall I remember that you prefer {groomer} and {time_pref.lower()} slots?"
    return f"Shall I remember that you prefer {pending.summary}?"


def _extract_facts(text: str, state: SessionState, session: Session) -> list[dict]:
    """Use the memory extraction prompt, with a local fallback for robust fake runs."""
    facts: list[dict] = []
    try:
        prompt_file = path("prompts/memory_extract.md")
        prompt = prompt_file.read_text(encoding="utf-8")
        response = client.chat(
            [{"role": "system", "content": prompt}, {"role": "user", "content": text}],
            kind="extract",
            session=session,
        )
        raw = json.loads(response.text)
        candidates = raw.get("facts", []) if isinstance(raw, dict) else []
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            key = str(candidate.get("key", "")).strip()
            value = str(candidate.get("value", "")).strip()
            if key and value:
                facts.append({"key": key, "value": value,
                              "kind": str(candidate.get("kind", "preference"))})
    except (json.JSONDecodeError, KeyError, OSError):
        facts = []

    if facts:
        return facts

    lowered = text.lower()
    groomer_match = re.search(r"(?:prefer|like|want|groomer)\s+(?:is\s+)?([A-Z][a-z]+)", text)
    if groomer_match:
        facts.append({"key": "groomer_pref", "value": groomer_match.group(1),
                      "kind": "preference"})
    for label in ("morning", "afternoon", "evening"):
        if re.search(rf"\b{label}\b", lowered):
            facts.append({"key": "time_pref", "value": label.capitalize(),
                          "kind": "preference"})
            break
    return facts


def _remove_mentions(text: str, key: str, value: str) -> str:
    """Remove key/value mentions and clean resulting whitespace."""
    cleaned = text
    if value:
        cleaned = re.sub(re.escape(value), "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(re.escape(key), "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;])", r"\1", cleaned)
    return cleaned.strip(" -;,")
