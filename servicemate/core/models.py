"""Shared data classes: the contracts every module codes against.

Owner: A (Libin). Change only through a small PR reviewed by A.
All fields are JSON-friendly (dates as ISO strings) so SessionState can be saved
as JSON in the sessions table.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Literal

# --- session -----------------------------------------------------------------


@dataclass
class Session:
    id: str                    # e.g. "S17"
    customer_id: str           # normalised, e.g. "C010"
    customer_name: str
    date: str                  # session date "YYYY-MM-DD" (from --date or today)
    now: str                   # session clock "YYYY-MM-DDTHH:MM" (used by time rules)
    model: str = "A"           # key into config.yaml -> models
    exp: str = "dev"           # experiment tag, written on every log line
    case: str | None = None    # test case id when run by run_eval / run_sessions


# --- parsing (step 3) ----------------------------------------------------------

IntentType = Literal[
    "book", "cancel", "view_bookings", "check_slots", "faq",
    "save_preference", "update_preference", "forget", "recall_memory",
    "book_usual", "out_of_scope",
]


@dataclass
class Intent:
    type: IntentType
    pet: str | None = None
    service: str | None = None        # bath | nail_trim | haircut | full_groom
    date: str | None = None           # "YYYY-MM-DD", already resolved from session date
    time: str | None = None           # "HH:MM"
    booking_ref: str | None = None
    fact: str | None = None           # free text for memory intents
    query: str | None = None          # free text for faq


@dataclass
class Parsed:
    intents: list[Intent]
    missing: list[str] = field(default_factory=list)   # e.g. ["date", "time"]
    fallback_question: str | None = None               # set when repair also failed


# --- tools (gateway) -------------------------------------------------------------


@dataclass
class Result:
    status: Literal["ok", "refused", "unavailable", "error"]
    tool: str
    data: Any = None
    error: str | None = None
    attempts: int = 1


@dataclass
class ToolCall:
    name: str
    args: dict
    call_id: str = ""


# --- confirmation -----------------------------------------------------------------


@dataclass
class Pending:
    kind: Literal["tool", "save_memory"]
    tool: str | None = None
    args: dict | None = None
    idem_key: str | None = None       # created once when saved; reused on every retry
    facts: list[dict] | None = None   # for save_memory: [{"key": ..., "value": ...}]
    summary: str = ""                 # human text used in the confirm question


# --- session state (saved as JSON after every step) ----------------------------------


@dataclass
class SessionState:
    slots: dict = field(default_factory=dict)            # details collected so far
    goals: list[dict] = field(default_factory=list)      # queued intents (asdict(Intent))
    pending: dict | None = None                          # asdict(Pending) or None
    scratchpad: list[dict] = field(default_factory=list) # think/act/observe for current task
    blocked_tools: list[str] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)    # [{"role": ..., "content": ...}]
    summary: str = ""                                    # summary strategy (D)
    turn: int = 0
    turn_results: list[dict] = field(default_factory=list)  # asdict(Result), reset each turn

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "SessionState":
        return cls(**d)


# --- LLM --------------------------------------------------------------------------------


@dataclass
class LLMResponse:
    text: str
    tool_call: ToolCall | None
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
