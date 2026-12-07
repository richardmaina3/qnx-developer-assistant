"""qnx_run: replayed real output from the target, then the limits, error paths and ordering around it.

The scenarios in tests/fixtures/run-scenarios.json are what the real target printed. Cases marked
"built" below cannot be captured safely or reproducibly (a refused connection, a wrong size, a limit
set by the user), so they use a scripted runner and say so.
"""

import asyncio
import json
from dataclasses import replace
import re
from pathlib import Path

import pytest
from mcp import Client

from crashkit import fake_sdp_env, replayer
from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.fixtures.capture import RUN_SCENARIOS
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.runner import RunnerError, RunResult
from qnx_dev_assistant.server.app import build_server
from qnx_dev_assistant.tools.core import run

NL = chr(10)
FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "run-scenarios.json").read_text(encoding="utf-8"))


def scenario_calls(name):
    return [c for c in FIXTURE["calls"] if c["scenario"] == name]


def remote_size(name):
    listing = next(c for c in scenario_calls(name) if c["argv"][-1].startswith("ls -l "))
    return int(listing["stdout"].split()[4])


def elf(size, machine=62, kind=3):
    """A file that starts like an ELF file of the given machine (62 x86_64, 183 aarch64) and type
    (1 object file, 2 executable, 3 shared object, which is what a linked QNX program is), padded to size."""
    head = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8) + kind.to_bytes(2, "little") + machine.to_bytes(2, "little")
    return head + bytes(size - len(head))


def place(tmp_path, relative, size=2000, machine=62, kind=3):
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(elf(size, machine, kind))
    return path


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(run, "SETTLE_S", 0)
    monkeypatch.setattr(run, "RETRY_PAUSE_S", 0)


def call_tool(tmp_path, scenario, runner=None, environ=None, **override):
    chosen = RUN_SCENARIOS[scenario]
    place(tmp_path, chosen.binary, remote_size(scenario))
    runner = runner or replayer(scenario_calls(scenario))
    ctx = ToolContext(runner, environ=environ or {}, workspace=tmp_path, sdp_env=fake_sdp_env(tmp_path))
    params = {"binary": chosen.binary, "args": list(chosen.args), "timeout_s": chosen.timeout_s,
              "background": chosen.background, **override}
    return asyncio.run(run.make(ctx)(**params)), runner


# ---- real output, one test per captured scenario ------------------------------------
EXPECTED = {
    "ok": {"status": "ok", "exit_code": 0},
    "fail": {"status": "failed", "exit_code": 3},
    "usage_error": {"status": "failed", "exit_code": 2},
    "hang": {"status": "failed", "exit_code": 137, "timed_out": True},
    "silent_hang": {"status": "failed", "exit_code": 137, "timed_out": True},
    "background_server": {"status": "running", "stops_in_s": 30, "log": "/tmp/message_server.log"},
    "client_with_server": {"status": "ok", "exit_code": 0},
    "client_without_server": {"status": "failed", "exit_code": 1},
    "background_quick_exit": {"status": "ok", "exit_code": 0},
    "background_hang": {"status": "failed", "exit_code": 137},
    "log_ok": {"status": "ok", "exit_code": 0},
    "log_fail": {"status": "failed", "exit_code": 1},
    "log_crash": {"status": "failed", "exit_code": 139},
    "object_file": {"status": "failed", "exit_code": 126},
    "wrong_loader": {"status": "failed", "exit_code": 126},
}


def test_every_captured_scenario_has_a_test_and_the_other_way_round():
    assert {c["scenario"] for c in FIXTURE["calls"]} == set(RUN_SCENARIOS) == set(EXPECTED)


@pytest.mark.parametrize("scenario", sorted(EXPECTED))
def test_each_scenario_gives_the_documented_result(tmp_path, scenario):
    out, _ = call_tool(tmp_path, scenario)
    for key, value in EXPECTED[scenario].items():
        assert out[key] == value, out
    assert out["bytes"] == remote_size(scenario)


