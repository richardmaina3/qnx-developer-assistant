"""qnx_build against the real SDP: real make, real qcc, real files (skipped without an SDP install).

The projects are generated here in QNX's recursive-make layout, so nothing is read from outside the
repository and nothing is written outside the test's temporary folder.
"""

import asyncio
import os

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import sdp_env
from qnx_dev_assistant.qnx.runner import CommandRunner
from qnx_dev_assistant.tools.core import build

HAVE_SDP = (sdp_env.sdp_root() / ("qnxsdp-env.bat" if os.name == "nt" else "qnxsdp-env.sh")).is_file()
pytestmark = [pytest.mark.integration, pytest.mark.skipif(not HAVE_SDP, reason="needs a QNX SDP install")]

RECURSE = """\
ifndef QRECURSE
QRECURSE=recurse.mk
ifdef QCONFIG
QRDIR=$(dir $(QCONFIG))
endif
endif
include $(QRDIR)$(QRECURSE)
"""
COMMON = """\
ifndef QCONFIG
QCONFIG=qconfig.mk
endif
include $(QCONFIG)

NAME=live
%s
include $(MKFILES_ROOT)/qtargets.mk
"""
GOOD = '#include <stdio.h>\nint main(void) {\n    printf("live\\n");\n    return 0;\n}\n'
BAD = '#include <stdio.h>\nint main(void) {\n    int x = undefined_thing;\n    return 0\n}\n'


def make_project(root, source, libs="", use=True):
    root.mkdir()
    (root / "Makefile").write_text("LIST=OS\n" + RECURSE)
    (root / "common.mk").write_text(COMMON % libs)
    (root / "live.c").write_text(source)
    if use:
        (root / "live.use").write_text("Use message for live\n")  # QNX's makefiles need NAME.use
    (root / "nto").mkdir()
    (root / "nto" / "Makefile").write_text("LIST=CPU\n" + RECURSE)
    for cpu, variant in (("x86_64", "o"), ("aarch64", "o-le")):
        (root / "nto" / cpu / variant).mkdir(parents=True)
        (root / "nto" / cpu / "Makefile").write_text("LIST=VARIANT\n" + RECURSE)
        (root / "nto" / cpu / variant / "Makefile").write_text("include ../../../common.mk\n")


def run(tmp_path, **arguments):
    ctx = ToolContext(CommandRunner(), workspace=tmp_path)
    return asyncio.run(build.make(ctx)(project="live", **arguments))


def test_a_good_project_builds_a_binary_for_each_architecture(tmp_path):
    make_project(tmp_path / "live", GOOD)
    out = run(tmp_path)
    assert out["status"] == "ok", out
    assert [b["arch"] for b in out["builds"]] == ["x86_64", "aarch64le"]
    for item in out["builds"]:
        (binary,) = item["binaries"]
        assert binary["bytes"] > 1000 and (tmp_path / "live" / binary["path"]).is_file()
    assert out["builds"][0]["binaries"][0]["path"] == "nto/x86_64/o/live"
    assert out["builds"][1]["binaries"][0]["path"] == "nto/aarch64/o-le/live"
    again = run(tmp_path)
    assert all(b["up_to_date"] for b in again["builds"])
    rebuilt = run(tmp_path, clean=True)
    assert rebuilt["status"] == "ok" and not any("up_to_date" in b for b in rebuilt["builds"])


def test_a_seeded_error_returns_the_first_error_with_file_and_line(tmp_path):
    make_project(tmp_path / "live", BAD)
    out = run(tmp_path, arch="x86_64")
    assert out["status"] == "failed"
    errors = out["builds"][0]["errors"]
    assert errors[0] == {"where": "live.c:3:13", "message": "'undefined_thing' undeclared (first use in this function)"}
    assert "binaries" not in out["builds"][0]


def test_a_linux_habit_gets_the_qnx_hint_in_both_forms_make_reports_it(tmp_path):
    make_project(tmp_path / "libs", GOOD, libs="LIBS+=pthread")
    make_project(tmp_path / "flags", GOOD, libs="LDFLAGS+=-lpthread")
    for folder, message, advice in (("libs", "No rule to make target 'libpthread.a'", "from LIBS"),
                                    ("flags", "cannot find -lpthread", "from your link flags")):
        out = asyncio.run(build.make(ToolContext(CommandRunner(), workspace=tmp_path))(project=folder, arch="x86_64"))
        assert out["status"] == "failed", out
        assert out["builds"][0]["errors"][0]["message"].startswith(message)
        assert "part of libc" in out["hints"][0]["cause"] and advice in out["hints"][0]["next"]


def test_a_project_without_its_use_file_gets_the_explanation(tmp_path):
    make_project(tmp_path / "live", GOOD, use=False)
    out = run(tmp_path, arch="x86_64")
    assert out["status"] == "failed"
    assert out["builds"][0]["errors"][0]["message"].startswith("No rule to make target 'live.use'")
    assert "live.use" in out["hints"][0]["cause"]
