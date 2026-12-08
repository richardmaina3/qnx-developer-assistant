"""Capture real tool output into a scrubbed fixture. Raw output is never written to disk."""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import json
import os
import shutil
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Sequence
from unittest import mock

from ..qnx.replay import RecordingRunner
from ..qnx.runner import Runner
from ..qnx.ssh import (
    DEFAULT_ALIAS, DEFAULT_ALIAS_AARCH64, TEMPLATES, ssh_argv, ssh_environment, ssh_run, target_alias, target_aliases, target_os_version,
)
from .scrub import scrub_fixture

DEFAULT_TEMPLATES = ("echo_ok", "uname", "pidin", "pidin_info", "slog2info", "df", "mount")


def _alias_for(arch: str) -> tuple[str, str]:
    """The configured alias for an architecture and the name fixtures give it (the setting for aarch64 must be set)."""
    aliases = target_aliases()
    if arch not in aliases:
        raise ValueError("set QNX_TARGET_ALIAS_AARCH64 to the ssh alias of your aarch64 target to capture from it")
    return aliases[arch], DEFAULT_ALIAS_AARCH64 if arch == "aarch64le" else DEFAULT_ALIAS


async def capture_target(runner: Runner, templates: Sequence[str] = DEFAULT_TEMPLATES, alias: str | None = None,
                         max_lines: int = 200, arch: str = "x86_64") -> dict[str, Any]:
    """Run fixed ssh templates on the target and return a scrubbed, verified fixture."""
    alias, shown_as = (alias, DEFAULT_ALIAS) if alias else _alias_for(arch)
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
    return scrub_fixture({"meta": rec.meta, "calls": rec.calls}, alias=alias, max_lines=max_lines, normalised=shown_as)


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


@dataclass(frozen=True)
class BuildScenario:
    how: str
    source: str | None = None       # replaces the project's only .c file
    cpp: bool = False               # the source is C++: the .c file is removed and a .cpp file of the same name written
    common_mk: str | None = None    # added to common.mk just before it includes qtargets.mk (which must come last)
    prebuild: bool = False          # build once, unrecorded, so the recorded build finds nothing to do
    clean: bool = False
    remove: str | None = None       # glob of files to delete from the copy


_HELLO = '#include <stdio.h>\nint main(void) {\n    printf("Hello QNX!\\n");\n    return 0;\n}\n'
BUILD_SCENARIOS: dict[str, BuildScenario] = {
    "clean_build": BuildScenario("the project built from nothing, for every architecture it has", _HELLO),
    "up_to_date": BuildScenario("the project built a second time with no change", _HELLO, prebuild=True),
    "clean_rebuild": BuildScenario("make clean, then a full build", _HELLO, prebuild=True, clean=True),
    "compile_error": BuildScenario(
        "an undeclared variable and a missing semicolon",
        '#include <stdio.h>\nint main(void) {\n    int x = undefined_thing;\n    return 0\n}\n'),
    "warning_only": BuildScenario(
        "an unused variable: warns, still builds",
        '#include <stdio.h>\nint main(void) {\n    int unused_variable;\n    printf("hi\\n");\n    return 0;\n}\n'),
    "link_error": BuildScenario(
        "a function that is declared and called but defined nowhere",
        'void missing_fn(void);\nint main(void) {\n    missing_fn();\n    return 0;\n}\n'),
    "missing_epoll_header": BuildScenario(
        "a Linux habit: #include <sys/epoll.h>",
        '#include <sys/epoll.h>\nint main(void) {\n    return 0;\n}\n'),
    "linux_header": BuildScenario(
        "a Linux habit: #include <linux/limits.h>",
        '#include <linux/limits.h>\nint main(void) {\n    return 0;\n}\n'),
    "missing_use_file": BuildScenario("the project's .use file deleted", _HELLO, remove="*.use"),
    "linux_only_library": BuildScenario(
        "a Linux habit: LIBS+=pthread in common.mk", _HELLO, common_mk="LIBS+=pthread\n"),
    "linux_only_flag": BuildScenario(
        "a Linux habit: LDFLAGS+=-lpthread in common.mk", _HELLO, common_mk="LDFLAGS+=-lpthread\n"),
    # The same tool on a C++ project (the project's .c file becomes a .cpp file): C++ messages are longer and
    # name things differently (std::__2::vector, Widget::draw()), so the reading of errors and the hints are
    # checked against what the compiler and linker really print for C++.
    "cpp_clean_build": BuildScenario(
        "a C++ project built from nothing", '#include <cstdio>\nint main() {\n    std::puts("Hello QNX!");\n    return 0;\n}\n', cpp=True),
    "cpp_compile_error": BuildScenario(
        "C++: an undeclared name and a missing semicolon",
        '#include <cstdio>\nint main() {\n    int x = undefined_thing;\n    return x\n}\n', cpp=True),
    "cpp_missing_epoll_header": BuildScenario(
        "C++, a Linux habit: #include <sys/epoll.h>", '#include <sys/epoll.h>\nint main() {\n    return 0;\n}\n', cpp=True),
    "cpp_undefined_method": BuildScenario(
        "C++: a member function that is declared and called but defined nowhere",
        'struct Widget {\n    void draw();\n};\nint main() {\n    Widget w;\n    w.draw();\n    return 0;\n}\n', cpp=True),
    "cpp_template_error": BuildScenario(
        "C++: a standard-library call with the wrong argument type",
        '#include <vector>\nint main() {\n    std::vector<int> v;\n    v.push_back("text");\n    return 0;\n}\n', cpp=True),
}
_NOT_COPIED = shutil.ignore_patterns(".vscode", ".git")


