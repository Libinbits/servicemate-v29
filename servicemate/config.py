"""Effective configuration: config.yaml, then .env, then --set overrides.

Every tunable is read from `CFG`. Nothing else in the code hard-codes them.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent

load_dotenv(ROOT / ".env")

with open(ROOT / "config.yaml", encoding="utf-8") as _f:
    CFG: dict[str, Any] = yaml.safe_load(_f)


def apply_overrides(pairs: list[str] | None) -> None:
    """Apply `key.path=value` overrides to CFG in place. Returns None.

    The value is parsed with yaml.safe_load, so "4" -> 4, "0.2" -> 0.2,
    "false" -> False and "[0.5, 1]" -> [0.5, 1].
    """
    for pair in pairs or []:
        if "=" not in pair:
            raise ValueError(f"--set expects key=value, got {pair!r}")
        key, raw = pair.split("=", 1)
        parts = key.strip().split(".")
        node = CFG
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = yaml.safe_load(raw)


def config_hash() -> str:
    """Return an 8-hex hash of the effective config (written on every log line)."""
    blob = json.dumps(CFG, sort_keys=True, default=str).encode()
    return hashlib.sha256(blob).hexdigest()[:8]


def path(rel: str | Path) -> Path:
    """Return `rel` as an absolute path; relative paths are taken from the repo root."""
    p = Path(rel)
    return p if p.is_absolute() else ROOT / p
