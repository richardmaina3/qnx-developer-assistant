"""Backlog V44: cancelling a real SDP build must not leave make, qcc or the compiler running."""

import asyncio
import os
import subprocess
import time
import uuid

import pytest

from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.runner import CommandRunner

HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()


# A large generated source so each compile takes seconds: a surviving compiler is then easy to see.
HEAVY_SOURCE = "".join(f"int f{i}(int x){{int y=x*{i}+{i % 7};for(int k=0;k<{i % 5 + 2};k++)y+=k*x;return y;}}\n"
                       for i in range(8000)) + "int main(void){return f1(2)&1;}\n"


def processes_mentioning(marker: str) -> list[str]:
    ps = f"Get-CimInstance Win32_Process | Where-Object {{ $_.CommandLine -like '*{marker}*' -and $_.ProcessId -ne $PID }} | ForEach-Object {{ $_.Name }}"
    out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=60).stdout
    return [line.strip() for line in out.splitlines() if line.strip()]


@pytest.mark.integration
@pytest.mark.skipif(os.name != "nt" or not HAVE_SDP, reason="needs the Windows SDP install")
def test_timeout_during_a_real_build_kills_make_and_the_compiler(tmp_path):
    marker = f"qdaprobe{uuid.uuid4().hex[:8]}"
    (tmp_path / f"{marker}.c").write_text(HEAVY_SOURCE)
    steps = "".join(f"\tqcc -Vgcc_ntox86_64 -O2 -o {marker}_{i} {marker}.c\n" for i in range(3))
    (tmp_path / "Makefile").write_text("all:\n" + steps)
    runner = CommandRunner()
    env = asyncio.run(sdp_env.capture_sdp_env(runner))
    make = sdp_env.find_tool(env, "make")
    assert make

    killed = None
    for timeout in (1.0, 0.6, 1.6):
        result = asyncio.run(runner.run([make], cwd=tmp_path, env=env, timeout=timeout))
        if result.timed_out:
            killed = result
            break
    if killed is None:
        pytest.skip("the build always finished before the timeout on this machine")

    time.sleep(1.5)
    assert processes_mentioning(marker) == [], "a build process survived the kill"