def _fresh_copy(source: Path, dest: Path) -> None:
    """Copy a QNX project without its build products (their dependency files name the old folder)."""
    shutil.copytree(source, dest, ignore=_NOT_COPIED)
    for makefile in dest.glob("nto/*/*/Makefile"):
        for item in makefile.parent.iterdir():
            if item.is_file() and item.name != "Makefile":
                item.unlink()


def _text_swap(value: str, replacements: dict[str, str]) -> str:
    for old, new in replacements.items():
        value = value.replace(old, new)
    return value


async def capture_build(runner: Runner, project: str | Path, max_lines: int = 200) -> dict[str, Any]:
    """Run qnx_build on a copy of a real project, once per scenario, and record what make and qcc say.

    The project's folder becomes ``<PROJECT>`` and make's path becomes ``make``, so a test can
    replay the calls in any folder. Raw output is scrubbed and verified before it is returned.
    """
    from ..context import ToolContext
    from ..qnx.sdp_env import capture_sdp_env, find_tool, sdp_version
    from ..tools.core import build

    source = Path(project).resolve()
    if not (source / "Makefile").is_file() or not (source / "nto").is_dir():
        raise ValueError(f"{source} is not a QNX recursive-make project (needs a Makefile and an nto/ folder)")
    env = await capture_sdp_env(runner)
    make_exe = find_tool(env, "make")
    meta: dict[str, Any] = {"tool": "capture_fixture", "captured": datetime.date.today().isoformat(),
                            "note": "qnx_build run on a copy of a real project; see each call's scenario and how"}
    if version := sdp_version(env):
        meta["sdp_version"] = version
    calls: list[dict[str, Any]] = []
    for name, scenario in BUILD_SCENARIOS.items():
        with tempfile.TemporaryDirectory(prefix="qda-build-") as tmp:
            work = Path(tmp) / "project"
            _fresh_copy(source, work)
            if scenario.source is not None:
                c_file = next(work.glob("*.c"))
                if scenario.cpp:
                    c_file.unlink()
                    c_file = c_file.with_suffix(".cpp")
                c_file.write_text(scenario.source, encoding="utf-8")
            if scenario.remove:
                for gone in work.glob(scenario.remove):
                    gone.unlink()
            if scenario.common_mk:
                common = work / "common.mk"
                lines = common.read_text(encoding="utf-8").splitlines(keepends=True)
                last = next(i for i, ln in enumerate(lines) if "qtargets.mk" in ln)
                lines.insert(last, scenario.common_mk)
                common.write_text("".join(lines), encoding="utf-8")
            ctx = ToolContext(runner, workspace=Path(tmp), sdp_env=env)
            if scenario.prebuild:
                await build.make(ctx)("project")
            rec = RecordingRunner(runner)
            await build.make(ToolContext(rec, workspace=Path(tmp), sdp_env=env))("project", clean=scenario.clean)
            root = work.resolve()
            swaps = {str(root): "<PROJECT>", root.as_posix(): "<PROJECT>"}
            for call in rec.calls:
                calls.append({
                    "argv": ["make" if a == make_exe else _text_swap(a, swaps) for a in call["argv"]],
                    "returncode": call["returncode"],
                    "stdout": _text_swap(call["stdout"], swaps),
                    "stderr": _text_swap(call["stderr"], swaps),
                    "timed_out": call["timed_out"],
                    "scenario": name,
                    "how": scenario.how,
                })
    return scrub_fixture({"meta": meta, "calls": calls}, max_lines=max_lines)


