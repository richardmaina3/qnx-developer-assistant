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
from dataclasses import dataclass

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
