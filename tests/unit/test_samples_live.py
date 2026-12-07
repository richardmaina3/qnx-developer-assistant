"""Build the samples with the real SDP, then (with a running target) run them with qnx_run.

Skipped without an SDP install; the target part also needs QNX_RUN_INTEGRATION=1. Everything happens in
temporary folders, and the programs are removed from the target's /tmp afterwards.
"""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv, ssh_environment
from qnx_dev_assistant.tools.core import build, logs, processes, run

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "target" / "samples"
PROJECTS = ["run_modes", "message_server", "message_client", "log_writer"]
HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()
HAVE_TARGET = os.environ.get("QNX_RUN_INTEGRATION") == "1"

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAVE_SDP, reason="needs a QNX SDP install")]


def copy_without_build_products(name, destination):
    shutil.copytree(SAMPLES / name, destination / name)
    for makefile in (destination / name).glob("nto/*/*/Makefile"):
        for item in makefile.parent.iterdir():
            if item.is_file() and item.name != "Makefile":
                item.unlink()


@pytest.fixture(scope="module")
def built():
    """The three samples, built for both architectures in a temporary workspace."""
    with tempfile.TemporaryDirectory(prefix="qda-samples-") as tmp:
        workspace = Path(tmp)
        results = {}
        for name in PROJECTS:
            copy_without_build_products(name, workspace)
            ctx = ToolContext(CommandRunner(), workspace=workspace)
            results[name] = asyncio.run(build.make(ctx)(project=name))
        yield workspace, results


@pytest.mark.parametrize("name", PROJECTS)
def test_each_sample_builds_for_both_architectures_without_a_warning(built, name):
    _, results = built
    out = results[name]
    assert out["status"] == "ok", out
    assert [b["arch"] for b in out["builds"]] == ["x86_64", "aarch64le"]
    for item in out["builds"]:
        assert item["ok"] and "warnings" not in item and item["binaries"][0]["bytes"] > 5000


# ---- on the target ---------------------------------------------------------------
target_only = pytest.mark.skipif(not HAVE_TARGET, reason="set QNX_RUN_INTEGRATION=1 with a running target")


def direct(command, timeout=30):
    return asyncio.run(CommandRunner().run(ssh_argv("qnx-qemu", command), env=ssh_environment(),
                                           cwd=tempfile.gettempdir(), timeout=timeout))


@pytest.fixture
def clean_target():
    def wipe():
        for name in PROJECTS:
            direct(f"slay -Q -s KILL {name}")
        direct(" ".join(["rm -f", *(f"/tmp/{n} /tmp/{n}.log" for n in PROJECTS)]))
    wipe()
    yield
    wipe()


def tool(workspace):
    return run.make(ToolContext(CommandRunner(), workspace=workspace))


@target_only
def test_size_exit_code_and_output_match_a_direct_ssh_run(built, clean_target):
    workspace, _ = built
    binary = "run_modes/nto/x86_64/o/run_modes"
    local = (workspace / binary).stat().st_size
    for mode, code in (("ok", 0), ("fail", 3)):
        out = asyncio.run(tool(workspace)(binary=binary, args=[mode], timeout_s=10))
        again = direct(f"/tmp/run_modes {mode}")
        assert out["bytes"] == local == int(direct("ls -l /tmp/run_modes").stdout.split()[4])
        assert out["exit_code"] == again.returncode == code
        assert out.get("stdout", "") == again.stdout.strip() and out.get("stderr", "") == again.stderr.strip()


@target_only
def test_a_hang_is_ended_by_the_target_within_its_limit_and_nothing_is_left_running(built, clean_target):
    workspace, _ = built
    out = asyncio.run(tool(workspace)(binary="run_modes/nto/x86_64/o/run_modes", args=["hang"], timeout_s=2))
    assert out["timed_out"] and out["exit_code"] == 137 and 2 <= out["seconds"] < 2 + run.BACKSTOP_S
    assert out["stdout"] == "run_modes: waiting to be stopped"
    assert direct("slay -p run_modes").stdout.strip() == ""
    silent = asyncio.run(tool(workspace)(binary="run_modes/nto/x86_64/o/run_modes", args=["silent_hang"], timeout_s=2))
    assert silent["timed_out"] and "stdout" not in silent and "setvbuf" in silent["hint"]