@dataclass(frozen=True)
class RunScenario:
    how: str
    binary: str                      # path of the built program, relative to the samples folder
    args: tuple[str, ...] = ()
    timeout_s: int = 10
    background: bool = False
    setup: tuple[tuple[str, tuple[str, ...], int, bool], ...] = ()  # (binary, args, timeout_s, background) run first, not recorded
    variant: str = ""               # "object_file": sent past the tool's own check; "wrong_loader": a patched copy of run_modes


_LOADER = b"/usr/lib/ldqnx-64.so.2"  # the program interpreter every dynamically linked QNX x86_64 program names
_MODES = "run_modes/nto/x86_64/o/run_modes"
_SERVER = "message_server/nto/x86_64/o/message_server"
_CLIENT = "message_client/nto/x86_64/o/message_client"
_LOGW = "log_writer/nto/x86_64/o/log_writer"
RUN_SCENARIOS: dict[str, RunScenario] = {
    "ok": RunScenario("a program that prints two lines and exits 0", _MODES, ("ok",), 5),
    "fail": RunScenario("a program that prints to stderr and exits 3", _MODES, ("fail",), 5),
    "usage_error": RunScenario("a program started without its argument: usage on stderr, exit 2", _MODES, (), 5),
    "hang": RunScenario("a program that never exits, killed by the target after 3 s; stdout is line-buffered", _MODES, ("hang",), 3),
    "silent_hang": RunScenario("the same, but stdout is block-buffered, so its line is lost when it is killed", _MODES, ("silent_hang",), 3),
    "background_server": RunScenario("a server started in the background with a 30 s limit", _SERVER, (), 30, background=True),
    "client_with_server": RunScenario("a client run in the foreground while the server is up", _CLIENT, ("hello",), 10,
                                      setup=((_SERVER, (), 30, True),)),
    "client_without_server": RunScenario("the client with no server running: it retries about 3 s, then exits 1", _CLIENT, (), 10),
    "background_quick_exit": RunScenario("a program started in the background that ends within the 2 s wait", _MODES, ("ok",), 10, background=True),
    "background_hang": RunScenario("a background program whose 1 s limit ends during the 2 s wait", _MODES, ("hang",), 1, background=True),
    # Programs that write to the system log: the run reads the log in the same ssh login, so a failure's reason comes with it.
    "log_ok": RunScenario("a program that logs three info lines and exits 0: nothing serious in the log, so no log in the result", _LOGW, ("ok",), 10),
    "log_fail": RunScenario("a program that exits 1 and prints nothing, but logged an error and a critical line saying why", _LOGW, ("fail",), 10),
    "log_crash": RunScenario("a program that logs one line, then dereferences a null pointer (exit 139): the crash leaves no line", _LOGW, ("crash",), 10),
    # What the target says to files that are not QNX programs. The tool refuses an object file before the target
    # sees it, so that scenario is sent past the check on purpose, to record the message the target gives.
    "object_file": RunScenario(
        "an object file, sent to the target on purpose past the tool's own check to record what the target says",
        _MODES + ".o", (), 5, variant="object_file"),
    "wrong_loader": RunScenario(
        "a program whose loader path is changed to one the target does not have, standing in for a program built for another system",
        "bin/wrong_loader", ("ok",), 5, variant="wrong_loader"),
}
# The signals that end a program by default, as the target numbers them (found by raising each of 1 to 31; the others
# are ignored, or stop the program). The exit status the shell reports is 128 plus the signal's number.
ENDING_SIGNALS = (*range(1, 18), 22, 28, 29, 30, 31)
OTHER_SIGNALS = (18, 19, 20, 21, 23, 24, 25, 26, 27)  # ignored by default (exit 0), except 23, which stops the program
SIGNAL_SCENARIOS: dict[str, RunScenario] = {
    f"signal_{number}": RunScenario(
        f"run_modes raises signal {number} in itself, which {'ends the program' if number in ENDING_SIGNALS else 'does not end it'}",
        _MODES, ("signal", str(number)), 5)
    for number in sorted((*ENDING_SIGNALS, *OTHER_SIGNALS))
}

