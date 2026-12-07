"""What crashed, from the core file the target's dumper wrote: the signal, the frames with file and line, and a few locals.

The foreground run of a program that ends on a fault (``gdb.CORE_STATUSES``) asks for this. The core is copied off the
target with one fixed command (``core_take``: copy, then remove it from the target, which has a small data partition
that also holds the ssh keys), read with the SDP's gdb against the program that was run, and deleted from the host. Every
failure is a one-line note: a crash report never changes the result of the run it belongs to.
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any, Mapping

from .gdb import GDB_NAMES, Backtrace, gdb_argv, parse_backtrace, shorten
from .output import sanitize
from .runner import RunnerError, Runner
from .sdp_env import find_tool
from .ssh import TemplateError, ssh_run

MAX_CORE_BYTES = 16 * 1024 * 1024    # a core larger than this is not copied (the first one seen was 3.4 MB)
COPY_TIMEOUT_S = 60
GDB_TIMEOUT_S = 30
NO_DEBUG_INFO = "Built without debug info, so there is no file, line or variable: add -g to CXXFLAGS (CCFLAGS for C) in common.mk and build again."


def _note(text: str) -> dict[str, Any]:
    return {"note": text}


def _inside(frame: Any, workspace: Path) -> str | None:
    """The frame's file relative to the workspace, or None when it is not one of the user's own files."""
    if frame.file is None or not Path(frame.file).is_absolute():
        return None
    try:
        return Path(frame.file).relative_to(workspace).as_posix()
    except ValueError:
        return None


def _where(frame: Any, workspace: Path) -> str | None:
    """``file:line`` for a frame: relative to the workspace when the file is inside it, else the file's name."""
    if frame.file is None:
        return frame.library
    shown = _inside(frame, workspace) or Path(frame.file.replace("\\", "/")).name
    return f"{shorten(shown, 80)}:{frame.line}"


def shape(trace: Backtrace, workspace: Path) -> dict[str, Any]:
    """The short, plain result for the agent: untrusted text is cut and cleaned (it comes from the program and its core)."""
    report: dict[str, Any] = {"signal": trace.signal or "unknown", "frames": []}
    mine = next((f for f in trace.frames if _inside(f, workspace)), None)   # abort() and raise() crash inside the C library
    if mine is not None:
        report["in_your_code"] = _where(mine, workspace)
    for frame in trace.frames:
        entry: dict[str, Any] = {"fn": shorten(frame.function, 80)}
        if where := _where(frame, workspace):
            entry["at"] = where
        if frame.source:
            entry["code"] = shorten(frame.source, 80)
        if frame.locals and frame.number < 2:   # the crashing function and its caller
            entry["locals"] = {name: shorten(value) for name, value in frame.locals.items()}
        report["frames"].append(entry)
    if not trace.has_debug_info:
        report["hint"] = NO_DEBUG_INFO
    return report


async def crash_report(runner: Runner, env: Mapping[str, str], workspace: Path, alias: str, arch: str, name: str,
                       program: Path) -> dict[str, Any]:
    """The ``crash`` entry for a run result: the report, or a ``note`` that says why there is none."""
    gdb = find_tool(env, GDB_NAMES.get(arch, ""))
    if gdb is None:
        return _note(f"no debugger for {arch} was found in the SDP ({GDB_NAMES.get(arch)}), so the core file was left on the target")
    try:
        with tempfile.TemporaryDirectory(prefix="qda-core-") as tmp:
            core = Path(tmp) / "crash.core"
            copied = await ssh_run(runner, "core_take", alias=alias, name=name, timeout=COPY_TIMEOUT_S,
                                   stdout_file=core, max_output=MAX_CORE_BYTES)
            if not copied.ok:
                missing = "No such file" in copied.stderr
                return _note("the target wrote no core file (its dumper puts one in /data/var/dumper)" if missing
                             else "could not copy the core file from the target")
            if copied.saved_bytes == 0 or copied.truncated:
                return _note("the core file was empty or larger than the limit, so it was not read")
            result = await runner.run(gdb_argv(gdb, str(program), core.name), cwd=tmp, env=env, timeout=GDB_TIMEOUT_S)
            trace = parse_backtrace(result.stdout)
    except (RunnerError, TemplateError, OSError) as exc:
        return _note(f"the crash could not be analysed: {sanitize(str(exc), 120)[0]}")
    if result.timed_out:
        return _note(f"the debugger did not finish in {GDB_TIMEOUT_S} s")
    if not trace.frames or not trace.usable:
        return _note("the debugger could not read the core file against this program: build it again and run it again")
    return shape(trace, workspace)
