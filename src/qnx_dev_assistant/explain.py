"""Plain-language explanations for messages that confuse newcomers.

Entries are data (``explanations/<area>.json``), so they can be added without Python. Each
entry has a regular expression, the cause in plain words, the next step, and ``evidence``:
the fixture and scenario holding the real captured message it matches. A unit test replays
every entry against its evidence, so nothing is explained that was not seen for real.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import lru_cache
from importlib import resources
from typing import Any

MAX_HINTS = 3


@dataclass(frozen=True)
class Explanation:
    id: str
    area: str
    pattern: re.Pattern[str]
    cause: str
    next_step: str
    evidence: dict[str, str]


@lru_cache(maxsize=None)
def load(area: str) -> tuple[Explanation, ...]:
    path = resources.files("qnx_dev_assistant") / "explanations" / f"{area}.json"
    entries: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    return tuple(
        Explanation(e["id"], area, re.compile(e["pattern"]), e["cause"], e["next"], e["evidence"])
        for e in entries
    )


def explain(area: str, text: str, limit: int = MAX_HINTS) -> list[dict[str, str]]:
    """The hints whose pattern matches ``text``, in file order, at most ``limit``."""
    hints: list[dict[str, str]] = []
    for entry in load(area):
        match = entry.pattern.search(text)
        if match:
            hints.append({"cause": match.expand(entry.cause), "next": match.expand(entry.next_step)})
            if len(hints) == limit:
                break
    return hints
