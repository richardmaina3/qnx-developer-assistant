"""Capture the QNX SDP environment once, then run every tool directly with it.

The SDP ships an environment script (``qnxsdp-env.bat`` on Windows, ``qnxsdp-env.sh``
elsewhere). A batch file counts as a shell, so this is the one place that is allowed to
start one: from a configured, validated path (``QNX_SDP_ROOT`` or ``~/qnx800``), never
from a tool argument. The resulting variables are then passed to ``make``, ``qcc`` and the
other tools run directly through the command runner.
"""

from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Mapping

from .runner import Runner, RunnerError

_BAD_CHARS = set('&|<>^%"\'`!;$()\r\n')


class SdpNotFound(RunnerError):
    """The SDP or its environment script was not found at the configured location."""


def sdp_root(environ: Mapping[str, str] | None = None) -> Path:
    env = environ if environ is not None else os.environ
    return Path(env["QNX_SDP_ROOT"]) if env.get("QNX_SDP_ROOT") else Path.home() / "qnx800"


def env_script(root: Path) -> Path:
    name = "qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh"
    script = root / name
    if not script.is_file():
        raise SdpNotFound(
            f"{name} not found in {root}. Install QNX SDP 8.0 or set QNX_SDP_ROOT to its install folder."
        )
    if bad := _BAD_CHARS & set(str(script)):
        raise SdpNotFound(f"the SDP path contains characters that are not allowed: {''.join(sorted(bad))!r}")
    return script


def parse_env(text: str, sep: str = "\n") -> dict[str, str]:
    env: dict[str, str] = {}
    for line in text.split(sep):
        line = line.rstrip("\r")
        key, eq, value = line.partition("=")
        if eq and key and not key.startswith("="):
            env[key] = value
    return env


async def capture_sdp_env(runner: Runner, root: Path | None = None, timeout: float = 60.0) -> dict[str, str]:
    script = env_script(root or sdp_root())
    if os.name == "nt":
        argv = ["cmd.exe", "/d", "/c", "call", str(script), ">nul", "&&", "set"]
        sep = "\n"
    else:
        argv = ["bash", "-c", 'source "$1" >/dev/null 2>&1 && env -0', "_", str(script)]
        sep = "\0"
    result = await runner.run(argv, timeout=timeout, allow_shell=True)
    env = parse_env(result.stdout, sep)
    if not result.ok or "QNX_TARGET" not in env:
        raise SdpNotFound("running the SDP environment script did not set QNX_TARGET; is the SDP install complete?")
    return env


def find_tool(env: Mapping[str, str], name: str) -> str | None:
    """Locate a tool such as ``qcc`` or ``make`` on the captured SDP PATH."""
    path = env.get("PATH") or env.get("Path")
    return shutil.which(name, path=path)


def sdp_version(env: Mapping[str, str]) -> str | None:
    """The SDP release (such as ``8.0``) from the version header under ``QNX_TARGET``."""
    target = env.get("QNX_TARGET")
    if not target:
        return None
    try:
        text = (Path(target) / "usr" / "include" / "sys" / "nto_version.h").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    match = re.search(r"#define\s+_NTO_VERSION\s+(\d+)", text)
    if not match:
        return None
    number = int(match.group(1))  # the release times 100, for example 800 for 8.0
    return f"{number // 100}.{number % 100 // 10}"
