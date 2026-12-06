"""Read-only catalog tools: FAQ, pets, customers."""
from __future__ import annotations

import re
from contextlib import closing

from servicemate.db import connection


def _words(text: str) -> set[str]:
    words = set(re.findall(r"[a-z]+", text.lower()))
    return words | {w[:-1] for w in words if len(w) > 3 and w.endswith("s")}


def get_faq(query: str, customer_id: str) -> dict | None:
    """Return the best-matching FAQ as {"question", "answer"}, or None if nothing matches."""
    asked = _words(query)
    with closing(connection.get()) as conn:
        rows = conn.execute("SELECT question, answer, keywords FROM faq ORDER BY faq_id").fetchall()
    best, best_score = None, 0
    for r in rows:
        score = len(asked & set(r["keywords"].split(",")))
        if score > best_score:
            best, best_score = r, score
    return {"question": best["question"], "answer": best["answer"]} if best else None


def get_my_pets(customer_id: str) -> list[dict]:
    """Return this customer's pets: [{"pet_id", "name", "species", "size"}]."""
    with closing(connection.get()) as conn:
        rows = conn.execute("SELECT pet_id, name, species, size FROM pets "
                            "WHERE customer_id = ? ORDER BY pet_id", (customer_id,)).fetchall()
    return [dict(r) for r in rows]


def get_pet(pet_id: str) -> dict | None:
    """Return {"pet_id", "customer_id", "name", "species", "size"} for a pet, or None.

    Not an LLM tool: used by the gateway for the ownership check.
    """
    with closing(connection.get()) as conn:
        row = conn.execute("SELECT * FROM pets WHERE pet_id = ?", (pet_id,)).fetchone()
    return dict(row) if row else None


def get_customer(customer_id: str) -> dict | None:
    """Return {"customer_id", "name"} for a known customer, or None.

    Not an LLM tool: used by the CLI to check the ID and get the name for the session.
    """
    with closing(connection.get()) as conn:
        row = conn.execute("SELECT customer_id, name FROM customers WHERE customer_id = ?",
                           (customer_id,)).fetchone()
    return dict(row) if row else None
