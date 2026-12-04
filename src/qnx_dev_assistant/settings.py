"""Settings the user controls through environment variables in the MCP client's server entry.

A tool may use a setting to tighten what it does, never to loosen a limit set in code, and a value
the agent passes in a call is checked against these settings, never the other way round.
"""

from __future__ import annotations

from typing import Mapping

from .validation import MAX_RUN_SECONDS

RUN_CEILING_VAR = "QNX_MAX_RUN_SECONDS"
DEFAULT_RUN_CEILING = 60


def run_ceiling(environ: Mapping[str, str]) -> int:
    """The longest, in seconds, that the user lets a program run on the target in one call.

    Unset means the default. A value that is not a whole number from 1 to the limit in code is an error,
    so a typo stops the server with a clear message instead of silently allowing something else.
    """
    raw = (environ.get(RUN_CEILING_VAR) or "").strip()
    if not raw:
        return DEFAULT_RUN_CEILING
    if not raw.isdigit() or not 1 <= int(raw) <= MAX_RUN_SECONDS:
        raise ValueError(f"{RUN_CEILING_VAR} must be a whole number of seconds from 1 to {MAX_RUN_SECONDS}, not {raw!r}")
    return int(raw)
