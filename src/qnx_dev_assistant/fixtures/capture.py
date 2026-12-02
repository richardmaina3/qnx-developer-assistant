"""Capture real tool output into a scrubbed fixture. Raw output is never written to disk."""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any, Sequence

from ..qnx.replay import RecordingRunner
from ..qnx.runner import Runner
from ..qnx.ssh import TEMPLATES, ssh_argv, ssh_environment, ssh_run, target_alias, target_os_version
from .scrub import scrub_fixture

DEFAULT_TEMPLATES = ("echo_ok", "uname", "pidin", "pidin_info", "slog2info", "df", "mount")


async def capture_target(runner: Runner, templates: Sequence[str] = DEFAULT_TEMPLATES, alias: str | None = None,
                         max_lines: int = 200) -> dict[str, Any]:
    """Run fixed ssh templates on the target and return a scrubbed, verified fixture."""
    alias = alias or target_alias()
    for name in templates:
        spec = TEMPLATES.get(name)
        if spec is None or spec.slots:
            raise ValueError(f"template {name!r} is unknown or needs parameters; capturable: "
                             f"{sorted(n for n, t in TEMPLATES.items() if not t.slots)}")
    rec = RecordingRunner(runner, {"tool": "capture_fixture", "captured": datetime.date.today().isoformat()})
    for name in templates:
        await ssh_run(rec, name, alias=alias, timeout=60)
    for call in rec.calls:
        if call["argv"][-1] == "uname -a":
            if version := target_os_version(call["stdout"]):
                rec.meta["sdp_version"] = version
                rec.meta["target_os"] = "QNX"
    return scrub_fixture({"meta": rec.meta, "calls": rec.calls}, alias=alias, max_lines=max_lines)


# Failures that can be induced on the host without touching the target. Each entry is
# (extra ssh options, alias override, plain-words description of what was done).
FAILURE_SCENARIOS: dict[str, tuple[tuple[str, ...], str | None, str]] = {
    "mac_mismatch": (("-o", "MACs=umac-128-etm@openssh.com"), None,
                     "MAC list set to one that fails against the QNX 8.0 sshd (the Windows OpenSSH default)"),
    "no_usable_key": (("-o", "PubkeyAuthentication=no", "-o", "IdentityAgent=none"), None,
                      "public-key authentication switched off, so the target sees no usable key"),
    "target_unreachable": (("-o", "Port=2299"), None,
                           "connecting to a port where nothing listens, as when QEMU is not running"),
    "unknown_alias": ((), "qnx-no-such-alias", "an alias that is not defined in the SSH config"),
}
WINDOWS_OPENSSH = r"C:\Windows\System32\OpenSSH\ssh.exe"


async def capture_failures(runner: Runner, alias: str | None = None, max_lines: int = 200) -> dict[str, Any]:
    """Induce each failure in ``FAILURE_SCENARIOS`` and record what ssh really says.

    Windows OpenSSH is used when it is installed, because the MAC failure only happens with
    it. Each recorded call carries the argv the doctor itself runs (so tests can replay it
    directly), the scenario name, and in words how the failure was induced.
    """
    alias = alias or target_alias()
    exe = WINDOWS_OPENSSH if os.name == "nt" and os.path.exists(WINDOWS_OPENSSH) else "ssh"
    note = "ssh failures induced on the host with " + ("Windows OpenSSH" if exe != "ssh" else "the ssh on PATH")
    rec = RecordingRunner(runner, {"tool": "capture_fixture", "captured": datetime.date.today().isoformat(),
                                   "note": note + "; see each call's scenario and how"})
    await ssh_run(rec, "uname", alias=alias, timeout=30)  # the failures happen against this target; record its release
    if version := target_os_version(rec.calls[0]["stdout"]):
        rec.meta["sdp_version"] = version
        rec.meta["target_os"] = "QNX"
    calls = []
    for name, (options, alias_override, how) in FAILURE_SCENARIOS.items():
        argv = ssh_argv(alias_override or alias, "echo ok", "INFO")
        argv[0:1] = [exe]
        argv[len(argv) - 2:len(argv) - 2] = list(options)
        rec.calls.clear()
        await rec.run(argv, env=ssh_environment(), timeout=30)
        calls.append({**rec.calls[0], "argv": ssh_argv(alias, "echo ok", "INFO"), "scenario": name, "how": how})
    return scrub_fixture({"meta": rec.meta, "calls": calls}, alias=alias, max_lines=max_lines)


def write_fixture(fixture: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