def _aarch64(path: str) -> str:
    return path.replace("nto/x86_64/o/", "nto/aarch64/o-le/")


# What is recorded on the aarch64 target: the outcomes that matter for the tools (exit codes, a hang, a crash, a program that
# logs its reason, a signal, a server and a client). The same programs, built for aarch64le.
AARCH64_SCENARIOS: dict[str, RunScenario] = {
    name: replace(scenario, binary=_aarch64(scenario.binary), setup=tuple((_aarch64(b), a, t, bg) for b, a, t, bg in scenario.setup))
    for name, scenario in {**RUN_SCENARIOS, "signal_11": SIGNAL_SCENARIOS["signal_11"], "signal_6": SIGNAL_SCENARIOS["signal_6"]}.items()
    if name in ("ok", "fail", "usage_error", "hang", "client_with_server", "client_without_server", "log_ok", "log_fail", "log_crash",
                "signal_11", "signal_6")
}
_SAMPLE_PROGRAMS = ("run_modes", "message_server", "message_client", "client_a", "client_b", "run_modes.o", "wrong_loader", "log_writer", "tick")


# The real-time template under load (busy threads at priority 5), at two priorities, five times each, alternating so that a slow minute on the host
# affects both. ``tick`` is the template rendered under that name.
REALTIME_PROJECT = "tick"
REALTIME_RUNS = 5
REALTIME_SCENARIOS: dict[str, RunScenario] = {
    f"rt_{priority}_{run}": RunScenario(
        f"the real-time template, one periodic thread at priority {priority} against busy threads at priority 5 (run {run} of {REALTIME_RUNS})",
        f"{REALTIME_PROJECT}/nto/x86_64/o/{REALTIME_PROJECT}", (str(priority), "10", "5"), 20)
    for run in range(1, REALTIME_RUNS + 1) for priority in (60, 5)
}


async def _clean_target(runner: Runner, alias: str) -> None:
    """Stop the sample programs and delete their files from the target's /tmp (names are fixed here)."""
    for program in _SAMPLE_PROGRAMS:
        await ssh_run(runner, "stop_program", alias=alias, name=program, timeout=20)
    files = " ".join(f"/tmp/{p} /tmp/{p}.log /data/var/dumper/{p}.core" for p in _SAMPLE_PROGRAMS)
    await runner.run(ssh_argv(alias, f"rm -f {files}"), env=ssh_environment(), cwd=tempfile.gettempdir(), timeout=20)


