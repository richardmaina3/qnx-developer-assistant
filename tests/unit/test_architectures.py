"""Two targets, chosen by architecture: x86_64 always, aarch64le when the user has set one up.

The agent never names a host. qnx_run reads the program's ELF architecture and uses the alias for it; qnx_processes and
qnx_logs take an optional arch that defaults to the architecture of the last run; qnx_doctor checks the second target
only when it is set up; qnx_new_project names the aarch64 binary only then. With one target nothing changes.

These tests use scripted targets that record which alias every command went to. The real aarch64 target is covered
by the live tests in test_architectures_live.py.
"""

import asyncio
import json
from pathlib import Path

import pytest
from mcp import Client

from crashkit import fake_sdp_env, replayer
from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx import ssh
from qnx_dev_assistant.qnx.runner import RunResult
from qnx_dev_assistant.server.app import build_server, strip_titles
from qnx_dev_assistant.tools.core import doctor, logs, new_project, processes, run

NL = chr(10)
X86, A64 = "qnx-qemu", "qnx-qemu-aarch64"
ONE = {}                                                       # one target: today's configuration
TWO = {"QNX_TARGET_ALIAS_AARCH64": A64}                        # both
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
UNAME_X86 = "QNX qemu-qnx800-x86_64 8.0.0 2026/06/05-16:21:14EDT x86pc x86_64" + NL


def captured(fixture, scenario=None):
    data = json.loads((FIXTURES / fixture).read_text(encoding="utf-8"))
    return [call for call in data["calls"] if scenario is None or call.get("scenario") == scenario]


UNAME_A64 = next(call["stdout"] for call in captured("target-basic-aarch64.json") if call["argv"][-1] == "uname -a")   # as the aarch64 target printed it


class Recorder:
    """A target that answers every command from a function and notes which alias each one went to."""

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    async def run(self, argv, **kwargs):
        alias, command = argv[-2], argv[-1]
        self.calls.append((alias, command))
        out = self.answer(alias, command)
        return out if isinstance(out, RunResult) else RunResult(argv=tuple(argv), returncode=0, stdout=out, stderr="", duration_s=0.1, timed_out=False)

    @property
    def aliases(self):
        return {alias for alias, _ in self.calls}


# ---- the aliases ------------------------------------------------------------------------------------------------
def test_without_the_second_variable_there_is_one_target_and_no_default_for_the_other():
    assert ssh.target_aliases({}) == {"x86_64": X86} and ssh.aarch64_alias({}) is None
    assert ssh.target_aliases({"QNX_TARGET_ALIAS_AARCH64": "  "}) == {"x86_64": X86}   # blank counts as not set


def test_with_both_variables_each_architecture_has_its_alias():
    env = {"QNX_TARGET_ALIAS": "board-1", "QNX_TARGET_ALIAS_AARCH64": "board-2"}
    assert ssh.target_aliases(env) == {"x86_64": "board-1", "aarch64le": "board-2"}


@pytest.mark.parametrize("bad", ["a b", "a;b", "$(id)", "-x", "a/b", "x" * 65])
def test_the_second_alias_is_checked_like_the_first(bad):
    with pytest.raises(ssh.TemplateError):
        ssh.aarch64_alias({"QNX_TARGET_ALIAS_AARCH64": bad})


def test_two_targets_cannot_share_one_alias():
    with pytest.raises(ssh.TemplateError, match="different"):
        ssh.aarch64_alias({"QNX_TARGET_ALIAS_AARCH64": X86})
    with pytest.raises(ssh.TemplateError, match="different"):
        ssh.target_aliases({"QNX_TARGET_ALIAS": "same", "QNX_TARGET_ALIAS_AARCH64": "same"})


# ---- the context ------------------------------------------------------------------------------------------------------
def context(env, runner=None, workspace=None):
    return ToolContext(runner or Recorder(lambda a, c: ""), environ=env, workspace=workspace)


def test_the_target_to_look_at_defaults_to_the_last_run_then_x86_64():
    ctx = context(TWO)
    assert ctx.target_for(None) == ("x86_64", X86)
    ctx.note_run("aarch64le", 5.0)
    assert ctx.target_for(None) == ("aarch64le", A64) and ctx.target_for("x86_64") == ("x86_64", X86)
    ctx.note_run("x86_64", 9.0)
    assert ctx.target_for(None) == ("x86_64", X86) and ctx.runs == {"aarch64le": 5.0, "x86_64": 9.0}


