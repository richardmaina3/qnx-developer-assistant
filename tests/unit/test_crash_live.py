"""A crash traced to its source on the real targets (x86_64, and aarch64le when QNX_TARGET_ALIAS_AARCH64 is set).

Skipped without an SDP install or without QNX_RUN_INTEGRATION=1. Programs run from a temporary workspace, are built with the
samples' own makefiles (with -g), and are removed from the targets afterwards, with any core file they left.
"""

import asyncio
import os
import shutil
import tempfile
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.gdb import CORE_STATUSES
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv, ssh_environment, target_aliases
from qnx_dev_assistant.tools.core import build, run

ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "target" / "samples"
HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()
HAVE_TARGET = os.environ.get("QNX_RUN_INTEGRATION") == "1"
HAVE_AARCH64 = HAVE_TARGET and bool(os.environ.get("QNX_TARGET_ALIAS_AARCH64"))
ARCHS = [pytest.param("x86_64", "nto/x86_64/o", id="x86_64"),
         pytest.param("aarch64le", "nto/aarch64/o-le", id="aarch64le", marks=pytest.mark.skipif(not HAVE_AARCH64, reason="set QNX_TARGET_ALIAS_AARCH64"))]
ENDING = [*range(1, 18), 22, 28, 29, 30, 31]

pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAVE_SDP, reason="needs a QNX SDP install"),
              pytest.mark.skipif(not HAVE_TARGET, reason="set QNX_RUN_INTEGRATION=1 with a running target")]


def alias(arch):
    return target_aliases(dict(os.environ))[arch]


def direct(arch, command, timeout=30):
    return asyncio.run(CommandRunner().run(ssh_argv(alias(arch), command), env=ssh_environment(), cwd=tempfile.gettempdir(), timeout=timeout))


def context(workspace):
    return ToolContext(CommandRunner(), environ=dict(os.environ), workspace=workspace)


def copy_project(name, destination, strip_debug=False):
    shutil.copytree(SAMPLES / name, destination / name)
    for makefile in (destination / name).glob("nto/*/*/Makefile"):
        for item in makefile.parent.iterdir():
            if item.is_file() and item.name != "Makefile":
                item.unlink()
    if strip_debug:   # the same project without -g, to see what a program built without debug info reports
        common = destination / name / "common.mk"
        common.write_text(common.read_text(encoding="utf-8").replace(" -g\n", "\n"), encoding="utf-8")


@pytest.fixture(scope="module")
def workspace():
    with tempfile.TemporaryDirectory(prefix="qda-crash-") as tmp:
        root = Path(tmp)
        for name in ("run_modes", "log_writer"):
            copy_project(name, root)
            assert asyncio.run(build.make(context(root))(project=name))["status"] == "ok"
        yield root


@pytest.fixture
def clean_targets():
    def wipe():
        for arch in ("x86_64", "aarch64le"):
            if arch == "aarch64le" and not HAVE_AARCH64:
                continue
            direct(arch, "slay -Q -s KILL log_writer; slay -Q -s KILL run_modes; rm -f /tmp/log_writer /tmp/run_modes /data/var/dumper/log_writer.core /data/var/dumper/run_modes.core")
    wipe()
    yield
    wipe()


@pytest.mark.parametrize("arch, folder", ARCHS)
def test_a_null_pointer_crash_is_traced_to_its_line_and_variable_and_the_core_is_removed_from_the_target(workspace, clean_targets, arch, folder):
    ctx = context(workspace)
    out = asyncio.run(run.make(ctx)(binary=f"log_writer/{folder}/log_writer", args=["crash"], timeout_s=10))
    assert out["exit_code"] == 139 and out["status"] == "failed"
    crash = out["crash"]
    assert crash["signal"] == "SIGSEGV" and crash["in_your_code"] == "log_writer/log_writer.cpp:75", crash
    top = crash["frames"][0]
    assert top["fn"] == "run_crash" and top["code"] == "*nothing = 1;" and top["locals"]["nothing"] == "0x0"
    assert crash["frames"][-1]["fn"] == "main" and "hint" not in crash
    assert direct(arch, "ls /data/var/dumper/log_writer.core").returncode != 0   # taken off the target after the copy
    assert not [n for n in os.listdir(tempfile.gettempdir()) if n.startswith("qda-core-")]
    again = asyncio.run(run.make(ctx)(binary=f"log_writer/{folder}/log_writer", args=["crash"], timeout_s=10))
    assert again["crash"]["frames"][0]["at"] == "log_writer/log_writer.cpp:75"   # a second crash of the same program is its own core


@pytest.mark.parametrize("arch, folder", ARCHS)
def test_a_program_that_ends_normally_leaves_no_core_and_gets_no_crash(workspace, clean_targets, arch, folder):
    out = asyncio.run(run.make(context(workspace))(binary=f"log_writer/{folder}/log_writer", args=["ok"], timeout_s=10))
    assert out["exit_code"] == 0 and "crash" not in out and direct(arch, "ls /data/var/dumper/log_writer.core").returncode != 0


@pytest.mark.parametrize("arch, folder", ARCHS)
def test_a_program_built_without_debug_info_names_its_function_and_says_how_to_get_the_line(clean_targets, arch, folder):
    with tempfile.TemporaryDirectory(prefix="qda-nodebug-") as tmp:
        root = Path(tmp)
        copy_project("log_writer", root, strip_debug=True)
        assert asyncio.run(build.make(context(root))(project="log_writer"))["status"] == "ok"
        out = asyncio.run(run.make(context(root))(binary=f"log_writer/{folder}/log_writer", args=["crash"], timeout_s=10))
    crash = out["crash"]
    assert crash["signal"] == "SIGSEGV" and "-g" in crash["hint"] and crash["frames"][0]["fn"] == "main" and "at" not in crash["frames"][0]


def test_which_exit_statuses_leave_a_core_is_what_the_tool_acts_on(workspace, clean_targets):
    """Every signal that ends a program, on the x86_64 target: a crash report exactly for the statuses the tool lists."""
    ctx = context(workspace)
    for number in ENDING:
        out = asyncio.run(run.make(ctx)(binary=f"run_modes/{ARCHS[0].values[1]}/run_modes", args=["signal", str(number)], timeout_s=10))
        status = 128 + number
        assert out["exit_code"] == status
        if status in CORE_STATUSES:
            assert out["crash"]["signal"].startswith("SIG") and out["crash"]["frames"], (number, out["crash"])
        else:
            assert "crash" not in out, number
            assert direct("x86_64", "ls /data/var/dumper/run_modes.core").returncode != 0, f"signal {number} left a core the tool does not look for"


@pytest.mark.skipif(not HAVE_AARCH64, reason="set QNX_TARGET_ALIAS_AARCH64")
def test_the_same_boundary_holds_on_the_aarch64_target(workspace, clean_targets):
    ctx = context(workspace)
    for number in (1, 2, 3, 4, 6, 8, 9, 10, 11, 12, 13, 15, 30, 31):
        out = asyncio.run(run.make(ctx)(binary=f"run_modes/{ARCHS[1].values[1]}/run_modes", args=["signal", str(number)], timeout_s=10))
        assert ("crash" in out) == ((128 + number) in CORE_STATUSES), number