async def capture_run(runner: Runner, samples: str | Path, max_lines: int = 200,
                      scenarios: dict[str, RunScenario] | None = None, arch: str = "x86_64") -> dict[str, Any]:
    """Run qnx_run once per scenario on the real target and record what the target says.

    ``samples`` is the folder holding the built sample projects. The programs are copied to the
    target's /tmp and removed again afterwards. Raw output is scrubbed and verified before it is returned.
    ``scenarios`` defaults to RUN_SCENARIOS (the other set is SIGNAL_SCENARIOS).
    """
    from ..context import ToolContext
    from ..qnx.sdp_env import capture_sdp_env
    from ..tools.core import run

    chosen = (RUN_SCENARIOS if arch == "x86_64" else AARCH64_SCENARIOS) if scenarios is None else scenarios
    alias, shown_as = _alias_for(arch)
    sdp_environment = await capture_sdp_env(runner)
    root = Path(samples).resolve()
    missing = [s.binary for s in chosen.values() if s.variant != "wrong_loader" and not (root / s.binary).is_file()]
    if missing:
        raise ValueError(f"build the sample projects first (qnx_build); missing {sorted(set(missing))[0]} and possibly more under {root}")
    meta: dict[str, Any] = {"tool": "capture_fixture", "captured": datetime.date.today().isoformat(),
                            "note": "qnx_run run on the real target with the sample programs; see each call's scenario and how"}
    calls: list[dict[str, Any]] = []
    version = target_os_version((await ssh_run(runner, "uname", alias=alias, timeout=30)).stdout)
    if version:
        meta["sdp_version"] = version  # the QNX release the target reports; the tests require it in every fixture
        meta["target_os"] = "QNX"
    await _clean_target(runner, alias)
    try:
        for name, scenario in chosen.items():
            for binary, args, seconds, background in scenario.setup:
                await run.make(ToolContext(runner, workspace=root))(binary=binary, args=list(args), timeout_s=seconds, background=background)
            rec = RecordingRunner(runner)
            with tempfile.TemporaryDirectory(prefix="qda-run-") as tmp, contextlib.ExitStack() as stack:
                workspace = root
                if scenario.variant == "wrong_loader":  # a copy of run_modes that names a loader the target does not have
                    program = (root / _MODES).read_bytes()
                    patched = Path(tmp) / scenario.binary
                    patched.parent.mkdir()
                    patched.write_bytes(program.replace(_LOADER, b"/lib/ld-linux.so.2".ljust(len(_LOADER), b"\0")))
                    workspace = Path(tmp)
                elif scenario.variant == "object_file":  # past the pre-flight check, so the target itself is asked
                    stack.enter_context(mock.patch.object(run, "_locate", lambda ctx, b, background: (root / b, Path(b).name, "x86_64")))
                # The SDP environment is read once with the real runner: a crash is traced with the SDP's gdb, and capturing
                # the environment script's output into the fixture would record the host's paths.
                await run.make(ToolContext(rec, workspace=workspace, sdp_env=sdp_environment))(
                    binary=scenario.binary, args=list(scenario.args), timeout_s=scenario.timeout_s, background=scenario.background)
            calls.extend({**call, "scenario": name, "how": scenario.how} for call in rec.calls)
            await _clean_target(runner, alias)
    finally:
        await _clean_target(runner, alias)
    return scrub_fixture({"meta": meta, "calls": calls}, alias=alias, max_lines=max_lines, normalised=shown_as)


async def capture_realtime(runner: Runner, arch: str = "x86_64", max_lines: int = 200) -> dict[str, Any]:
    """The real-time template, written and built in a temporary folder, run at priority 60 and at 5 on the real target.

    The scenarios alternate the two priorities REALTIME_RUNS times; the result is the evidence that a higher priority bounds
    the wake-up lateness under load. The program is copied to the target's /tmp and removed again afterwards.
    """
    from ..context import ToolContext
    from ..tools.core import new_project

    scenarios = REALTIME_SCENARIOS if arch == "x86_64" else {n: replace(s, binary=_aarch64(s.binary)) for n, s in REALTIME_SCENARIOS.items()}
    with tempfile.TemporaryDirectory(prefix="qda-realtime-") as tmp:
        made = await new_project.make(ToolContext(runner, workspace=Path(tmp)))(template="realtime", name=REALTIME_PROJECT)
        if made.get("status") != "ok":
            raise ValueError(f"the real-time template did not build: {made}")
        return await capture_run(runner, tmp, max_lines=max_lines, scenarios=scenarios, arch=arch)


@dataclass(frozen=True)
class ProcessScenario:
    how: str
    start: tuple[tuple[str, tuple[str, ...]], ...] = ()  # (program on the target, arguments) started first, in the background


PROCESS_SCENARIOS: dict[str, ProcessScenario] = {
    "idle_target": ProcessScenario("nothing of ours is running: the system's own processes"),
    "idle_server": ProcessScenario("the message server is up and waiting for a client", start=(("message_server", ()),)),
    "client_waiting": ProcessScenario(
        "the server holds its reply for 6 s while one client waits", start=(("message_server", ("6000",)), ("client_a", ("a",)))),
    "two_clients_waiting": ProcessScenario(
        "the server holds its reply for 6 s: one client waits for it, a second queues behind",
        start=(("message_server", ("6000",)), ("client_a", ("a",)), ("client_b", ("b",)))),
}
# A program of a given name runs once at a time on the target, so the two clients are the same sample under two names.
_PROCESS_PROGRAMS = {"message_server": "message_server", "client_a": "message_client", "client_b": "message_client"}


