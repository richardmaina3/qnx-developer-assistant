"""The tools against both real targets: x86_64 (QNX_TARGET_ALIAS) and aarch64le (QNX_TARGET_ALIAS_AARCH64).

Skipped without an SDP install, without QNX_RUN_INTEGRATION=1, or without QNX_TARGET_ALIAS_AARCH64 set to the ssh alias
of a running aarch64le target. Programs run from temporary workspaces and are removed from the targets' /tmp afterwards.
"""

import asyncio
import os
import re
import shutil
import tempfile
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv, ssh_environment, target_aliases
from qnx_dev_assistant.tools.core import build, doctor, logs, new_project, processes, run

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "target" / "samples"
PROJECTS = ["run_modes", "message_server", "message_client", "log_writer"]
HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()
HAVE_TARGETS = os.environ.get("QNX_RUN_INTEGRATION") == "1" and bool(os.environ.get("QNX_TARGET_ALIAS_AARCH64"))

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAVE_SDP, reason="needs a QNX SDP install"),
              pytest.mark.skipif(not HAVE_TARGETS, reason="set QNX_RUN_INTEGRATION=1 and QNX_TARGET_ALIAS_AARCH64 with both targets running")]
ARM = "nto/aarch64/o-le"
X86 = "nto/x86_64/o"


def alias(arch):
    return target_aliases(dict(os.environ))[arch]


def direct(arch, command, timeout=30):
    return asyncio.run(CommandRunner().run(ssh_argv(alias(arch), command), env=ssh_environment(), cwd=tempfile.gettempdir(), timeout=timeout))


def context(workspace):
    return ToolContext(CommandRunner(), environ=dict(os.environ), workspace=workspace)


def copy_without_build_products(name, destination):
    shutil.copytree(SAMPLES / name, destination / name)
    for makefile in (destination / name).glob("nto/*/*/Makefile"):
        for item in makefile.parent.iterdir():
            if item.is_file() and item.name != "Makefile":
                item.unlink()


@pytest.fixture(scope="module")
def built():
    with tempfile.TemporaryDirectory(prefix="qda-arch-") as tmp:
        workspace = Path(tmp)
        for name in PROJECTS:
            copy_without_build_products(name, workspace)
            assert asyncio.run(build.make(context(workspace))(project=name))["status"] == "ok"
        yield workspace


@pytest.fixture
def clean_targets():
    def wipe():
        for arch in ("x86_64", "aarch64le"):
            for name in PROJECTS + ["greeter", "pingpong_server", "pingpong_client", "gadget", "ticker"]:
                direct(arch, f"slay -Q -s KILL {name}")
            direct(arch, "rm -f " + " ".join(f"/tmp/{n} /tmp/{n}.log" for n in PROJECTS + ["greeter", "pingpong_server", "pingpong_client", "gadget", "ticker"]))
    wipe()
    yield
    wipe()


def test_the_doctor_checks_both_targets_and_names_each_ones_release(built):
    out = asyncio.run(doctor.make(context(built))())
    assert out["status"] == "ok" and "target_aarch64" in out["passed"], out
    assert out["info"]["target_aarch64"].endswith("aarch64le") and out["info"]["target"].startswith("QNX 8.")


def test_the_two_targets_are_different_architectures_and_the_programs_are_built_for_each():
    assert "aarch64le" in direct("aarch64le", "uname -a").stdout and "aarch64le" not in direct("x86_64", "uname -a").stdout


def test_a_program_runs_on_the_target_of_its_own_architecture_with_the_same_result(built, clean_targets):
    ctx = context(built)
    for arch, folder in (("x86_64", X86), ("aarch64le", ARM)):
        out = asyncio.run(run.make(ctx)(binary=f"run_modes/{folder}/run_modes", args=["fail"], timeout_s=10))
        assert out["exit_code"] == 3 and out["stderr"] == "run_modes: failing on purpose" and ctx.last_arch == arch
        crashed = asyncio.run(run.make(ctx)(binary=f"run_modes/{folder}/run_modes", args=["signal", "11"], timeout_s=10))
        assert crashed["exit_code"] == 139 and "SIGSEGV" in crashed["hints"][0]["cause"]
        assert direct(arch, "ls -l /tmp/run_modes").stdout.split()[4] == str((built / "run_modes" / folder / "run_modes").stat().st_size)


def test_a_program_that_fails_silently_returns_its_reason_from_the_log_on_either_target(built, clean_targets):
    ctx = context(built)
    for folder in (X86, ARM):
        out = asyncio.run(run.make(ctx)(binary=f"log_writer/{folder}/log_writer", args=["fail"], timeout_s=10))
        assert out["exit_code"] == 1 and "stdout" not in out
        assert [(l["severity"], l["code"]) for l in out["log"]["lines"]] == [("error", 7), ("critical", 7)]


def test_the_message_passing_pair_works_on_the_aarch64_target_and_qnx_processes_shows_the_blocked_server(built, clean_targets):
    ctx = context(built)
    server = asyncio.run(run.make(ctx)(binary=f"message_server/{ARM}/message_server", timeout_s=30, background=True))
    assert server["status"] == "running"
    reply = asyncio.run(run.make(ctx)(binary=f"message_client/{ARM}/message_client", args=["hello"], timeout_s=10))
    assert reply["status"] == "ok" and reply["stdout"] == 'message_client: reply "pong: hello"'
    seen = asyncio.run(processes.make(ctx)(name="message_server"))   # no arch: the last run was on aarch64le
    assert seen["arch"] == "aarch64le" and "RECEIVE" in str(seen["processes"])
    other = asyncio.run(processes.make(ctx)(name="message_server", arch="x86_64"))
    assert other["arch"] == "x86_64" and not other["processes"]   # nothing of ours runs on the x86_64 target