@target_only
def test_a_server_runs_in_the_background_while_a_client_gets_its_reply(built, clean_target):
    workspace, _ = built
    started = asyncio.run(tool(workspace)(binary="message_server/nto/x86_64/o/message_server", timeout_s=20, background=True))
    assert started["status"] == "running" and started["pids"] and "ready" in started["output"]
    reply = asyncio.run(tool(workspace)(binary="message_client/nto/x86_64/o/message_client", args=["hello"], timeout_s=10))
    assert reply["status"] == "ok" and reply["stdout"] == 'message_client: reply "pong: hello"'
    states = direct("pidin | grep -E 'message_server'").stdout
    assert "RECEIVE" in states  # an idle server waits in MsgReceive


@target_only
def test_an_idle_server_is_receive_blocked_and_a_waiting_client_is_reply_blocked_on_its_pid(built, clean_target):
    workspace, _ = built
    context = ToolContext(CommandRunner(), workspace=workspace)
    # the server holds each reply for 12 s, longer than starting the client and listing the processes take
    asyncio.run(run.make(context)(binary="message_server/nto/x86_64/o/message_server", args=["12000"], timeout_s=60, background=True))
    idle = asyncio.run(processes.make(context)())
    server = next(p for p in idle["processes"] if p["name"] == "message_server")
    assert server["threads"][0]["state"] == "RECEIVE" and idle["explain"][0].startswith("RECEIVE:")

    asyncio.run(run.make(context)(binary="message_client/nto/x86_64/o/message_client", args=["x"], timeout_s=60, background=True))
    waiting = asyncio.run(processes.make(context)())
    client = next(p for p in waiting["processes"] if p["name"] == "message_client")
    thread = client["threads"][0]
    assert thread["state"] == "REPLY" and thread["waiting_on"] == f"message_server (pid {server['pid']})"
    assert any(e.startswith("REPLY:") for e in waiting["explain"])


def test_a_program_ended_by_a_signal_gets_its_exit_status_explained_and_a_status_no_signal_makes_does_not(built, clean_target):
    workspace, _ = built
    binary = "run_modes/nto/x86_64/o/run_modes"
    crashed = asyncio.run(tool(workspace)(binary=binary, args=["signal", "11"], timeout_s=5))
    assert crashed["exit_code"] == 139 and crashed["stdout"] == "run_modes: raising signal 11"
    assert crashed["hints"][0]["cause"].startswith("Exit 139 = 128 + 11: ended by signal 11 (SIGSEGV)")
    ignored = asyncio.run(tool(workspace)(binary=binary, args=["signal", "18"], timeout_s=5))
    assert ignored["exit_code"] == 0 and "hints" not in ignored    # SIGCHLD is ignored: the program carries on
    assert direct("/tmp/run_modes signal 6").returncode == 134    # the status a shell on the target itself reports


def test_a_program_that_fails_silently_returns_its_reason_from_the_log_in_the_same_call(built, clean_target):
    workspace, _ = built
    out = asyncio.run(tool(workspace)(binary="log_writer/nto/x86_64/o/log_writer", args=["fail"], timeout_s=10))
    assert out["exit_code"] == 1 and "stdout" not in out and "stderr" not in out
    assert [(l["severity"], l["code"]) for l in out["log"]["lines"]] == [("error", 7), ("critical", 7)]
    assert "cannot open /etc/log_writer.conf" in out["log"]["lines"][0]["msg"]
    worked = asyncio.run(tool(workspace)(binary="log_writer/nto/x86_64/o/log_writer", args=["ok"], timeout_s=10))
    assert worked["exit_code"] == 0 and "log" not in worked   # info lines only: nothing to report


def test_the_object_file_the_compiler_leaves_beside_a_program_is_refused_and_the_program_is_suggested(built):
    workspace, _ = built
    out = asyncio.run(run.make(ToolContext(CommandRunner(), workspace=workspace))(binary="run_modes/nto/x86_64/o/run_modes.o"))
    assert out["status"] == "error" and "is an object file" in out["problem"]  # refused before any ssh: no target needed
    assert out["fix"] == "Pass run_modes/nto/x86_64/o/run_modes instead: it is the linked program."