def test_an_architecture_that_is_not_set_up_is_a_message_that_says_how_to_set_it_up():
    ctx = context(ONE)
    message = ctx.target_for("aarch64le")
    assert isinstance(message, str) and "QNX_TARGET_ALIAS_AARCH64" in message and "aarch64-target.md" in message
    assert ctx.target_for(None) == ("x86_64", X86) and not ctx.has_aarch64 and context(TWO).has_aarch64


# ---- qnx_run -----------------------------------------------------------------------------------------------------------
def place(tmp_path, relative, machine, size=2000):
    head = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8) + (3).to_bytes(2, "little") + machine.to_bytes(2, "little")
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + bytes(size - len(head)))


def target(size=2000):
    def answer(alias, command):
        if command.startswith("ls -l"):
            return f"-rwxr-xr-x  1 root root {size} 2026-12-04 10:00 /tmp/prog" + NL
        if "@@qda-run" in command:
            return "@@qda-pids" + NL + "     pid" + NL + "       1" + NL + "@@qda-run" + NL + "hello" + NL + NL + "@@qda-log" + NL + "E 0" + NL + "T 0" + NL
        return ""
    return answer


def run_program(tmp_path, env, relative, machine, **params):
    place(tmp_path, relative, machine)
    recorder = Recorder(target())
    ctx = context(env, recorder, tmp_path)
    return asyncio.run(run.make(ctx)(binary=relative, timeout_s=5, **params)), recorder, ctx


def test_an_x86_64_program_goes_to_the_x86_64_target_even_when_both_are_set_up(tmp_path):
    out, recorder, ctx = run_program(tmp_path, TWO, "p/nto/x86_64/o/prog", 62)
    assert out["status"] == "ok" and recorder.aliases == {X86} and ctx.last_arch == "x86_64"


def test_an_aarch64_program_goes_to_the_aarch64_target_for_every_step(tmp_path):
    out, recorder, ctx = run_program(tmp_path, TWO, "p/nto/aarch64/o-le/prog", 183)
    assert out["status"] == "ok" and out["stdout"] == "hello"
    assert recorder.aliases == {A64} and len(recorder.calls) >= 4   # stop, copy, size, run: all on the same target
    assert ctx.last_arch == "aarch64le" and list(ctx.runs) == ["aarch64le"]


def test_a_background_aarch64_program_uses_the_aarch64_target_too(tmp_path):
    _, recorder, _ = run_program(tmp_path, TWO, "p/nto/aarch64/o-le/prog", 183, background=True)
    assert recorder.aliases == {A64} and any("slay -p prog" in command for _, command in recorder.calls)


def test_an_aarch64_program_with_no_aarch64_target_is_refused_before_anything_is_sent(tmp_path):
    out, recorder, ctx = run_program(tmp_path, ONE, "p/nto/aarch64/o-le/prog", 183)
    assert out["status"] == "error" and "no aarch64le target is set up" in out["problem"]
    assert "nto/x86_64/o/" in out["fix"] and "QNX_TARGET_ALIAS_AARCH64" in out["fix"] and "aarch64-target.md" in out["fix"]
    assert recorder.calls == [] and ctx.runs == {} and ctx.last_arch is None


def test_the_run_of_one_architecture_does_not_move_the_other_ones_log_window(tmp_path):
    ctx = context(TWO)
    ctx.note_run("x86_64", 10.0)
    ctx.note_run("aarch64le", 20.0)
    assert ctx.runs["x86_64"] == 10.0   # a run on aarch64 leaves the x86_64 window where it was


# ---- qnx_logs and qnx_processes ----------------------------------------------------------------------------------
def log_answer(alias, command):
    if command.startswith("date"):
        return "12 07 10:00:00" + NL + "     pid,    start time" + NL + "       1,Jan 01  1970" + NL
    if "awk" in command:
        return "E 0" + NL + "T 0" + NL
    return ""


def call_logs(env, setup=None, **params):
    recorder = Recorder(log_answer)
    ctx = context(env, recorder)
    if setup:
        setup(ctx)
    return asyncio.run(logs.make(ctx)(**params)), recorder


def test_logs_look_at_the_x86_64_target_by_default_and_do_not_mention_architecture_with_one_target():
    out, recorder = call_logs(ONE)
    assert recorder.aliases == {X86} and "arch" not in out


def test_logs_follow_the_architecture_of_the_last_run_and_say_which_target_answered():
    out, recorder = call_logs(TWO, lambda ctx: ctx.note_run("aarch64le", 0.0))
    assert recorder.aliases == {A64} and out["arch"] == "aarch64le"


