# STUB — owner: B — replace with the real implementation
"""Read-only catalog tools: FAQ, pets, customers. Hard-coded data for now."""
from __future__ import annotations

_CUSTOMERS = {"C001": {"customer_id": "C001", "name": "Asha"}}
_PETS = {"C001": [{"pet_id": "P001", "name": "Bruno", "species": "dog", "size": "large"}]}


def get_faq(query: str, customer_id: str) -> dict | None:
    """Return the best-matching FAQ as {"question", "answer"}, or None."""
    return {"question": "What are your opening hours?",
            "answer": "We are open 09:00-19:00, every day."}


def get_my_pets(customer_id: str) -> list[dict]:
    """Return this customer's pets: [{"pet_id", "name", "species", "size"}]."""
    return list(_PETS.get(customer_id, []))


def get_customer(customer_id: str) -> dict | None:
    """Return {"customer_id", "name"} for a known customer, or None.

    Not an LLM tool: used by the CLI to check the ID and get the name for the session.
    """
    return _CUSTOMERS.get(customer_id)
