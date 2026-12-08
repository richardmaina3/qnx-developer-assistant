"""qnx_new_project with the real SDP, then (with a running target) the templates it wrote, run with qnx_run.

Skipped without an SDP install; the target part also needs QNX_RUN_INTEGRATION=1. This is the success metric:
each template builds with no edits for both architectures and runs on the QEMU target printing what it should.
Everything happens in temporary folders, and the programs are removed from the target's /tmp afterwards.
"""

import asyncio
import os
import re
import tempfile
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv, ssh_environment
from qnx_dev_assistant.tools.core import build, new_project, run

HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()
HAVE_TARGET = os.environ.get("QNX_RUN_INTEGRATION") == "1"
NAMES = {"hello": "greeter", "message_passing": "pingpong", "resource_manager": "gadget", "realtime": "ticker"}
PROGRAMS = ["greeter", "pingpong_server", "pingpong_client", "gadget", "ticker"]

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAVE_SDP, reason="needs a QNX SDP install")]
target_only = pytest.mark.skipif(not HAVE_TARGET, reason="set QNX_RUN_INTEGRATION=1 with a running target")


@pytest.fixture(scope="module")
def made():
    """Each template written and built by the tool, in one temporary workspace."""
    with tempfile.TemporaryDirectory(prefix="qda-newproject-") as tmp:
        workspace = Path(tmp)
        context = ToolContext(CommandRunner(), workspace=workspace)
        results = {template: asyncio.run(new_project.make(context)(template=template, name=name)) for template, name in NAMES.items()}
        yield workspace, results


@pytest.mark.parametrize("template", sorted(NAMES))
def test_each_template_builds_for_both_architectures_with_no_edits_and_no_warnings(made, template):
    workspace, results = made
    out = results[template]
    assert out["status"] == "ok" and out["built_for"] == "x86_64 and aarch64le", out
    context = ToolContext(CommandRunner(), workspace=workspace)
    for entry in out["projects"]:
        assert entry["built"] is True
        clean = asyncio.run(build.make(context)(project=entry["project"], clean=True))  # a full rebuild, to see its warnings
        assert clean["status"] == "ok" and [b["arch"] for b in clean["builds"]] == ["x86_64", "aarch64le"], clean
        for item in clean["builds"]:
            assert item["ok"] and "warnings" not in item and item["binaries"][0]["bytes"] > 5000, item


# ---- on the target ---------------------------------------------------------------------------------
def direct(command, timeout=30):
    return asyncio.run(CommandRunner().run(ssh_argv("qnx-qemu", command), env=ssh_environment(),
                                           cwd=tempfile.gettempdir(), timeout=timeout))


@pytest.fixture
def clean_target():
    def wipe():
        for name in PROGRAMS:
            direct(f"slay -Q -s KILL {name}")
        direct(" ".join(["rm -f", *(f"/tmp/{n} /tmp/{n}.log" for n in PROGRAMS)]))
    wipe()
    yield
    wipe()


def tool(workspace):
    return run.make(ToolContext(CommandRunner(), workspace=workspace))


@target_only
def test_hello_prints_its_greeting_and_the_target_it_runs_on_and_rejects_extra_arguments(made, clean_target):
    workspace, _ = made
    out = asyncio.run(tool(workspace)(binary="greeter/nto/x86_64/o/greeter", args=["world"], timeout_s=10))
    assert out["status"] == "ok" and out["exit_code"] == 0
    assert re.fullmatch(r"greeter: hello, world\ngreeter: process \d+ on QNX 8\.\d+\.\d+ \(x86pc\)", out["stdout"]), out["stdout"]
    wrong = asyncio.run(tool(workspace)(binary="greeter/nto/x86_64/o/greeter", args=["a", "b"], timeout_s=10))
    assert wrong["exit_code"] == 2 and wrong["stderr"] == "usage: greeter [who]"