def test_the_log_tool_reads_the_target_the_last_run_used_and_the_other_on_request(built, clean_targets):
    ctx = context(built)
    asyncio.run(run.make(ctx)(binary=f"log_writer/{ARM}/log_writer", args=["fail"], timeout_s=10))
    here = asyncio.run(logs.make(ctx)())
    assert here["arch"] == "aarch64le" and any("cannot open /etc/log_writer.conf" in l["msg"] for l in here["lines"])
    there = asyncio.run(logs.make(ctx)(arch="x86_64"))
    assert there["arch"] == "x86_64" and not any("log_writer" in l.get("program", "") for l in there.get("lines", []))


def test_a_program_built_for_aarch64_is_refused_when_only_the_x86_64_target_is_set_up(built):
    env = {k: v for k, v in os.environ.items() if k != "QNX_TARGET_ALIAS_AARCH64"}
    out = asyncio.run(run.make(ToolContext(CommandRunner(), environ=env, workspace=built))(binary=f"run_modes/{ARM}/run_modes"))
    assert out["status"] == "error" and "QNX_TARGET_ALIAS_AARCH64" in out["fix"]


# ---- the templates, on both targets ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def made():
    with tempfile.TemporaryDirectory(prefix="qda-arch-new-") as tmp:
        workspace = Path(tmp)
        results = {t: asyncio.run(new_project.make(context(workspace))(template=t, name=n))
                   for t, n in (("hello", "greeter"), ("message_passing", "pingpong"), ("resource_manager", "gadget"), ("realtime", "ticker"))}
        yield workspace, results


def test_each_new_project_names_its_aarch64_binary_and_it_exists(made):
    workspace, results = made
    for out in results.values():
        assert out["status"] == "ok"
        for entry in out["projects"]:
            assert (workspace / entry["binary_aarch64"]).is_file() and "/nto/aarch64/o-le/" in entry["binary_aarch64"]


def test_the_hello_template_prints_the_machine_it_runs_on_for_each_target(made, clean_targets):
    workspace, results = made
    ctx = context(workspace)
    x86 = asyncio.run(run.make(ctx)(binary=results["hello"]["projects"][0]["binary"], args=["world"], timeout_s=10))
    arm = asyncio.run(run.make(ctx)(binary=results["hello"]["projects"][0]["binary_aarch64"], args=["world"], timeout_s=10))
    assert re.fullmatch(r"greeter: hello, world\ngreeter: process \d+ on QNX 8\.\d+\.\d+ \(x86pc\)", x86["stdout"]), x86["stdout"]
    assert re.fullmatch(r"greeter: hello, world\ngreeter: process \d+ on QNX 8\.\d+\.\d+ \(QEMU_virt\)", arm["stdout"]), arm["stdout"]


def test_the_message_passing_template_works_on_the_aarch64_target(made, clean_targets):
    workspace, results = made
    ctx = context(workspace)
    server, client = results["message_passing"]["projects"]
    started = asyncio.run(run.make(ctx)(binary=server["binary_aarch64"], timeout_s=30, background=True))
    assert started["status"] == "running" and 'ready as "pingpong"' in started["output"]
    reply = asyncio.run(run.make(ctx)(binary=client["binary_aarch64"], args=["hi"], timeout_s=10))
    assert reply["stdout"] == 'pingpong_client: reply "pong: hi"'


def test_the_resource_manager_template_serves_its_device_on_the_aarch64_target(made, clean_targets):
    workspace, results = made
    started = asyncio.run(run.make(context(workspace))(binary=results["resource_manager"]["projects"][0]["binary_aarch64"], timeout_s=60, background=True))
    assert started["status"] == "running" and "serving /dev/gadget" in started["output"]
    assert direct("aarch64le", "cat /dev/gadget").stdout == "hello from gadget\n"
    assert direct("aarch64le", "echo brand new text > /dev/gadget").returncode == 0
    assert direct("aarch64le", "cat /dev/gadget").stdout == "brand new text\n"
    direct("aarch64le", "slay -Q -s KILL gadget")
    assert direct("aarch64le", "ls /dev/gadget").returncode != 0


def test_the_realtime_template_shows_a_higher_priority_waking_closer_to_its_due_time_on_each_target(made, clean_targets):
    workspace, results = made
    ctx = context(workspace)
    entry = results["realtime"]["projects"][0]
    figures = re.compile(r"(\d+) wake-ups, lateness in microseconds: median (\d+), p99 (\d+), max (\d+), missed (\d+)")
    for arch, binary in (("x86_64", entry["binary"]), ("aarch64le", entry["binary_aarch64"])):
        p99 = {}
        for priority in (60, 5):
            out = asyncio.run(run.make(ctx)(binary=binary, args=[str(priority), "10", "2"], timeout_s=20))
            match = figures.search(out["stdout"])
            assert out["exit_code"] == 0 and match and int(match.group(1)) == 200 and ctx.last_arch == arch, out
            p99[priority] = int(match.group(3))
        assert p99[60] < p99[5], (arch, p99)   # emulated targets: the ordering is claimed, not the microseconds