async def capture_processes(runner: Runner, samples: str | Path, max_lines: int = 200) -> dict[str, Any]:
    """Record the target's process listing as qnx_processes asks for it, once per scenario in ``PROCESS_SCENARIOS``.

    The sample programs are started in the background on the target, as the scenario says, and removed again
    afterwards. ``samples`` is the folder holding the built sample projects. Raw output is scrubbed and verified.
    """
    from ..context import ToolContext
    from ..tools.core import processes, run

    root = Path(samples).resolve()
    sources = {name: root / project / "nto" / "x86_64" / "o" / project for name, project in _PROCESS_PROGRAMS.items()}
    missing = [str(p.relative_to(root)) for p in sources.values() if not p.is_file()]
    if missing:
        raise ValueError(f"build the sample projects first (qnx_build); missing {missing[0]} and possibly more under {root}")
    alias = target_alias()
    meta: dict[str, Any] = {"tool": "capture_fixture", "captured": datetime.date.today().isoformat(),
                            "note": "qnx_processes run on the real target with the sample programs; see each call's scenario and how"}
    version = target_os_version((await ssh_run(runner, "uname", alias=alias, timeout=30)).stdout)
    if version:
        meta["sdp_version"] = version
        meta["target_os"] = "QNX"
    calls: list[dict[str, Any]] = []
    previous_settle = run.SETTLE_S
    run.SETTLE_S = 0.2  # the scenarios are about timing: report as soon as a program is up
    await _clean_target(runner, alias)
    try:
        with tempfile.TemporaryDirectory(prefix="qda-processes-") as tmp:
            workspace = Path(tmp)
            (workspace / "bin").mkdir()
            for name, source in sources.items():
                shutil.copy(source, workspace / "bin" / name)
            for name, scenario in PROCESS_SCENARIOS.items():
                for program, args in scenario.start:
                    await run.make(ToolContext(runner, workspace=workspace))(
                        binary=f"bin/{program}", args=list(args), timeout_s=40, background=True)
                rec = RecordingRunner(runner)
                await processes.make(ToolContext(rec, workspace=workspace))()
                await ssh_run(rec, "pidin", alias=alias, timeout=20)  # plain `pidin`: what an agent would see without the tool
                calls.extend({**call, "scenario": name, "how": scenario.how} for call in rec.calls)
                await _clean_target(runner, alias)
    finally:
        run.SETTLE_S = previous_settle
        await _clean_target(runner, alias)
    return scrub_fixture({"meta": meta, "calls": calls}, alias=alias, max_lines=max_lines)


@dataclass(frozen=True)
class LogScenario:
    how: str
    # ("run", {"args": [...], "background": bool, "seconds": n}) starts log_writer through qnx_run; ("logs", arguments) calls
    # qnx_logs; ("logs_since_last", arguments) calls it with the cursor the last call returned; ("logs_pid", {}) calls it with the
    # process id the last run reported; ("raw", None) reads the plain log; ("wait", seconds); ("logins", count) makes ssh logins.
    steps: tuple[tuple[str, Any], ...] = ()


_BACKGROUND = {"args": [], "background": True, "seconds": 60}
LOG_SCENARIOS: dict[str, LogScenario] = {
    "idle_system": LogScenario(
        "nothing of ours has run: the system's own log, the default view, the busiest noisy source, the disk driver, the raw listing",
        steps=(("logs", {}), ("logs", {"program": "io_sock"}), ("logs", {"program": "devb_eide"}), ("raw", None))),
    "ran_ok": LogScenario(
        "log_writer ok ran in the foreground and exited 0 after logging three info lines",
        steps=(("run", {"args": ["ok"], "background": False, "seconds": 10}), ("logs", {}), ("logs", {"program": "log_writer"}), ("raw", None))),
    "ran_fail": LogScenario(
        "log_writer fail ran in the foreground, exited 1 and printed nothing; its reason is only in the system log",
        steps=(("run", {"args": ["fail"], "background": False, "seconds": 10}), ("logs", {}))),
    "ran_crash": LogScenario(
        "log_writer crash ran in the foreground and was killed by a null pointer (exit 139); the log has no line about the crash",
        steps=(("run", {"args": ["crash"], "background": False, "seconds": 10}), ("logs", {}))),
    "running": LogScenario(
        "log_writer runs in the background; the log is read by the process id qnx_run reported, and by default",
        steps=(("run", _BACKGROUND), ("wait", 1.5), ("logs_pid", {}), ("logs", {}), ("raw", None))),
    "poll": LogScenario(
        "log_writer runs in the background; the log is read, 3.5 s pass, and it is read again with the cursor",
        steps=(("run", _BACKGROUND), ("logs", {}), ("wait", 3.5), ("logs_since_last", {}))),
    "ended_program": LogScenario(
        "log_writer ran for 2 s and was stopped by its time limit, three more ssh logins followed, then its log was read by name",
        steps=(("run", {"args": [], "background": False, "seconds": 2}), ("logins", 3), ("logs", {"program": "log_writer"}))),
}


