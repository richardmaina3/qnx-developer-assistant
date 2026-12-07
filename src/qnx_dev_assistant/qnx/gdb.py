"""A backtrace from a core file, with the SDP's own gdb.

When a program faults, the target's dumper writes a core file: the registers of each thread, the stack and the
writable memory. ``gdb -batch`` reads it together with the program that crashed (built with ``-g`` for file, line
and variables) and prints the stack. This module builds that command line and reads what gdb prints. Everything gdb
prints comes from the program and the core, so it is untrusted data: the caller shortens and marks it.

gdb is told not to read any start-up file, not to auto-load anything (a script next to a binary would otherwise run),
not to ask a server for symbols, and to keep output short. It runs with the SDP's environment so that it finds the
target's shared libraries under ``QNX_TARGET``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

GDB_NAMES = {"x86_64": "ntox86_64-gdb", "aarch64le": "ntoaarch64-gdb"}
MAX_FRAMES = 5
MAX_LOCALS = 6
MAX_VALUE_CHARS = 60
# Exit statuses (128 + signal) after which the target leaves a core: seen on the x86_64 and the aarch64le target when
# run_modes raised each signal (tests/fixtures/signals.json and test_crash_live.py): QUIT, ILL, TRAP, ABRT, EMT, FPE,
# BUS, SYS, XCPU and XFSZ. Statuses of other signals (KILL, TERM, PIPE, ...) leave none.
CORE_STATUSES = frozenset({131, 132, 133, 134, 135, 136, 138, 139, 140, 158, 159})

_SIGNAL = re.compile(r"Program terminated with signal (SIG[A-Z0-9]+), ([^.\n]+)")
_FRAME = re.compile(
    r"^#(?P<n>\d+)\s+(?:0x[0-9a-f]+ in )?(?P<fn>.+?) \((?P<args>.*?)\)"
    r"(?: at (?P<file>.+?):(?P<line>\d+))?(?: from (?P<lib>\S+))?\s*$"
)
_LOCAL = re.compile(r"^ {8}(?P<name>[A-Za-z_][A-Za-z0-9_]*) = (?P<value>.*)$")
_SOURCE = re.compile(r"^(?P<line>\d+)\t(?P<text>.*)$")


@dataclass
class Frame:
    number: int
    function: str
    file: str | None = None
    line: int | None = None
    library: str | None = None
    source: str | None = None
    locals: dict[str, str] = field(default_factory=dict)


@dataclass
class Backtrace:
    signal: str | None = None
    reason: str | None = None
    frames: list[Frame] = field(default_factory=list)

    @property
    def has_debug_info(self) -> bool:
        return any(frame.line is not None for frame in self.frames)

    @property
    def usable(self) -> bool:
        """False when gdb could not read the core against this program (frames are all ``??``)."""
        return bool(self.frames) and self.frames[0].function != "??"


def gdb_argv(gdb: str, program: str, core_name: str) -> list[str]:
    """The command line: batch mode, no start-up files, no auto-load, no symbol server, short output. ``core_name`` is
    relative: the caller runs gdb in the folder that holds it."""
    return [
        gdb, "-batch", "-nx",
        "-iex", "set auto-load off", "-iex", "set debuginfod enabled off", "-iex", "set confirm off",
        "-iex", "set pagination off", "-iex", "set style enabled off", "-iex", "set width 0", "-iex", "set height 0",
        "-iex", "set print elements 24", "-iex", "set print repeats 6", "-iex", "set print frame-arguments scalars",
        "-ex", f"bt full {MAX_FRAMES}",
        program, core_name,
    ]


def shorten(text: str, limit: int = MAX_VALUE_CHARS) -> str:
    """One printable line of at most ``limit`` characters (untrusted text from the program and its core)."""
    clean = "".join(ch if ch.isprintable() else " " for ch in text).strip()
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


def parse_backtrace(text: str) -> Backtrace:
    """The signal and the frames (function, file, line, source line, a few locals) from gdb's output."""
    result = Backtrace()
    if found := _SIGNAL.search(text):
        result.signal, result.reason = found[1], found[2].strip()
    by_number: dict[int, Frame] = {}
    current: Frame | None = None
    stop_source: tuple[int, str] | None = None
    for raw in text.splitlines():
        line = raw.rstrip()
        if frame := _FRAME.match(line):
            number = int(frame["n"])
            current = by_number.setdefault(number, Frame(number, shorten(frame["fn"].replace("(anonymous namespace)::", ""), 80)))
            if frame["file"] is not None:
                current.file, current.line = frame["file"], int(frame["line"])
            current.library = frame["lib"] or current.library
            continue
        if current is None:
            continue
        if source := _SOURCE.match(line):   # the line gdb prints under frame 0 when it stops
            if current.number == 0 and current.source is None and current.line == int(source["line"]):
                current.source = shorten(source["text"], 80)
            continue
        if local := _LOCAL.match(line):
            if len(current.locals) < MAX_LOCALS and current.line is not None:
                current.locals.setdefault(local["name"], shorten(local["value"]))
    result.frames = [by_number[n] for n in sorted(by_number)][:MAX_FRAMES]
    return result
