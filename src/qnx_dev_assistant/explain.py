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


# ---- exit statuses ---------------------------------------------------------------------------------------------
# A shell reports a program ended by signal N as exit status 128 + N. The table is data
# (explanations/exit_codes.json) and each entry cites the captured scenario in which run_modes raised that signal.
SIGNAL_BASE = 128
LAST_SIGNAL = 31  # 128 + 31 = 159: the signals QNX numbers 1 to 31; later numbers (SIGDOOM, real-time) are not explained


@dataclass(frozen=True)
class ExitExplanation:
    id: str
    signals: tuple[int, ...]
    cause: str   # for the "not a signal" entry, {code} and {signal} are filled in
    next_step: str
    evidence: dict[str, Any]


@lru_cache(maxsize=None)
def load_exit_codes() -> tuple[tuple[ExitExplanation, ...], ExitExplanation]:
    """The explanations of statuses that signals produce, and the one for statuses 129 to 159 that no signal produces."""
    path = resources.files("qnx_dev_assistant") / "explanations" / "exit_codes.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    ending = tuple(ExitExplanation(e["id"], (e["signal"],), e["cause"], e["next"], e["evidence"]) for e in data["ending"])
    o = data["not_a_signal"]
    return ending, ExitExplanation(o["id"], tuple(o["signals"]), o["cause"], o["next"], o["evidence"])


def explain_exit(code: int) -> dict[str, str] | None:
    """What an exit status from 129 to 159 means, as one hint (a signal ended the program), or None for any other status."""
    signal = code - SIGNAL_BASE
    if not 1 <= signal <= LAST_SIGNAL:
        return None
    ending, other = load_exit_codes()
    for entry in ending:
        if entry.signals == (signal,):
            return {"cause": entry.cause, "next": entry.next_step}
    if signal in other.signals:
        return {"cause": other.cause.format(code=code, signal=signal), "next": other.next_step.format(code=code)}
    return None