def test_an_architecture_named_in_the_call_wins_over_the_last_run():
    out, recorder = call_logs(TWO, lambda ctx: ctx.note_run("aarch64le", 0.0), arch="x86_64")
    assert recorder.aliases == {X86} and out["arch"] == "x86_64"
    out, recorder = call_logs(TWO, program="demo", arch="aarch64le")
    assert recorder.aliases == {A64} and out["arch"] == "aarch64le"


def test_logs_for_a_target_that_is_not_set_up_say_so_and_ask_nothing_of_the_target():
    out, recorder = call_logs(ONE, arch="aarch64le")
    assert out["status"] == "error" and "QNX_TARGET_ALIAS_AARCH64" in out["problem"] and recorder.calls == []


def test_the_log_window_starts_at_the_last_run_on_the_same_architecture(monkeypatch):
    monkeypatch.setattr(logs, "CLOCK", lambda: 100.0)
    def setup(ctx):
        ctx.note_run("x86_64", 90.0)       # 10 s ago
        ctx.note_run("aarch64le", 40.0)    # 60 s ago, and the last run
    x86, _ = call_logs(TWO, setup, arch="x86_64")
    assert "since the last qnx_run, from Dec 07 09:59:48 on the target" in x86["window"]      # 10 s since the run, plus the 2 s margin
    last, _ = call_logs(TWO, setup)                                                          # the last run was on aarch64
    assert "since the last qnx_run, from Dec 07 09:58:58 on the target" in last["window"]    # 60 s since that run, plus the margin


def pidin_listing():
    data = json.loads((FIXTURES / "processes-scenarios.json").read_text(encoding="utf-8"))
    return next(c["stdout"] for c in data["calls"] if "pidin -F" in c["argv"][-1])


def call_processes(env, setup=None, **params):
    listing = pidin_listing()
    recorder = Recorder(lambda alias, command: listing)
    ctx = context(env, recorder)
    if setup:
        setup(ctx)
    return asyncio.run(processes.make(ctx)(**params)), recorder


def test_processes_default_to_the_last_runs_target_and_can_be_pointed_at_the_other():
    out, recorder = call_processes(TWO, lambda ctx: ctx.note_run("aarch64le", 0.0))
    assert recorder.aliases == {A64} and out["arch"] == "aarch64le"
    out, recorder = call_processes(TWO, lambda ctx: ctx.note_run("aarch64le", 0.0), arch="x86_64")
    assert recorder.aliases == {X86} and out["arch"] == "x86_64"


def test_processes_with_one_target_are_unchanged():
    out, recorder = call_processes(ONE)
    assert recorder.aliases == {X86} and "arch" not in out and out["status"] == "ok"
    refused, none = call_processes(ONE, arch="aarch64le")
    assert refused["status"] == "error" and none.calls == []


# ---- qnx_doctor --------------------------------------------------------------------------------------------------
def doctor_answer(a64_uname=UNAME_A64, a64_up=True):
    def answer(alias, command):
        if alias == A64 and not a64_up:
            return RunResult(argv=(), returncode=255, stdout="", stderr="ssh: connect to host 127.0.0.1 port 2223: Connection refused", duration_s=0.1, timed_out=False)
        if command == "echo ok":
            return "ok" + NL
        if command == "uname -a":
            return a64_uname if alias == A64 else UNAME_X86
        return ""
    return answer


def call_doctor(env, answer):
    ctx = ToolContext(Recorder(answer), environ=env, sdp_env={"QNX_TARGET": "C:/sdp/target/qnx", "PATH": ""})
    return asyncio.run(doctor.make(ctx)()), ctx.runner


def checks_of(result):
    return result["passed"] + [p["check"] for p in result["problems"]]


def test_with_one_target_the_doctor_never_mentions_the_other():
    result, recorder = call_doctor(ONE, doctor_answer())
    assert "target_aarch64" not in checks_of(result) and "aarch64" not in json.dumps(result["info"]) and recorder.aliases == {X86}


def test_with_both_targets_the_doctor_checks_the_second_one_as_its_own_part():
    result, recorder = call_doctor(TWO, doctor_answer())
    assert "target_aarch64" in result["passed"] and recorder.aliases == {X86, A64}
    assert result["info"]["target_aarch64"] == "QNX 8.0.0 aarch64le" and result["info"]["target"] == "QNX 8.0.0"