@target_only
def test_the_message_passing_pair_exchanges_a_message_and_the_client_is_blocked_while_the_server_delays(made, clean_target):
    workspace, _ = made
    started = asyncio.run(tool(workspace)(binary="pingpong_server/nto/x86_64/o/pingpong_server", timeout_s=30, background=True))
    assert started["status"] == "running" and 'ready as "pingpong"' in started["output"]
    reply = asyncio.run(tool(workspace)(binary="pingpong_client/nto/x86_64/o/pingpong_client", args=["hi"], timeout_s=10))
    assert reply["status"] == "ok" and reply["stdout"] == 'pingpong_client: reply "pong: hi"'
    assert "RECEIVE" in direct("pidin | grep pingpong_server").stdout  # an idle server waits in MsgReceive


@target_only
def test_the_resource_manager_serves_its_device_for_reading_and_writing(made, clean_target):
    workspace, _ = made
    started = asyncio.run(tool(workspace)(binary="gadget/nto/x86_64/o/gadget", timeout_s=60, background=True))
    assert started["status"] == "running" and "serving /dev/gadget" in started["output"]
    assert direct("cat /dev/gadget").stdout == "hello from gadget\n"
    assert direct("echo brand new text > /dev/gadget").returncode == 0
    assert direct("cat /dev/gadget").stdout == "brand new text\n"
    assert int(direct("echo " + "x" * 200 + " > /dev/gadget; cat /dev/gadget | wc -c").stdout) == 128  # the device holds at most 128 bytes
    direct("slay -Q -s KILL gadget")
    assert direct("ls /dev/gadget").returncode != 0  # the path goes away with the program that served it


@target_only
def test_the_realtime_program_prints_its_figures_and_a_higher_priority_keeps_its_tail_shorter(made, clean_target):
    workspace, _ = made
    binary = "ticker/nto/x86_64/o/ticker"
    figures = re.compile(r"ticker: (\d+) wake-ups, lateness in microseconds: median (\d+), p99 (\d+), max (\d+), missed (\d+)")
    p99 = {}
    for priority in (60, 5):
        out = asyncio.run(tool(workspace)(binary=binary, args=[str(priority), "10", "2"], timeout_s=20))
        header, result = out["stdout"].splitlines()
        assert out["exit_code"] == 0 and f"periodic thread at priority {priority}, every 10 ms for 2 s, against 2 busy threads at priority 5" in header
        match = figures.fullmatch(result)
        assert match and int(match.group(1)) == 200, result
        p99[priority] = int(match.group(3))
    assert p99[60] < p99[5], p99   # emulated: only the ordering is claimed, not the microseconds
    quiet = asyncio.run(tool(workspace)(binary=binary, args=["60", "10", "1", "noload"], timeout_s=20))
    assert "with no busy threads" in quiet["stdout"] and "against" not in quiet["stdout"]


@target_only
@pytest.mark.parametrize("args", [["0"], ["64"], ["x"], ["60", "0"], ["60", "1001"], ["60", "10", "0"], ["60", "10", "61"], ["60", "10", "2", "maybe"],
                                   ["60", "10", "2", "load", "more"], ["-h"], ["6x"], ["60", "10", "2.5"]])
def test_the_realtime_program_refuses_arguments_outside_its_ranges_with_its_usage_and_status_2(made, clean_target, args):
    workspace, _ = made
    out = asyncio.run(tool(workspace)(binary="ticker/nto/x86_64/o/ticker", args=args, timeout_s=10))
    assert out["exit_code"] == 2 and out["stderr"] == "usage: ticker [priority 1-63] [period_ms 1-1000] [seconds 1-60] [load|noload]" and "stdout" not in out


@target_only
def test_qnx_processes_shows_the_periodic_thread_above_the_busy_threads(made, clean_target):
    from qnx_dev_assistant.tools.core import processes
    workspace, _ = made
    context = ToolContext(CommandRunner(), workspace=workspace)
    started = asyncio.run(run.make(context)(binary="ticker/nto/x86_64/o/ticker", args=["60", "10", "20"], timeout_s=30, background=True))
    assert started["status"] == "running"
    seen = asyncio.run(processes.make(context)(name="ticker"))
    text = str(seen["processes"])
    assert "ticker" in text and "60r" in text and "5r" in text, text
