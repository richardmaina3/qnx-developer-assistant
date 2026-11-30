"""Capture real tool output into a scrubbed fixture. Raw output is never written to disk."""

from __future__ import annotations

import datetime
import json
import re
from pathlib import Path
from typing import Any, Sequence

from ..qnx.replay import RecordingRunner
from ..qnx.runner import Runner
from ..qnx.ssh import TEMPLATES, ssh_run, target_alias
from .scrub import scrub_fixture

DEFAULT_TEMPLATES = ("echo_ok", "uname", "pidin", "pidin_info", "slog2info", "df", "mount")
_VERSION = re.compile(r"^QNX\s+\S+\s+(\d+\.\d+\.\d+)\b")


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
            m = _VERSION.match(call["stdout"].strip())
            if m:
                rec.meta["sdp_version"] = m.group(1)
                rec.meta["target_os"] = "QNX"
    return scrub_fixture({"meta": rec.meta, "calls": rec.calls}, alias=alias, max_lines=max_lines)


def write_fixture(fixture: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