def test_an_aarch64_target_that_is_down_is_a_problem_of_that_target_with_its_own_steps():
    result, _ = call_doctor(TWO, doctor_answer(a64_up=False))
    problem = next(p for p in result["problems"] if p["check"] == "target_aarch64")
    assert problem["problem"].startswith("aarch64 target:") and problem["cause"] == "down"
    assert "target" in result["passed"] and not any(p["check"] == "target" for p in result["problems"])   # the x86_64 target is fine
    text = json.dumps(problem["steps"])
    assert "aarch64-target.md" in text and "2223" in text


def test_a_second_alias_that_points_at_the_x86_64_target_is_named_as_the_mistake():
    result, _ = call_doctor(TWO, doctor_answer(a64_uname=UNAME_X86))
    problem = next(p for p in result["problems"] if p["check"] == "target_aarch64")
    assert problem["cause"] == "wrong_architecture" and "not an aarch64le target" in problem["problem"] and "x86_64" in problem["problem"]


def test_the_alias_block_the_doctor_prints_for_the_second_target_uses_its_port():
    steps = doctor._ssh_steps("alias", A64, "aarch64le")
    assert "Port 2223" in steps[0]["command"] and "QNX_TARGET_ALIAS_AARCH64" in steps[0]["command"] and f"Host {A64}" in steps[0]["command"]
    assert "Port 2222" in doctor._ssh_steps("alias", X86)[0]["command"]


# ---- qnx_new_project ---------------------------------------------------------------------------------------------------
def make_project(tmp_path, env):
    from unittest import mock
    ok = {"status": "ok", "project": "x", "builds": []}
    ctx = context(env, workspace=tmp_path)
    with mock.patch.object(new_project.qnx_build, "make", lambda _ctx: mock.AsyncMock(return_value=ok)):
        return asyncio.run(new_project.make(ctx)(template="message_passing", name="pingpong"))


def test_the_new_project_result_is_the_same_with_one_target(tmp_path):
    out = make_project(tmp_path, ONE)
    assert all("binary_aarch64" not in p for p in out["projects"]) and not any("aarch64" in step for step in out["next"])


def test_with_an_aarch64_target_each_project_names_its_aarch64_binary_and_one_next_line_says_how_to_use_it(tmp_path):
    out = make_project(tmp_path, TWO)
    assert [p["binary_aarch64"] for p in out["projects"]] == ["pingpong_server/nto/aarch64/o-le/pingpong_server", "pingpong_client/nto/aarch64/o-le/pingpong_client"]
    assert out["next"][-1] == "to run on the aarch64 target, pass binary_aarch64 to qnx_run instead" and out["projects"][0]["binary"].endswith("o/pingpong_server")


# ---- the tool list -----------------------------------------------------------------------------------------------------
def test_the_two_tools_that_choose_a_target_offer_arch_and_the_others_do_not():
    server, _ = build_server({})

    async def listed():
        async with Client(server) as client:
            return {t.name: t for t in (await client.list_tools()).tools}

    tools = asyncio.run(listed())
    for name in ("qnx_logs", "qnx_processes"):
        assert tools[name].input_schema["properties"]["arch"]["anyOf"][0]["enum"] == ["x86_64", "aarch64le"]
    for name in ("qnx_run", "qnx_new_project", "qnx_doctor"):
        assert "arch" not in tools[name].input_schema.get("properties", {})   # run picks it from the program; the others need no choice


def test_generated_titles_are_removed_from_every_schema_and_nothing_else():
    schema = {"title": "Args", "type": "object", "properties": {"title": {"type": "string", "title": "Title"}, "n": {"anyOf": [{"type": "integer", "title": "N"}, {"type": "null"}], "title": "N"}}}
    assert strip_titles(schema) == {"type": "object", "properties": {"title": {"type": "string"}, "n": {"anyOf": [{"type": "integer"}, {"type": "null"}]}}}
    server, _ = build_server({})

    async def listed():
        async with Client(server) as client:
            return (await client.list_tools()).tools

    for tool in asyncio.run(listed()):
        assert all("title" not in prop for prop in tool.input_schema.get("properties", {}).values()) and "title" not in tool.input_schema


# ---- real output from the aarch64 target ------------------------------------------------------------------------------
from qnx_dev_assistant.fixtures.capture import AARCH64_SCENARIOS, RUN_SCENARIOS, SIGNAL_SCENARIOS  # noqa: E402
from qnx_dev_assistant.qnx.replay import ReplayRunner  # noqa: E402