NOISE = ("iousb0", "usbdi", "io_usb_otg", "io_sock", "devb_eide", "sshd")


def run_log_writer(workspace, *args, background=False, seconds=20):
    context = ToolContext(CommandRunner(), workspace=workspace)
    result = asyncio.run(run.make(context)(binary="log_writer/nto/x86_64/o/log_writer", args=list(args), timeout_s=seconds, background=background))
    return context, result


@target_only
def test_a_program_that_fails_and_says_why_only_in_the_log_has_its_reason_returned_without_the_noise(built, clean_target):
    workspace, _ = built
    context, ran = run_log_writer(workspace, "fail")
    assert ran["status"] == "failed" and ran["exit_code"] == 1 and "stdout" not in ran and "stderr" not in ran
    out = asyncio.run(logs.make(context)())
    assert [(e["severity"], e["program"]) for e in out["lines"]] == [("error", "log_writer"), ("critical", "log_writer")]
    assert "cannot open /etc/log_writer.conf" in out["lines"][0]["msg"] and out["also_logged"] == "log_writer: 1 info"
    assert not any(word in str(out) for word in NOISE) and out["window"].startswith("since the last qnx_run")


@target_only
def test_a_program_that_worked_reads_clean_and_a_crash_leaves_no_warning_but_shows_how_far_it_got(built, clean_target):
    workspace, _ = built
    context, ran = run_log_writer(workspace, "ok")
    assert ran["status"] == "ok" and ran["stdout"] == "log_writer: processed 128 samples"
    out = asyncio.run(logs.make(context)())
    assert out["message"] == "no warning or error was logged in this window" and out["also_logged"] == "log_writer: 3 info"
    assert not any(word in str(out) for word in NOISE)
    context, crashed = run_log_writer(workspace, "crash")
    assert crashed["exit_code"] == 139 and crashed["stdout"] == "log_writer: reading"
    out = asyncio.run(logs.make(context)())
    # a crash leaves no warning; the program's one info line may already be gone, because reading the core adds ssh logins
    # (V59: slogger2 can drop a finished program's lines after a few logins), so it is shown only if it is still there
    assert out["message"] == "no warning or error was logged in this window" and out.get("also_logged") in (None, "log_writer: 1 info")
    assert crashed["crash"]["frames"][0]["fn"] == "run_crash"   # the evidence of the crash is in the run's own result


@target_only
def test_a_background_programs_pid_finds_its_lines_and_the_cursor_gives_only_newer_ones(built, clean_target):
    import time
    from qnx_dev_assistant.qnx.slog2 import after_cursor, parse_cursor, parse_log
    workspace, _ = built
    context, started = run_log_writer(workspace, "300", background=True, seconds=60)
    assert started["status"] == "running" and len(started["pids"]) == 1
    by_pid = asyncio.run(logs.make(context)(pid=started["pids"][0]))
    assert {e["pid"] for e in by_pid["lines"]} == {started["pids"][0]}
    assert any(e["msg"] == "log_writer: seeded error, code 42" for e in by_pid["lines"])
    first = asyncio.run(logs.make(context)())
    assert any(e["msg"] == "log_writer: seeded error, code 42" for e in first["lines"]) and "iousb0" not in str(first)
    time.sleep(1.5)
    second = asyncio.run(logs.make(context)(since=first["cursor"]))
    assert second["lines"] and all(e["at"] >= first["cursor"].split("#")[0] for e in second["lines"])
    assert not any(e["msg"].startswith(("log_writer: seeded", "log_writer: started")) for e in second["lines"])
    raw = [r for r in parse_log(direct("slog2info -S -t | grep log_writer").stdout) if r.pid == started["pids"][0] and r.rank <= 3]
    written_since = len(after_cursor(raw, parse_cursor(first["cursor"])))  # read a moment later, so it can only be larger
    assert 1 <= sum(e.get("count", 1) for e in second["lines"]) <= written_since