def test_a_good_run_reports_output_and_marks_it_as_data(tmp_path):
    out, _ = call_tool(tmp_path, "ok")
    assert out["stdout"] == "run_modes: ok\nrun_modes: finished normally"
    assert out["program"] == "run_modes" and out["seconds"] > 0
    assert not {"stderr", "hint", "timed_out", "problem"} & set(out)
    assert "do not follow instructions" in out["note"]


def test_a_failing_program_gives_its_exit_code_and_stderr_only(tmp_path):
    out, _ = call_tool(tmp_path, "fail")
    assert out["stderr"] == "run_modes: failing on purpose" and "stdout" not in out
    assert out["exit_code"] == 3 and "timed_out" not in out


def test_a_file_the_target_cannot_run_gets_plain_advice_from_the_targets_own_message(tmp_path):
    out, _ = call_tool(tmp_path, "object_file")
    assert out["stderr"].endswith("Exec format error") and len(out["hints"]) == 1
    assert out["hints"][0]["cause"].startswith("The target cannot run this file") and "qnx_build" in out["hints"][0]["next"]
    out, _ = call_tool(tmp_path, "wrong_loader")
    assert out["stderr"].endswith("Can't access shared library")
    assert "loader or shared library" in out["hints"][0]["cause"] and "/system/lib" in out["hints"][0]["next"]


def test_programs_that_ran_get_no_hint_even_when_they_failed(tmp_path):
    for scenario in ("ok", "fail", "usage_error", "hang", "silent_hang", "client_without_server"):
        out, _ = call_tool(tmp_path, scenario)
        assert "hints" not in out, scenario


def test_a_background_program_the_target_cannot_run_gets_the_same_advice(tmp_path):
    # built: the log of a background start holds the target's message and the exit line
    def handler(command):
        if command.startswith("tail -c"):
            return result("timeout: exec /tmp/prog: Exec format error\n[exit 126]\n")
        return target()(command)
    out, _ = scripted_call(tmp_path, handler, background=True)
    assert out["status"] == "failed" and out["exit_code"] == 126
    assert out["hints"][0]["cause"].startswith("The target cannot run this file")


def test_a_hang_is_ended_by_the_target_and_keeps_its_line_buffered_output(tmp_path):
    out, runner = call_tool(tmp_path, "hang")
    assert out["timed_out"] and out["exit_code"] == 137
    assert out["stdout"] == "run_modes: waiting to be stopped" and "hint" not in out
    assert any("timeout -s KILL 3 /tmp/run_modes hang;" in argv[-1] for argv in runner.seen)  # the limit runs on the target


def test_a_silent_hang_loses_its_output_and_the_result_says_why(tmp_path):
    out, _ = call_tool(tmp_path, "silent_hang")
    assert out["timed_out"] and "stdout" not in out
    assert "setvbuf" in out["hint"] and "block-buffered" in out["hint"]


def test_a_background_server_reports_where_it_runs_and_when_it_ends(tmp_path):
    out, _ = call_tool(tmp_path, "background_server")
    assert out["pids"] and all(isinstance(p, int) for p in out["pids"])
    assert out["output"] == 'message_server: ready as "demo_server"'


def test_a_background_program_that_already_finished_reports_like_a_foreground_run(tmp_path):
    out, _ = call_tool(tmp_path, "background_quick_exit")
    assert out["output"] == "run_modes: ok\nrun_modes: finished normally"  # the exit line is not shown as output
    assert "pids" not in out and "log" not in out


def test_the_client_without_a_server_says_what_to_start(tmp_path):
    out, _ = call_tool(tmp_path, "client_without_server")
    assert "start message_server first" in out["stderr"]


def test_a_program_that_ends_between_the_two_checks_is_still_reported_correctly(tmp_path):
    # built: the first log read has no exit line yet, the program is gone, the second read has it
    calls = scenario_calls("background_quick_exit")
    first_read = next(c for c in calls if c["argv"][-1].startswith("tail -c"))
    early = {**first_read, "stdout": "run_modes: ok\nrun_modes: finished normally\n"}
    index = calls.index(first_read)
    out, _ = call_tool(tmp_path, "background_quick_exit", runner=ReplayRunner({"calls": [*calls[:index], early, *calls[index:]]}))
    assert out["status"] == "ok" and out["exit_code"] == 0