EXPECTED_AARCH64 = {
    "ok": {"status": "ok", "exit_code": 0, "stdout": "run_modes: ok" + NL + "run_modes: finished normally"},
    "fail": {"status": "failed", "exit_code": 3, "stderr": "run_modes: failing on purpose"},
    "usage_error": {"status": "failed", "exit_code": 2},
    "hang": {"status": "failed", "exit_code": 137, "timed_out": True, "stdout": "run_modes: waiting to be stopped"},
    "client_with_server": {"status": "ok", "exit_code": 0, "stdout": 'message_client: reply "pong: hello"'},
    "client_without_server": {"status": "failed", "exit_code": 1},
    "log_ok": {"status": "ok", "exit_code": 0, "stdout": "log_writer: processed 128 samples"},
    "log_fail": {"status": "failed", "exit_code": 1},
    "log_crash": {"status": "failed", "exit_code": 139, "stdout": "log_writer: reading"},
    "signal_11": {"status": "failed", "exit_code": 139},
    "signal_6": {"status": "failed", "exit_code": 134},
}


def replay_aarch64(tmp_path, scenario):
    chosen = AARCH64_SCENARIOS[scenario]
    calls = captured("run-scenarios-aarch64.json", scenario)
    size = int(next(c for c in calls if c["argv"][-1].startswith("ls -l "))["stdout"].split()[4])
    place(tmp_path, chosen.binary, 183, size)
    ctx = ToolContext(replayer(calls), environ=TWO, workspace=tmp_path, sdp_env=fake_sdp_env(tmp_path))
    out = asyncio.run(run.make(ctx)(binary=chosen.binary, args=list(chosen.args), timeout_s=chosen.timeout_s, background=chosen.background))
    return out, ctx


def test_every_captured_aarch64_scenario_has_an_expectation_and_the_other_way_round():
    assert {c["scenario"] for c in captured("run-scenarios-aarch64.json")} == set(AARCH64_SCENARIOS) == set(EXPECTED_AARCH64)


@pytest.mark.parametrize("scenario", sorted(EXPECTED_AARCH64))
def test_each_aarch64_run_gives_the_result_the_x86_64_run_gives(tmp_path, scenario):
    out, ctx = replay_aarch64(tmp_path, scenario)
    for key, value in EXPECTED_AARCH64[scenario].items():
        assert out[key] == value, out
    assert ctx.last_arch == "aarch64le"


def test_the_aarch64_signal_exit_statuses_are_the_x86_64_ones_and_carry_the_same_explanations(tmp_path):
    for scenario, name in (("signal_11", "SIGSEGV"), ("signal_6", "SIGABRT")):
        out, _ = replay_aarch64(tmp_path, scenario)
        assert name in out["hints"][0]["cause"]


def test_a_program_that_fails_and_prints_nothing_returns_the_same_reason_from_the_aarch64_log(tmp_path):
    out, _ = replay_aarch64(tmp_path, "log_fail")
    lines = out["log"]["lines"]
    assert [(l["severity"], l["code"]) for l in lines] == [("error", 7), ("critical", 7)]
    assert lines[0]["msg"] == "log_writer: cannot open /etc/log_writer.conf: errno 2 (No such file or directory)"
    assert out["log"]["also_logged"] == "log_writer: 1 info" and "stdout" not in out


def test_the_aarch64_scenarios_are_the_x86_64_ones_for_the_same_programs_built_for_aarch64le():
    for name, scenario in AARCH64_SCENARIOS.items():
        original = RUN_SCENARIOS.get(name) or SIGNAL_SCENARIOS[name]
        assert scenario.args == original.args and scenario.binary == original.binary.replace("nto/x86_64/o/", "nto/aarch64/o-le/")
        assert "x86_64" not in scenario.binary and all("x86_64" not in b for b, *_ in scenario.setup)


def test_every_command_in_the_aarch64_capture_went_to_the_aarch64_alias():
    assert {call["argv"][-2] for call in captured("run-scenarios-aarch64.json") if call["argv"][0] == "ssh"} == {A64}   # the host gdb calls name no alias
    assert {call["argv"][-2] for call in captured("target-basic-aarch64.json")} == {A64}


def test_the_captured_aarch64_target_says_aarch64le_and_the_same_release_as_the_x86_64_one():
    words = UNAME_A64.split()
    assert words[-1] == "aarch64le" and words[2] == "8.0.0"
    assert UNAME_X86.split()[2] == "8.0.0"
