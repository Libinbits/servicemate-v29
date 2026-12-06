"""OpenAI-style tool schemas shown to the LLM. customer_id / idem_key are never exposed."""
from __future__ import annotations

from servicemate.config import CFG

SERVICES = list(CFG["rules"]["service_minutes"])


def _fn(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties,
                           "required": required, "additionalProperties": False},
        },
    }


SCHEMAS: list[dict] = [
    _fn("get_faq", "Answer a general question about the grooming centre (hours, prices, policies).",
        {"query": {"type": "string", "description": "The customer's question."}}, ["query"]),
    _fn("get_my_pets", "List the customer's own pets with their pet_id, species and size.", {}, []),
    _fn("check_slots",
        "Check free grooming slots for one pet on one date. Always call before booking.",
        {"date": {"type": "string", "description": "Date as YYYY-MM-DD."},
         "service": {"type": "string", "enum": SERVICES},
         "pet_id": {"type": "string", "description": "pet_id from get_my_pets, e.g. P001."},
         "time": {"type": "string", "description": "Preferred start time HH:MM, 24-hour (optional)."}},
        ["date", "service", "pet_id"]),
    _fn("get_my_bookings", "List the customer's bookings. Call before cancelling.",
        {"status": {"type": "string", "enum": ["upcoming", "all"]}}, []),
    _fn("book_grooming",
        "Book a free slot for a pet. The system asks the customer to confirm before it runs.",
        {"pet_id": {"type": "string", "description": "pet_id from get_my_pets."},
         "slot_id": {"type": "string", "description": "slot_id from check_slots."},
         "service": {"type": "string", "enum": SERVICES}},
        ["pet_id", "slot_id", "service"]),
    _fn("cancel_booking",
        "Cancel one of the customer's bookings. The system asks the customer to confirm first.",
        {"booking_ref": {"type": "string", "description": "e.g. B1234, from get_my_bookings."}},
        ["booking_ref"]),
]


def for_llm(exclude: list[str] | None = None) -> list[dict]:
    """Return the tool schemas, minus any tool named in `exclude` (e.g. blocked tools)."""
    skip = set(exclude or [])
    return [s for s in SCHEMAS if s["function"]["name"] not in skip]