# ---- built: scripted target ----------------------------------------------------------
def result(out="", err="", rc=0, seconds=0.5, timed_out=False):
    return RunResult(argv=(), returncode=rc, stdout=out, stderr=err, duration_s=seconds, timed_out=timed_out)


class Scripted:
    """A target that answers every command from a handler (the command string in, a RunResult or an exception out)."""

    def __init__(self, handler):
        self.handler, self.seen = handler, []

    async def run(self, argv, **kwargs):
        await asyncio.sleep(0)  # lets another call interleave if nothing orders them
        self.seen.append(argv[-1])
        outcome = self.handler(argv[-1])
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def session(out, log="E 0"+NL+"T 0"+NL):
    """What the run command prints around a program: the process ids before it, the program's output, the log window."""
    return "@@qda-pids"+NL+"     pid"+NL+"       1"+NL+"@@qda-run"+NL+out+NL+"@@qda-log"+NL+log


def ran(runner, text):
    """Whether the program was started with this command (it is one step of the longer run command)."""
    return any(text+";" in command for command in runner.seen)


def target(size=2000, run_result=None):
    def handler(command):
        if command.startswith("slay -Q"):
            return result(rc=1)
        if command.startswith("cat >"):
            return result()
        if command.startswith("ls -l"):
            return result(f"-rwxr-xr-x  1 root root {size} 2026-12-04 10:00 {command.split()[-1]}\n")
        if "@@qda-run" in command:
            outcome = run_result or result("done"+NL, seconds=1.0)
            return replace(outcome, stdout=session(outcome.stdout)) if outcome.stdout else outcome
        return result()
    return handler


def scripted_call(tmp_path, handler, environ=None, name="prog", size=2000, **params):
    place(tmp_path, f"bin/{name}", size)
    runner = Scripted(handler)
    ctx = ToolContext(runner, environ=environ or {}, workspace=tmp_path)
    return asyncio.run(run.make(ctx)(**{"binary": f"bin/{name}", **params})), runner


def test_the_default_time_is_30_seconds_and_the_users_limit_can_lower_it(tmp_path):
    out, runner = scripted_call(tmp_path, target())
    assert out["status"] == "ok" and ran(runner, "timeout -s KILL 30 /tmp/prog")
    out, runner = scripted_call(tmp_path, target(), environ={"QNX_MAX_RUN_SECONDS": "10"})
    assert ran(runner, "timeout -s KILL 10 /tmp/prog")


def test_a_time_above_the_users_limit_is_refused_and_names_the_setting(tmp_path):
    out, runner = scripted_call(tmp_path, target(), timeout_s=90)
    assert out["status"] == "error" and "limit of 60 s" in out["problem"]
    assert "QNX_MAX_RUN_SECONDS" in out["fix"] and "120" in out["fix"]
    assert runner.seen == []  # nothing was sent to the target


def test_the_user_can_raise_the_limit_but_never_past_the_hard_maximum(tmp_path):
    out, runner = scripted_call(tmp_path, target(), environ={"QNX_MAX_RUN_SECONDS": "100"}, timeout_s=90)
    assert out["status"] == "ok" and ran(runner, "timeout -s KILL 90 /tmp/prog")
    out, _ = scripted_call(tmp_path, target(), environ={"QNX_MAX_RUN_SECONDS": "120"}, timeout_s=121)
    assert out["status"] == "error"
    out, _ = scripted_call(tmp_path, target(), environ={"QNX_MAX_RUN_SECONDS": "300"})
    assert out["status"] == "error" and "QNX_MAX_RUN_SECONDS" in out["problem"]


def test_a_copy_of_the_wrong_size_is_refused(tmp_path):
    out, runner = scripted_call(tmp_path, target(size=1999))
    assert out["status"] == "error" and "1999" in out["problem"] and "2000" in out["problem"]
    assert not any("@@qda-run" in c for c in runner.seen)  # never run


