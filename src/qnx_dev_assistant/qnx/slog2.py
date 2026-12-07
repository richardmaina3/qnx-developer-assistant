"""Reading the target's ``slog2info -S -t`` listing.

One line per log record: ``Dec 04 08:04:44.084  io_usb_otg.282643  io-usb-otg  7  12  SLOG2_NOTICE  message``.
That is the time (to the millisecond, no year), the program and its process id, the buffer the program
wrote to, the thread, the program's own event code, the severity as a word, then the message. A message
that contains a newline continues on lines that have no time in front. Everything here is text from the
target (any program may write anything): it is parsed, never trusted.

A cursor marks a place in the log: the time of the last record already seen and how many records share
that millisecond, because several lines can be written in one millisecond.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta

SEVERITIES = ("shutdown", "critical", "error", "warning", "notice", "info", "debug1", "debug2")  # most to least serious
_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")

_RECORD = re.compile(
    r"^(?P<stamp>[A-Z][a-z]{2} \d{2} \d{2}:\d{2}:\d{2}\.\d{3})\s+(?P<process>\S+)\s+(?P<buffer>\S+)\s+"
    r"(?P<tid>\d+)\s+(?P<code>\d+)\s+SLOG2_(?P<severity>[A-Z0-9]+)\s?(?P<message>.*)$"
)
_PROCESS = re.compile(r"^(?P<name>.+?)\.(?P<pid>\d+)(?:\.\.\d+)?$")  # "sshd_session.66342914..1" is process 66342914
_CURSOR = re.compile(r"^(?P<stamp>[A-Z][a-z]{2} \d{2} \d{2}:\d{2}:\d{2}\.\d{3})#(?P<seen>\d{1,5})$")
_NUMBERS = re.compile(r"0x[0-9a-fA-F]+|\d+")
MAX_CONTINUATION = 400


def order_key(stamp: str) -> tuple[int, int, int]:
    """Sort key of a timestamp: month, day, milliseconds in the day. The log has no year, so a log that spans
    New Year would sort wrongly; the target's ring buffers hold hours, not months."""
    month = _MONTHS.index(stamp[:3]) if stamp[:3] in _MONTHS else 0
    h, m, rest = stamp[7:].split(":")
    s, ms = rest.split(".")
    return month, int(stamp[4:6]), ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)


@dataclass(frozen=True)
class Record:
    stamp: str       # "Dec 04 08:04:44.084"
    program: str     # "io_usb_otg"
    pid: int         # 0 when the process field has no id
    severity: str    # lower case: error, warning, notice, info, ...
    code: int
    message: str

    @property
    def key(self) -> tuple[int, int, int]:
        return order_key(self.stamp)

    @property
    def rank(self) -> int:
        return SEVERITIES.index(self.severity) if self.severity in SEVERITIES else len(SEVERITIES)

    @property
    def pattern(self) -> str:
        """The message with its numbers blanked, so lines that differ only in an id or an address are one kind."""
        return _NUMBERS.sub("#", self.message)


def parse_log(text: str) -> list[Record]:
    """The records in ``slog2info -S -t`` output, oldest first (equal times keep the order they were printed in)."""
    records: list[Record] = []
    for line in text.splitlines():
        match = _RECORD.match(line)
        if match is None:
            if records and line.strip() and len(records[-1].message) < MAX_CONTINUATION:
                last = records[-1]
                records[-1] = Record(last.stamp, last.program, last.pid, last.severity, last.code, f"{last.message} / {line.strip()}")
            continue
        who = _PROCESS.match(match["process"])
        records.append(Record(
            match["stamp"], who["name"] if who else match["process"], int(who["pid"]) if who else 0,
            match["severity"].lower(), int(match["code"]), match["message"].strip()))
    return sorted(records, key=lambda r: r.key)  # sorted() is stable


def parse_cursor(value: str) -> tuple[str, int] | None:
    match = _CURSOR.match(value)
    return (match["stamp"], int(match["seen"])) if match else None


def make_cursor(records: list[Record]) -> str | None:
    """A cursor for the end of ``records`` (sorted oldest first): the last time and how many records share it."""
    if not records:
        return None
    last = records[-1].stamp
    return f"{last}#{sum(1 for r in records if r.stamp == last)}"


def after_cursor(records: list[Record], cursor: tuple[str, int]) -> list[Record]:
    """The records newer than the cursor: later times, plus any beyond the ones already seen at the cursor's time."""
    stamp, seen = cursor
    limit = order_key(stamp)
    newer: list[Record] = []
    skipped = 0
    for record in records:
        if record.key > limit:
            newer.append(record)
        elif record.key == limit:
            skipped += 1
            if skipped > seen:
                newer.append(record)
    return newer


def split_process(field_text: str) -> tuple[str, int]:
    """The program and process id in a listing's process column ("io_usb_otg.282643", "sshd_session.66342914..1")."""
    who = _PROCESS.match(field_text)
    return (who["name"], int(who["pid"])) if who else (field_text, 0)