async def capture_logs(runner: Runner, samples: str | Path, max_lines: int = 500) -> dict[str, Any]:
    """Record the target's log as qnx_logs asks for it, once per scenario in ``LOG_SCENARIOS``.

    log_writer is run through qnx_run as the scenario says and removed afterwards. ``samples`` is the folder holding
    the built sample projects. The raw ``slog2info`` listing is recorded too, as the baseline for the token
    measurement. Output is scrubbed and verified before it is returned.
    """
    from ..context import ToolContext
    from ..tools.core import logs, run

    root = Path(samples).resolve()
    source = root / "log_writer" / "nto" / "x86_64" / "o" / "log_writer"
    if not source.is_file():
        raise ValueError(f"build the sample projects first (qnx_build); missing {source.relative_to(root)} under {root}")
    alias = target_alias()
    meta: dict[str, Any] = {"tool": "capture_fixture", "captured": datetime.date.today().isoformat(),
                            "note": "qnx_logs run on the real target with the log_writer sample; see each call's scenario and how"}
    version = target_os_version((await ssh_run(runner, "uname", alias=alias, timeout=30)).stdout)
    if version:
        meta["sdp_version"] = version
        meta["target_os"] = "QNX"
    calls: list[dict[str, Any]] = []
    previous_settle = run.SETTLE_S
    run.SETTLE_S = 0.2
    await _clean_target(runner, alias)
    try:
        with tempfile.TemporaryDirectory(prefix="qda-logs-") as tmp:
            workspace = Path(tmp)
            (workspace / "bin").mkdir()
            shutil.copy(source, workspace / "bin" / "log_writer")
            for name, scenario in LOG_SCENARIOS.items():
                rec = RecordingRunner(runner)
                run_ctx, log_ctx = ToolContext(runner, workspace=workspace), ToolContext(rec, workspace=workspace)
                last: dict[str, Any] = {}
                for kind, value in scenario.steps:
                    if kind == "run":
                        last = await run.make(run_ctx)(binary="bin/log_writer", args=value["args"], timeout_s=value["seconds"],
                                                      background=value["background"])
                        log_ctx.runs, log_ctx.last_arch = run_ctx.runs, run_ctx.last_arch
                    elif kind == "logs":
                        last = await logs.make(log_ctx)(**value)
                    elif kind == "logs_since_last":
                        last = await logs.make(log_ctx)(**value, since=last["cursor"])
                    elif kind == "logs_pid":
                        last = await logs.make(log_ctx)(pid=last["pids"][0])
                    elif kind == "raw":
                        await ssh_run(rec, "slog2info", alias=alias, timeout=30)  # what an agent would get without the tool
                    elif kind == "wait":
                        await asyncio.sleep(value)
                    elif kind == "logins":
                        for _ in range(value):
                            await ssh_run(runner, "echo_ok", alias=alias, timeout=20)
                calls.extend({**call, "scenario": name, "how": scenario.how} for call in rec.calls)
                await _clean_target(runner, alias)
    finally:
        run.SETTLE_S = previous_settle
        await _clean_target(runner, alias)
    return scrub_fixture({"meta": meta, "calls": calls}, alias=alias, max_lines=max_lines)


def write_fixture(fixture: dict[str, Any], path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(fixture, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