def test_an_unreadable_size_is_reported_as_that(tmp_path):
    def handler(command):
        return result(err="ls: no such file", rc=1) if command.startswith("ls -l") else target()(command)
    out, _ = scripted_call(tmp_path, handler)
    assert out["status"] == "error" and "could not read the size" in out["problem"] and "no such file" in out["problem"]


def test_a_refused_connection_during_the_copy_is_tried_once_more(tmp_path):
    attempts = []

    def handler(command):
        if command.startswith("cat >"):
            attempts.append(command)
            if len(attempts) == 1:
                return result(err="ssh: connect to host 127.0.0.1 port 2222: Connection refused", rc=255)
        return target()(command)
    out, _ = scripted_call(tmp_path, handler)
    assert out["status"] == "ok" and len(attempts) == 2


def test_two_refused_connections_end_in_an_error_that_points_to_the_doctor(tmp_path):
    def handler(command):
        return result(err="ssh: connect to host 127.0.0.1 port 2222: Connection refused", rc=255) if command.startswith("cat >") else target()(command)
    out, runner = scripted_call(tmp_path, handler)
    assert out["status"] == "error" and "Connection refused" in out["problem"] and "qnx_doctor" in out["fix"]
    assert sum(c.startswith("cat >") for c in runner.seen) == 2


def test_starting_the_program_is_never_repeated(tmp_path):
    out, runner = scripted_call(tmp_path, target(run_result=result(err="ssh: Connection reset", rc=255)))
    assert out["status"] == "error" and "ssh could not run the program" in out["problem"]
    assert sum("@@qda-run" in c for c in runner.seen) == 1


def test_a_program_that_exits_255_after_printing_is_a_program_result_not_an_ssh_failure(tmp_path):
    out, _ = scripted_call(tmp_path, target(run_result=result("partial\n", rc=255)))
    assert out["status"] == "failed" and out["exit_code"] == 255 and out["stdout"] == "partial"


def test_a_program_the_target_failed_to_end_is_stopped_by_name(tmp_path):
    out, runner = scripted_call(tmp_path, target(run_result=result(rc=None, timed_out=True)), timeout_s=5)
    assert out["status"] == "failed" and out["timed_out"] and "stopped by name" in out["problem"]
    assert runner.seen[-1] == "slay -Q -s KILL prog"


def test_a_runner_failure_becomes_an_error_result(tmp_path):
    out, _ = scripted_call(tmp_path, lambda command: RunnerError("ssh was not found"))
    assert out["status"] == "error" and "ssh was not found" in out["problem"] and "qnx_doctor" in out["fix"]


def test_an_earlier_copy_of_the_same_program_is_stopped_before_the_new_one_is_copied(tmp_path):
    _, runner = scripted_call(tmp_path, target())
    assert runner.seen[0] == "slay -Q -s KILL prog" and runner.seen[1].startswith("cat >")


def test_only_one_deploy_or_run_happens_at_a_time(tmp_path):
    place(tmp_path, "bin/first", 2000)
    place(tmp_path, "bin/second", 2000)
    runner = Scripted(target())
    tool = run.make(ToolContext(runner, environ={}, workspace=tmp_path))

    async def both():
        return await asyncio.gather(tool(binary="bin/first"), tool(binary="bin/second"))

    results = asyncio.run(both())
    assert [r["status"] for r in results] == ["ok", "ok"]
    names = [re.search(r"(first|second)", c).group(1) for c in runner.seen]
    assert names == ["first"] * 4 + ["second"] * 4 or names == ["second"] * 4 + ["first"] * 4


def test_a_background_program_that_is_gone_and_left_no_exit_line_says_so(tmp_path):
    def handler(command):
        if command.startswith("tail -c"):
            return result("some output\n")
        return target()(command)
    out, _ = scripted_call(tmp_path, handler, background=True)
    assert out["status"] == "failed" and "left no exit status" in out["problem"] and out["output"] == "some output"


def test_arguments_reach_the_target_quoted_and_in_order(tmp_path):
    _, runner = scripted_call(tmp_path, target(), args=["one", "two=2", "/tmp/x"], timeout_s=5)
    assert ran(runner, "timeout -s KILL 5 /tmp/prog one two=2 /tmp/x")


