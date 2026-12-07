"""Shared pieces for the tests that replay a crash: a stand-in SDP folder and a replay runner that serves the real gdb output.

The fixtures hold what the target's ssh calls and the SDP's gdb really printed. gdb runs on a temporary core file whose
path differs on every run, so its call is matched by program name (ReplayRunner(by_program=...)). The SDP environment holds
a PATH with empty stand-ins for the two gdb programs: only their presence is looked at, the replay answers for them.
"""

import os
import stat
from pathlib import Path

from qnx_dev_assistant.qnx.gdb import GDB_NAMES
from qnx_dev_assistant.qnx.replay import ReplayRunner

GDB_PROGRAMS = tuple(GDB_NAMES.values())


def fake_sdp_env(folder: Path, programs: tuple[str, ...] = GDB_PROGRAMS) -> dict[str, str]:
    """An SDP environment whose PATH has stand-ins for the given programs."""
    bin_dir = folder / "sdp-bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    for name in programs:
        path = bin_dir / (name + (".exe" if os.name == "nt" else ""))
        path.write_bytes(b"")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return {"PATH": str(bin_dir), "QNX_TARGET": str(folder / "target"), "QNX_HOST": str(folder / "host")}


def replayer(calls: list[dict]) -> ReplayRunner:
    return ReplayRunner({"calls": calls}, by_program=GDB_PROGRAMS)
