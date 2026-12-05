"""Reading the target's ``pidin`` listing.

The ``pidin_table`` template asks for one row per thread: ``pid,tid,prio,STATE,Blocked,path``. Names
come last and are not cut, an empty ``Blocked`` stays an empty field, and a comma-separated row cannot
be misread the way the default column layout can. Everything here is text from the target: it is parsed,
never trusted (the tool sanitises names before returning them).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Thread:
    pid: int
    tid: int
    prio: str       # priority and scheduling policy letter, for example "10r"
    state: str      # RECEIVE, REPLY, NANOSLEEP, ...
    blocked: str    # what it waits on: a channel for RECEIVE, a process id for SEND and REPLY, an address, or ""
    path: str       # the program as pidin shows it, for example "tmp/message_server"

    @property
    def name(self) -> str:
        return self.path.rsplit("/", 1)[-1]


def parse_table(text: str) -> list[Thread]:
    """The threads in ``pidin_table`` output; the header and any row that does not fit are skipped."""
    threads: list[Thread] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",", 5)]
        if len(parts) != 6 or not (parts[0].isdigit() and parts[1].isdigit()):
            continue
        threads.append(Thread(int(parts[0]), int(parts[1]), parts[2], parts[3], parts[4], parts[5]))
    return threads