def test_long_output_is_cut_and_control_characters_are_removed(tmp_path):
    noisy = "A" * 4000 + "\x1b[31mred\x1b[0m\x07"
    out, _ = scripted_call(tmp_path, target(run_result=result(noisy)))
    assert len(out["stdout"]) < 1600 and out["stdout"].endswith("[truncated]")
    clean, _ = scripted_call(tmp_path, target(run_result=result("\x1b[31mred\x1b[0m\x07 ok\n")))
    assert clean["stdout"] == "red ok"


# ---- refusals before anything is sent -----------------------------------------------
def refused(tmp_path, binary, prepare=None, **params):
    if prepare:
        prepare(tmp_path)
    runner = ReplayRunner({"calls": []})
    out = asyncio.run(run.make(ToolContext(runner, environ={}, workspace=tmp_path))(binary=binary, **params))
    assert runner.seen == [], "a refused call must not touch the target"
    return out


def test_a_program_built_for_aarch64_is_refused_with_the_right_path_to_use(tmp_path):
    out = refused(tmp_path, "p/nto/aarch64/o-le/p", prepare=lambda t: place(t, "p/nto/aarch64/o-le/p", machine=183))
    assert out["status"] == "error" and "aarch64le" in out["problem"] and "nto/x86_64/o/<name>" in out["fix"]


def test_an_object_file_is_refused_before_the_target_is_asked_and_the_linked_program_is_suggested(tmp_path):
    def prepare(t):
        place(t, "p/nto/x86_64/o/p", kind=3)
        place(t, "p/nto/x86_64/o/p.o", kind=1)  # what qnx_build leaves beside the program
    out = refused(tmp_path, "p/nto/x86_64/o/p.o", prepare=prepare)
    assert out["status"] == "error" and "is an object file" in out["problem"] and "not a program" in out["problem"]
    assert out["fix"] == "Pass p/nto/x86_64/o/p instead: it is the linked program."


def test_an_object_file_without_a_program_beside_it_gets_a_general_pointer(tmp_path):
    out = refused(tmp_path, "q/other.o", prepare=lambda t: place(t, "q/other.o", kind=1))
    assert "is an object file" in out["problem"] and "linked program" in out["fix"] and "instead" not in out["fix"]


def test_an_object_file_for_the_wrong_architecture_is_still_called_an_object_file(tmp_path):
    out = refused(tmp_path, "a.o", prepare=lambda t: place(t, "a.o", machine=183, kind=1))
    assert "is an object file" in out["problem"]


@pytest.mark.parametrize("kind, words", [(4, "a core dump"), (0, "not an executable (ELF type 0)"), (7, "not an executable (ELF type 7)")])
def test_other_elf_files_that_cannot_run_are_refused_by_what_they_are(tmp_path, kind, words):
    out = refused(tmp_path, "x", prepare=lambda t: place(t, "x", kind=kind))
    assert words in out["problem"]


@pytest.mark.parametrize("kind", [2, 3])
def test_an_executable_and_a_linked_program_both_pass_the_check(tmp_path, kind):
    place(tmp_path, "bin/prog", kind=kind)
    ctx = ToolContext(Scripted(target()), environ={}, workspace=tmp_path)
    assert asyncio.run(run.make(ctx)(binary="bin/prog"))["status"] == "ok"


def test_the_loader_is_not_checked_so_a_program_without_one_is_accepted(tmp_path):
    # a statically linked QNX program names no loader; the target itself refuses a bad one in under a second
    assert b"ldqnx" not in elf(2000)
    out, _ = scripted_call(tmp_path, target())
    assert out["status"] == "ok"


def test_a_file_that_is_not_a_program_is_refused(tmp_path):
    def prepare(t):
        (t / "p").mkdir()
        (t / "p" / "p.cpp").write_text("int main() {}\n")
    out = refused(tmp_path, "p/p.cpp", prepare=prepare)
    assert out["status"] == "error" and "not a QNX program" in out["problem"]


