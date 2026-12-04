"""Replay and recording seam for tests and fixture capture.

``ReplayRunner`` serves recorded real output so unit tests never need a target.
``RecordingRunner`` wraps a real runner and records every call to a fixture file
(scrubbed separately by ``scripts/scrub_fixture.py`` before it is committed).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Mapping, Sequence

from .runner import DEFAULT_MAX_OUTPUT, Runner, RunResult, check_argv


def load_fixture(path: str | os.PathLike[str]) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


class ReplayRunner:
    """Serves recorded output by command line. A command recorded several times is served in the order
    it was recorded (a liveness check before and after a stop gives two different answers), and its
    last record repeats after that."""

    def __init__(self, fixture: Mapping[str, Any]) -> None:
        self.meta = dict(fixture.get("meta", {}))
        self._calls = list(fixture["calls"])
        self._served: dict[tuple[str, ...], int] = {}
        self.seen: list[tuple[str, ...]] = []

    async def run(
        self,
        argv: Sequence[str],
        *,
        cwd: str | os.PathLike[str] | None = None,
        env: Mapping[str, str] | None = None,
        timeout: float = 60.0,
        stdin: bytes | None = None,
        max_output: int = DEFAULT_MAX_OUTPUT,
        allow_shell: bool = False,
    ) -> RunResult:
        items = check_argv(argv, allow_shell)
        self.seen.append(items)
        matches = [call for call in self._calls if tuple(call["argv"]) == items]
        if not matches:
            raise LookupError(f"no recorded output for argv {list(items)!r}; capture a fixture for it")
        count = self._served.get(items, 0)
        self._served[items] = count + 1
        call = matches[min(count, len(matches) - 1)]
        return RunResult(
            argv=items,
            returncode=call.get("returncode"),
            stdout=call.get("stdout", ""),
            stderr=call.get("stderr", ""),
            duration_s=float(call.get("duration_s", 0.0)),
            timed_out=bool(call.get("timed_out", False)),
        )


class RecordingRunner:
    def __init__(self, inner: Runner, meta: Mapping[str, Any] | None = None) -> None:
        self._inner = inner
        self.meta = dict(meta or {})
        self.calls: list[dict[str, Any]] = []

    async def run(self, argv: Sequence[str], **kwargs: Any) -> RunResult:
        result = await self._inner.run(argv, **kwargs)
        self.calls.append({
            "argv": list(result.argv),
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
            "duration_s": round(result.duration_s, 2),
        })
        return result

    def save(self, path: str | os.PathLike[str]) -> None:
        Path(path).write_text(
            json.dumps({"meta": self.meta, "calls": self.calls}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
