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

    def __init__(self, fixture: Mapping[str, Any], by_program: Sequence[str] = ()) -> None:
        """``by_program`` names host programs (the debugger) whose command lines hold temporary paths that differ on every
        run: a call to one of them is matched by the program's name alone."""
        self.meta = dict(fixture.get("meta", {}))
        self._calls = list(fixture["calls"])
        self._served: dict[tuple[str, ...], int] = {}
        self._by_program = {name.lower() for name in by_program}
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
        stdout_file: str | os.PathLike[str] | None = None,
    ) -> RunResult:
        items = check_argv(argv, allow_shell)
        self.seen.append(items)
        key = items
        matches = [call for call in self._calls if tuple(call["argv"]) == items]
        program = Path(items[0].replace("\\", "/")).stem.lower()
        if not matches and program in self._by_program:
            key = (program,)
            matches = [call for call in self._calls if Path(call["argv"][0].replace("\\", "/")).stem.lower() == program]
        if not matches:
            raise LookupError(f"no recorded output for argv {list(items)!r}; capture a fixture for it")
        count = self._served.get(key, 0)
        self._served[key] = count + 1
        call = matches[min(count, len(matches) - 1)]
        saved = int(call.get("saved_bytes", 0)) if stdout_file is not None else 0
        if stdout_file is not None:   # a recorded file is not stored: the file gets placeholder bytes of the recorded length (at most 4 KB)
            Path(stdout_file).write_bytes(bytes(min(saved, 4096)))
        return RunResult(
            argv=items,
            returncode=call.get("returncode"),
            stdout=call.get("stdout", ""),
            stderr=call.get("stderr", ""),
            duration_s=float(call.get("duration_s", 0.0)),
            timed_out=bool(call.get("timed_out", False)),
            saved_bytes=saved,
        )


class RecordingRunner:
    def __init__(self, inner: Runner, meta: Mapping[str, Any] | None = None) -> None:
        self._inner = inner
        self.meta = dict(meta or {})
        self.calls: list[dict[str, Any]] = []

    async def run(self, argv: Sequence[str], **kwargs: Any) -> RunResult:
        result = await self._inner.run(argv, **kwargs)
        entry = {
            "argv": list(result.argv),
            "returncode": result.returncode,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
            "duration_s": round(result.duration_s, 2),
        }
        if result.saved_bytes:
            entry["saved_bytes"] = result.saved_bytes   # the file itself is not recorded
        self.calls.append(entry)
        return result

    def save(self, path: str | os.PathLike[str]) -> None:
        Path(path).write_text(
            json.dumps({"meta": self.meta, "calls": self.calls}, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
