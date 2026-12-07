"""Estimate model cost from logs.

Run from the repository root with ``python -m scripts.cost_estimate``.
"""
from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from pathlib import Path

from servicemate.config import CFG, path


def _read_logs(paths: list[Path]) -> list[dict]:
    """Read LLM usage entries from JSONL files or log directories."""
    entries = []
    files = []
    for candidate in paths:
        if candidate.is_dir():
            files.extend(sorted(candidate.rglob("*.jsonl")))
        elif candidate.is_file():
            files.append(candidate)
        else:
            raise FileNotFoundError(f"log path does not exist: {candidate}")
    for log_file in files:
        with log_file.open(encoding="utf-8") as source:
            for line_number, line in enumerate(source, start=1):
                if not line.strip():
                    continue
                try:
                    entry = json.loads(line)
                except json.JSONDecodeError as exc:
                    raise ValueError(f"invalid JSON in {log_file}:{line_number}") from exc
                if not isinstance(entry, dict):
                    raise ValueError(
                        f"expected a JSON object in {log_file}:{line_number}"
                    )
                if entry.get("event") == "llm":
                    entries.append(entry)
    if not entries:
        raise ValueError("no LLM usage records found in the selected logs")
    return entries


def _experiment_totals(entries: list[dict]) -> dict[str, dict]:
    """Aggregate token use and latency per experiment and conversation."""
    grouped: dict[str, dict[str, dict[str, int]]] = defaultdict(
        lambda: defaultdict(lambda: {"tokens": 0, "latency_ms": 0, "calls": 0})
    )
    for entry in entries:
        experiment = str(entry.get("exp") or "unknown")
        conversation = str(entry.get("session") or entry.get("case") or "unknown")
        usage = grouped[experiment][conversation]
        usage["tokens"] += int(entry.get("in_tok") or 0) + int(entry.get("out_tok") or 0)
        usage["latency_ms"] += int(entry.get("ms") or 0)
        usage["calls"] += 1

    totals = {}
    for experiment, conversations in grouped.items():
        count = len(conversations)
        tokens = sum(item["tokens"] for item in conversations.values())
        latency_ms = sum(item["latency_ms"] for item in conversations.values())
        totals[experiment] = {
            "conversations": count,
            "tokens_per_conversation": tokens / count,
            "tokens": tokens,
            "latency_ms": latency_ms,
            "calls": sum(item["calls"] for item in conversations.values()),
        }
    return totals


def _positive_number(value: str) -> float:
    """Parse a positive numeric command-line argument."""
    try:
        number = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be a number") from exc
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a finite number greater than zero")
    return number


def main(argv: list[str] | None = None) -> None:
    """Print measured usage and monthly local/hosted cost estimates."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", action="append", type=Path,
                        help="JSONL file or directory; repeat to compare log sources")
    parser.add_argument("--conversations-per-day", required=True, type=_positive_number,
                        help="assumed daily conversation volume")
    parser.add_argument("--gpu-cost-per-hour", required=True, type=_positive_number,
                        help="assumed local model server cost per hour")
    parser.add_argument("--hosted-price-per-million-tokens", required=True,
                        type=_positive_number, help="hosted comparison price")
    parser.add_argument("--currency", default="USD", help="currency label for supplied prices")
    args = parser.parse_args(argv)

    log_paths = args.log or [path(CFG["app"]["log_dir"])]
    totals = _experiment_totals(_read_logs(log_paths))
    print("Assumptions:")
    print(f"- Conversations per day: {args.conversations_per_day:g}")
    print("- 30 days per month.")
    print(f"- Local inference cost: {args.gpu_cost_per_hour:g} {args.currency}/server-hour.")
    print(f"- Hosted comparison: {args.hosted_price_per_million_tokens:g} "
          f"{args.currency}/1,000,000 tokens.")
    print("- Measured throughput uses total logged prompt and completion tokens divided by "
          "logged LLM latency.")
    print("- Local cost assumes server charges scale with active inference time; idle capacity "
          "and setup costs are excluded.")
    print()
    print("experiment,conversations,tokens/conversation,measured_tokens_per_second,"
          "monthly_tokens,local_monthly_cost,hosted_monthly_cost")
    for experiment, data in sorted(totals.items()):
        elapsed_seconds = data["latency_ms"] / 1000
        throughput = data["tokens"] / elapsed_seconds if elapsed_seconds else 0
        if not throughput:
            raise ValueError(
                f"experiment {experiment!r} has no measurable LLM throughput; "
                "local cost cannot be estimated from zero latency"
            )
        monthly_tokens = data["tokens_per_conversation"] * args.conversations_per_day * 30
        local_monthly = args.gpu_cost_per_hour * monthly_tokens / (throughput * 3600)
        hosted_monthly = monthly_tokens * args.hosted_price_per_million_tokens / 1_000_000
        print(f"{experiment},{data['conversations']},{data['tokens_per_conversation']:.2f},"
              f"{throughput:.2f},{monthly_tokens:.2f},{local_monthly:.4f},"
              f"{hosted_monthly:.4f}")


if __name__ == "__main__":
    main()