# ---- a time window read on the target -----------------------------------------------------------------
# The window command (ssh.py, slog2info_window) lets the target's awk do the counting, because the log is mostly
# noise and a long window would not fit the output cap. It prints: "L <log line>" for each serious line in the
# window, "E <n>" for the serious lines before it, "C <n> <process> <severity>" for the other lines in it, and
# "T 1" when the serious lines were cut.
_START = re.compile(r"^(\d\d) (\d\d) (\d\d):(\d\d):(\d\d)$")
_YEAR = 2000  # the log has no year: any leap year does for working out a few minutes back from a time


def _to_datetime(month: int, day: int, h: int, m: int, s: int) -> datetime:
    return datetime(_YEAR, month, day, h, m, s)


def window_start(now: str, back_seconds: float) -> str | None:
    """The target's clock (``date '+%m %d %H:%M:%S'``) minus some seconds, in the form the window command takes."""
    match = _START.match(now.strip())
    if match is None:
        return None
    try:
        then = _to_datetime(*map(int, match.groups())) - timedelta(seconds=max(0.0, back_seconds))
    except ValueError:
        return None
    return then.strftime("%m %d %H:%M:%S")


def start_of_cursor(stamp: str) -> str | None:
    """The window start for a cursor: its time, to the second."""
    if stamp[:3] not in _MONTHS:
        return None
    return f"{_MONTHS.index(stamp[:3]) + 1:02d} {stamp[4:6]} {stamp[7:15]}"


def stamp_of_start(start: str, millis: str = "") -> str | None:
    """A window start as the log writes a time: "12 04 09:37:38" becomes "Dec 04 09:37:38"."""
    match = _START.match(start)
    return f"{_MONTHS[int(match[1]) - 1]} {match[2]} {match[3]}:{match[4]}:{match[5]}{millis}" if match else None


@dataclass
class Window:
    serious: list[Record] = field(default_factory=list)   # warnings and worse written in the window, oldest first
    earlier: int = 0                                       # serious lines before the window
    counts: dict[tuple[str, int, str], int] = field(default_factory=dict)  # (program, pid, severity) -> lines in the window
    cut: bool = False                                      # more serious lines than the target sent


def parse_window(text: str) -> Window:
    window = Window()
    serious_lines: list[str] = []
    for line in text.splitlines():
        tag, _, rest = line.partition(" ")
        if tag == "L":
            serious_lines.append(rest)
        elif tag == "E" and rest.strip().isdigit():
            window.earlier = int(rest)
        elif tag == "T":
            window.cut = rest.strip() == "1"
        elif tag == "C":
            parts = rest.split()
            if len(parts) == 3 and parts[0].isdigit() and parts[2].startswith("SLOG2_"):
                program, pid = split_process(parts[1])
                key = (program, pid, parts[2][6:].lower())
                window.counts[key] = window.counts.get(key, 0) + int(parts[0])
    window.serious = parse_log("\n".join(serious_lines))
    return window


def parse_clock_and_processes(text: str, start: str | None = None) -> tuple[str | None, set[int]]:
    """The target's clock (first line) and, when ``start`` is given, the ids of the processes that began before it.

    ``pidin`` gives a start time only to the minute ("Dec 03 12:06"), so a process counts as older only when its
    minute is before the minute of the window start: a program that began inside the window is never taken for an
    old service, and a service that started in that same minute (only at boot) is the one error that could happen.
    """
    lines = text.splitlines()
    clock = lines[0].strip() if lines and _START.match(lines[0].strip()) else None
    older: set[int] = set()
    begun = _START.match(start) if start else None
    if begun is None:
        return clock, older
    limit = (int(begun[1]), int(begun[2]), int(begun[3]), int(begun[4]))
    for row in lines[1:]:
        pid_text, _, started = row.partition(",")
        match = re.match(r"^\s*([A-Z][a-z]{2}) (\d\d) (\d\d):(\d\d)\s*$", started)
        if pid_text.strip().isdigit() and match and match[1] in _MONTHS:
            if (_MONTHS.index(match[1]) + 1, int(match[2]), int(match[3]), int(match[4])) < limit:
                older.add(int(pid_text))
    return clock, older


# ---- one ssh login that runs a program and reads the log afterwards (the run_timed_logged template) -------------------
PIDS_MARK, RUN_MARK, LOG_MARK = "@@qda-pids\n", "@@qda-run\n", "\n@@qda-log\n"


@dataclass
class Session:
    output: str            # what the program printed to stdout
    pids: set[int]         # the processes that existed before it started
    log: str | None        # the window command's output (see parse_window), or None when it did not arrive


def parse_session(text: str) -> Session | None:
    """Split the output of the run_timed_logged template, or None when it does not have the markers (an old target
    answer, or output cut by the output cap before the first marker).

    The shell prints the markers around the program, so the program's output is what lies after the first run marker
    and before the last log marker: a program that prints a marker itself cannot move the end of its own output.
    A cut that removes the log marker leaves the output and no log."""
    if not text.startswith(PIDS_MARK):
        return None
    head, found, rest = text[len(PIDS_MARK):].partition(RUN_MARK)
    if not found:
        return None
    pids = {int(line) for line in head.split() if line.isdigit()}
    end = rest.rfind(LOG_MARK)
    if end < 0:
        return Session(rest, pids, None)
    return Session(rest[:end], pids, rest[end + len(LOG_MARK):])