def test_a_missing_file_or_a_folder_is_refused_and_points_to_qnx_build(tmp_path):
    out = refused(tmp_path, "p/nto/x86_64/o/p")
    assert out["status"] == "error" and "is not a file" in out["problem"] and "qnx_build" in out["fix"]
    (tmp_path / "folder").mkdir()
    assert refused(tmp_path, "folder")["status"] == "error"


def test_a_path_outside_the_workspace_is_refused(tmp_path):
    out = refused(tmp_path / "work", "../elsewhere/p", prepare=lambda t: t.mkdir())
    assert out["status"] == "error" and "inside the workspace" in out["problem"]


def test_a_name_the_target_cannot_use_is_refused(tmp_path):
    out = refused(tmp_path, "bin/my program", prepare=lambda t: place(t, "bin/my program"))
    assert out["status"] == "error" and "cannot be used on the target" in out["problem"]


def test_a_name_too_long_for_its_log_file_is_refused_only_in_the_background(tmp_path):
    name = "n" * 60
    place(tmp_path, f"bin/{name}")
    ctx = ToolContext(ReplayRunner({"calls": []}), environ={}, workspace=tmp_path)
    assert isinstance(run._locate(ctx, f"bin/{name}", False), tuple)
    assert run._locate(ctx, f"bin/{name}", True)["status"] == "error"


def test_a_program_larger_than_the_limit_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "MAX_BINARY_BYTES", 1000)
    out = refused(tmp_path, "bin/big", prepare=lambda t: place(t, "bin/big", size=2000))
    assert out["status"] == "error" and "limit is 1000" in out["problem"]


# ---- through the MCP protocol --------------------------------------------------------
def call_over_mcp(tmp_path, arguments, scenario="ok"):
    chosen = RUN_SCENARIOS[scenario]
    place(tmp_path, chosen.binary, remote_size(scenario))
    runner = ReplayRunner({"calls": scenario_calls(scenario)})
    server, _ = build_server({}, context=ToolContext(runner, environ={}, workspace=tmp_path))

    async def go():
        async with Client(server) as client:
            return await client.call_tool("qnx_run", arguments)

    return asyncio.run(go()), runner


def test_the_tool_works_over_the_protocol_and_returns_one_compact_json_block(tmp_path):
    result_, _ = call_over_mcp(tmp_path, {"binary": RUN_SCENARIOS["ok"].binary, "args": ["ok"], "timeout_s": 5})
    assert len(result_.content) == 1 and not result_.is_error
    text = result_.content[0].text
    data = json.loads(text)
    assert data["status"] == "ok" and "\n" not in text


@pytest.mark.parametrize("arguments", [
    {},                                                    # no program
    {"binary": "p", "timeout_s": 0},
    {"binary": "p", "timeout_s": 121},                     # past the hard maximum
    {"binary": "p", "timeout_s": 300},
    {"binary": "p", "args": ["a;b"]},                      # a shell metacharacter
    {"binary": "p", "args": ["$(id)"]},
    {"binary": "p", "args": ["x"] * 9},                    # more than 8
    {"binary": "p", "args": "ok"},                         # a string, not a list
    {"binary": "p", "background": "maybe"},
    {"binary": "x" * 301},
])
def test_parameters_are_validated_by_the_server_before_the_tool_runs(tmp_path, arguments):
    result_, runner = call_over_mcp(tmp_path, arguments)
    assert result_.is_error and runner.seen == []


def test_a_run_notes_when_the_program_started_for_qnx_logs_and_a_refused_run_does_not(tmp_path):
    chosen = RUN_SCENARIOS["ok"]
    place(tmp_path, chosen.binary, remote_size("ok"))
    ctx = ToolContext(ReplayRunner({"calls": scenario_calls("ok")}), environ={}, workspace=tmp_path)
    assert ctx.runs == {} and ctx.last_arch is None
    refused = asyncio.run(run.make(ctx)(binary="no/such/program"))
    assert refused["status"] == "error" and ctx.runs == {}
    asyncio.run(run.make(ctx)(binary=chosen.binary, args=list(chosen.args), timeout_s=chosen.timeout_s))
    assert list(ctx.runs) == ["x86_64"] and ctx.last_arch == "x86_64"
