"""Build chat prompts within the configured token budget."""
from __future__ import annotations

import json
from dataclasses import asdict, is_dataclass

from servicemate.config import CFG, path
from servicemate.core.models import Session, SessionState
from servicemate.memory import long_term, short_term
from servicemate.obs import logger

try:
    import tiktoken
except ImportError:
    tiktoken = None


def _scratchpad_messages(state: SessionState) -> list[dict]:
    out: list[dict] = []
    for i, step in enumerate(state.scratchpad):
        call, result = step.get("call", {}), step.get("result", {})
        if is_dataclass(result):
            result = asdict(result)
        call_id = call.get("call_id") or f"call_{i}"
        out.append({"role": "assistant", "content": None, "tool_calls": [{
            "id": call_id, "type": "function",
            "function": {"name": call.get("name", ""),
                         "arguments": json.dumps(call.get("args", {}))}}]})
        out.append({"role": "tool", "tool_call_id": call_id,
                    "content": json.dumps(result, ensure_ascii=False, default=str)})
    return out


def _token_count(messages: list[dict]) -> int:
    encoding = None
    if tiktoken is not None:
        try:
            encoding = tiktoken.get_encoding("cl100k_base")
        except Exception:
            encoding = None
    total = 0
    for message in messages:
        content = str(message.get("content") or "")
        total += 4
        total += len(encoding.encode(content)) if encoding is not None else max(1, len(content) // 4)
        total += len(str(message.get("tool_calls") or "")) // 4
    return total


C_RENDERS_PROMPT = {"parse", "repair"}     # kinds whose prompt nlu/parse.py adds itself


def _prompt_template(kind: str) -> str:
    if kind in {"parse", "repair", "agent", "extract", "summary"}:
        filename = CFG["prompts"].get(kind)
        if filename:
            try:
                return path(f"prompts/{filename}").read_text(encoding="utf-8")
            except OSError:
                pass
    fallbacks = {
        "parse": "Parse the customer's request.",
        "repair": "Repair the JSON parse result.",
        "agent": "Choose the next tool or give a grounded answer.",
        "extract": "Extract preference facts as JSON.",
        "summary": "Summarize the conversation.",
    }
    return fallbacks.get(kind, "Help the customer.")


def _pets_from_scratchpad(state: SessionState) -> list[dict]:
    for step in reversed(state.scratchpad):
        call = step.get("call", {})
        result = step.get("result", {})
        if call.get("name") == "get_my_pets" and result.get("status") == "ok":
            data = result.get("data")
            if isinstance(data, list):
                return data
    return []


def build(kind: str, state: SessionState, session: Session, text: str | None = None) -> list[dict]:
    """Fill the prompt template and return messages within the configured token limit."""
    # parse / repair: nlu/parse.py adds its own rendered prompt (with the few-shot switch) on top,
    # so only the session context goes here; loading the file too would send the prompt twice.
    template = "" if kind in C_RENDERS_PROMPT else _prompt_template(kind)
    pets = _pets_from_scratchpad(state)
    pending = (state.pending or {}).get("summary") if state.pending else None

    system = (
        f"{template}\nToday is {session.date}. Customer: {session.customer_id}.\n"
        f"Pets: {json.dumps(pets, ensure_ascii=False)}\n"
        f"Collected details: {json.dumps(state.slots, ensure_ascii=False)}\n"
        f"Goals: {json.dumps(state.goals, ensure_ascii=False)}\n"
        f"Pending: {pending or 'none'}"
    )
    system_message = {"role": "system", "content": system}

    facts = long_term.recall(session.customer_id, text or "", k=5)
    memory_messages: list[dict] = []
    if state.summary:
        memory_messages.append({"role": "system", "content": f"Summary: {state.summary}"})
    if facts:
        memory_messages.append({"role": "system", "content": "Long-term facts: " + json.dumps(facts, ensure_ascii=False)})

    history = short_term.render(state)
    if kind in C_RENDERS_PROMPT:          # parser: only the last turns, to answer a question
        history = history[-2 * int(CFG["memory"].get("parse_window_turns", 2)):]
    messages = [system_message]
    messages.extend(history)
    messages.extend(memory_messages)

    tools = _scratchpad_messages(state) if kind == "agent" else []
    messages.extend(tools)

    if text is not None:
        messages.append({"role": "user", "content": text})

    limit = int(CFG["budget"]["total_tokens"] - CFG["budget"]["reply_tokens"])
    before = _token_count(messages)
    strategy = CFG["budget"].get("cut_strategy", "priority")

    if before > limit:
        if strategy == "oldest_first":
            for index in range(1, len(messages)):
                if _token_count(messages) <= limit:
                    break
                message = messages[index]
                if message.get("role") == "user" and text is not None and message is messages[-1]:
                    continue
                if message.get("role") == "tool":
                    continue
                removed = _token_count([message])
                messages.pop(index)
                logger.event(session, "budget_cut", kind=kind, part=_part_for_message(message),
                             tokens_removed=removed, total_before=before,
                             total_after=_token_count(messages))
        else:
            cut_history = True
            while _token_count(messages) > limit and cut_history:
                history = [m for m in messages if m.get("role") in {"user", "assistant"}]
                removable_history = [
                    m for m in history
                    if not (m.get("role") == "user" and text is not None
                            and m is messages[-1])
                    and not m.get("tool_calls")
                ]
                if not removable_history:
                    cut_history = False
                    break
                message = removable_history[0]
                index = messages.index(message)
                removed = _token_count([message])
                messages.pop(index)
                logger.event(session, "budget_cut", kind=kind, part="history",
                             tokens_removed=removed, total_before=before,
                             total_after=_token_count(messages))

            while _token_count(messages) > limit:
                summaries = [m for m in memory_messages if str(m.get("content", "")).startswith("Summary:")]
                if summaries:
                    message = summaries[0]
                    if message in messages:
                        removed = _token_count([message])
                        messages.remove(message)
                        logger.event(session, "budget_cut", kind=kind, part="history",
                                     tokens_removed=removed, total_before=before,
                                     total_after=_token_count(messages))
                        continue
                facts = [m for m in memory_messages if str(m.get("content", "")).startswith("Long-term facts:")]
                if facts:
                    message = facts[0]
                    if message in messages:
                        removed = _token_count([message])
                        messages.remove(message)
                        logger.event(session, "budget_cut", kind=kind, part="memory",
                                     tokens_removed=removed, total_before=before,
                                     total_after=_token_count(messages))
                        continue
                break

    share = _share_counts(messages)
    logger.event(session, "budget_share", kind=kind, **share)
    return messages


def _part_for_message(message: dict) -> str:
    role = message.get("role")
    if role == "system":
        content = str(message.get("content", ""))
        if content.startswith("Summary:") or content.startswith("Long-term facts:"):
            return "memory"
        return "system"
    if role == "tool":
        return "tools"
    if role == "user":
        return "user"
    if role == "assistant":
        return "tools" if message.get("tool_calls") else "history"
    return "history"


def _share_counts(messages: list[dict]) -> dict:
    shares = {"system": 0, "memory": 0, "history": 0, "tools": 0, "user": 0}
    for message in messages:
        part = _part_for_message(message)
        shares[part] += _token_count([message])
    return shares
