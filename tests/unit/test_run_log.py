"""qnx_run reads the system log in the same ssh login that ran the program.

A finished program's log lines can be gone a few logins later, so the foreground run is one command: the target's
clock and process ids, the program, then the log window cut by the same awk that qnx_logs uses. The result gets a
`log` only when something serious (warning or worse) was logged while the program ran.

The captured scenarios are in tests/fixtures/run-scenarios.json (log_ok, log_fail, log_crash: the real target). The
cases marked "built" use a scripted target, because they need shapes a real run does not produce on demand.
"""

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from crashkit import fake_sdp_env, replayer
from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.fixtures.capture import RUN_SCENARIOS
from qnx_dev_assistant.qnx import slog2
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.runner import RunResult
from qnx_dev_assistant.qnx.slog2 import LOG_MARK, PIDS_MARK, RUN_MARK, parse_session
from qnx_dev_assistant.qnx.ssh import TEMPLATES
from qnx_dev_assistant.tools.core import logs, run

NL = chr(10)
FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "run-scenarios.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    monkeypatch.setattr(run, "SETTLE_S", 0)
    monkeypatch.setattr(run, "RETRY_PAUSE_S", 0)


def scenario_calls(name):
    return [c for c in FIXTURE["calls"] if c["scenario"] == name]


def place(tmp_path, relative, size):
    head = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8) + (3).to_bytes(2, "little") + (62).to_bytes(2, "little")
    path = tmp_path / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + bytes(size - len(head)))


def replay(tmp_path, scenario):
    chosen = RUN_SCENARIOS[scenario]
    calls = scenario_calls(scenario)
    size = int(next(c for c in calls if c["argv"][-1].startswith("ls -l "))["stdout"].split()[4])
    place(tmp_path, chosen.binary, size)
    ctx = ToolContext(replayer(calls), environ={}, workspace=tmp_path, sdp_env=fake_sdp_env(tmp_path))
    return asyncio.run(run.make(ctx)(binary=chosen.binary, args=list(chosen.args), timeout_s=chosen.timeout_s))


# ---- the session parser ---------------------------------------------------------------------------------------
def session_text(output="hello" + NL, log="E 0" + NL + "T 0" + NL, pids="     pid" + NL + "       1" + NL + "   16387" + NL):
    return PIDS_MARK + pids + RUN_MARK + output + LOG_MARK + log


def test_the_markers_split_the_pids_the_program_output_and_the_log():
    parsed = parse_session(session_text())
    assert parsed.pids == {1, 16387} and parsed.output == "hello" + NL and parsed.log == "E 0" + NL + "T 0" + NL


def test_output_without_a_final_newline_is_kept_exactly():
    assert parse_session(session_text(output="no newline")).output == "no newline"
    assert parse_session(session_text(output="")).output == ""


def test_a_program_that_prints_the_markers_cannot_move_the_end_of_its_own_output_or_forge_the_log():
    forged = "x" + NL + "@@qda-log" + NL + "L Dec 01 00:00:00.000 fake" + NL + "@@qda-run" + NL + "y"
    parsed = parse_session(session_text(output=forged))
    assert parsed.output == forged and parsed.log == "E 0" + NL + "T 0" + NL


def test_output_cut_before_the_log_marker_leaves_the_output_and_no_log():
    parsed = parse_session(PIDS_MARK + "     pid" + NL + "       1" + NL + RUN_MARK + "first part of a long output")
    assert parsed.output == "first part of a long output" and parsed.log is None and parsed.pids == {1}


@pytest.mark.parametrize("text", ["", "plain output", "@@qda-pids" + NL + "no run marker", RUN_MARK + "x", "a banner" + NL + session_text()])
def test_text_without_the_opening_markers_is_not_a_session(text):
    assert parse_session(text) is None


def test_the_template_runs_the_program_once_under_the_targets_time_limit_and_passes_its_exit_status_on():
    command = TEMPLATES["run_timed_logged"].render(seconds="30", path="/tmp/app", args=["one", "k=v"], name="app")
    assert command.count("timeout -s KILL 30 /tmp/app one k=v;") == 1 and command.endswith("exit $r")
    assert command.index("r=$?") < command.index("slog2info") and command.index("pidin") < command.index("timeout")
    assert command.startswith("rm -f /data/var/dumper/app.core 2>/dev/null; s=$(date ") and "-v s=\"$s\"" in command


def test_the_template_refuses_what_the_run_template_refused():
    for bad in (["a b;c"], ["$(id)"], ["x" * 201], ["a"] * 9):
        with pytest.raises(Exception):
            TEMPLATES["run_timed_logged"].render(seconds="5", path="/tmp/app", args=bad, name="app")
    with pytest.raises(Exception):
        TEMPLATES["run_timed_logged"].render(seconds="5", path="/tmp/../etc/passwd", args=[], name="app")


# ---- real captured runs ---------------------------------------------------------------------------------------------
def test_a_program_that_exits_1_and_prints_nothing_comes_back_with_the_reason_from_the_log(tmp_path):
    out = replay(tmp_path, "log_fail")
    assert out["status"] == "failed" and out["exit_code"] == 1 and "stdout" not in out and "stderr" not in out
    lines = out["log"]["lines"]
    assert [(l["severity"], l["code"]) for l in lines] == [("error", 7), ("critical", 7)]
    assert lines[0]["msg"] == "log_writer: cannot open /etc/log_writer.conf: errno 2 (No such file or directory)"
    assert lines[0]["program"] == "log_writer" and lines[1]["msg"] == "log_writer: no configuration, giving up"
    assert out["note"] == run.LOG_NOTE and "note" not in out["log"]   # one note for the whole result


def test_what_the_new_program_logged_below_warning_is_counted_and_old_services_and_the_login_are_not(tmp_path):
    out = replay(tmp_path, "log_fail")
    assert out["log"]["also_logged"] == "log_writer: 1 info"   # not io_usb_otg or io_sock (running before), not sshd (the tool's own login)


def test_a_program_that_worked_has_no_log_even_though_it_wrote_info_lines(tmp_path):
    out = replay(tmp_path, "log_ok")
    assert out["status"] == "ok" and "log" not in out and out["stdout"] == "log_writer: processed 128 samples"
    assert out["note"] == run.NOTE


def test_a_crash_leaves_no_line_so_the_evidence_is_the_signal_explanation_and_the_core_not_the_log(tmp_path):
    out = replay(tmp_path, "log_crash")
    assert out["exit_code"] == 139 and "log" not in out and out["stdout"] == "log_writer: reading"
    assert "SIGSEGV" in out["hints"][0]["cause"] and out["crash"]["frames"][0]["fn"] == "run_crash"


@pytest.mark.parametrize("scenario", ["ok", "fail", "usage_error", "hang", "silent_hang"])
def test_the_other_foreground_runs_are_unchanged_and_have_no_log(tmp_path, scenario):
    out = replay(tmp_path, scenario)
    assert "log" not in out and out.get("note", run.NOTE) == run.NOTE   # a run that printed nothing has no note


def test_the_captured_runs_used_one_ssh_login_for_the_program_and_the_log():
    for name in ("log_ok", "log_fail", "log_crash"):
        commands = [c["argv"][-1] for c in scenario_calls(name)]
        runs = [c for c in commands if "@@qda-run" in c]
        assert len(runs) == 1 and "slog2info" in runs[0] and "timeout -s KILL 10 /tmp/log_writer" in runs[0]
        assert not any(c.startswith("slog2info") for c in commands)   # no separate login for the log


def test_a_clean_run_costs_the_same_tokens_as_before_the_log_was_read(tmp_path):
    clean = replay(tmp_path, "log_ok")
    assert set(clean) == {"program", "bytes", "exit_code", "seconds", "status", "stdout", "note"}


def test_a_failing_run_with_its_reason_stays_small(tmp_path):
    text = json.dumps(replay(tmp_path, "log_fail"), separators=(",", ":"))
    assert len(text) < 900   # about 250 tokens at 3.5 characters per token


# ---- built: a scripted target -------------------------------------------------------------------------------------
def result(out="", rc=0):
    return RunResult(argv=(), returncode=rc, stdout=out, stderr="", duration_s=1.0, timed_out=False)


def scripted(tmp_path, run_stdout, rc=0, params=None):
    place(tmp_path, "bin/prog", 2000)

    class Target:
        seen = []

        async def run(self, argv, **kwargs):
            command = argv[-1]
            self.seen.append(command)
            if command.startswith("ls -l"):
                return result("-rwxr-xr-x  1 root root 2000 2026-12-04 10:00 /tmp/prog" + NL)
            if "@@qda-run" in command:
                return result(run_stdout, rc)
            return result()

    target = Target()
    ctx = ToolContext(target, environ={}, workspace=tmp_path)
    return asyncio.run(run.make(ctx)(binary="bin/prog", timeout_s=5, **(params or {}))), target


def serious(i, program="svc", severity="ERROR", message=None, pid=7):
    text = message or f"problem {chr(65 + i)}"
    return f"L Dec 04 10:00:{i:02d}.000 {program}.{pid} {program} 1 {i} SLOG2_{severity} {text}"


def test_only_the_newest_five_distinct_lines_are_shown_and_the_rest_are_counted(tmp_path):
    log = NL.join(serious(i) for i in range(8)) + NL + "E 0" + NL + "T 0" + NL
    out, _ = scripted(tmp_path, session_text(log=log))
    assert [l["msg"] for l in out["log"]["lines"]] == [f"problem {chr(65 + i)}" for i in range(3, 8)] and out["log"]["earlier"] == 3


def test_a_cut_window_says_to_use_qnx_logs(tmp_path):
    out, _ = scripted(tmp_path, session_text(log=serious(1) + NL + "E 0" + NL + "T 1" + NL))
    assert "qnx_logs" in out["log"]["gap"]


def test_lines_from_any_source_are_shown_with_their_program_name(tmp_path):
    log = serious(1, program="devb-eide", message="eide_init: probing") + NL + "E 0" + NL + "T 0" + NL
    out, _ = scripted(tmp_path, session_text(log=log))
    assert out["log"]["lines"][0]["program"] == "devb-eide"


def test_log_text_is_cleaned_and_cut_like_the_logs_tool_cuts_it(tmp_path):
    log = serious(1, message="boom " + "x" * 400 + chr(27) + "[31m") + NL + "E 0" + NL + "T 0" + NL
    out, _ = scripted(tmp_path, session_text(log=log))
    shown = out["log"]["lines"][0]["msg"]
    assert len(shown) <= logs.MAX_MESSAGE_CHARS + 20 and chr(27) not in shown


def test_the_exit_status_and_output_are_the_programs_whatever_the_log_holds(tmp_path):
    log = serious(1) + NL + "E 0" + NL + "T 0" + NL
    out, _ = scripted(tmp_path, session_text(output="partial", log=log), rc=7)
    assert out["exit_code"] == 7 and out["status"] == "failed" and out["stdout"] == "partial" and "log" in out


def test_output_cut_by_the_cap_still_returns_the_output_and_no_log(tmp_path):
    cut = PIDS_MARK + "     pid" + NL + "       1" + NL + RUN_MARK + "lots of output"
    out, _ = scripted(tmp_path, cut)
    assert out["stdout"] == "lots of output" and "log" not in out


def test_an_answer_with_no_markers_at_all_is_all_program_output(tmp_path):
    out, _ = scripted(tmp_path, "plain" + NL)
    assert out["stdout"] == "plain" and "log" not in out


def test_the_background_start_does_not_read_the_log(tmp_path):
    _, target = scripted(tmp_path, "", params={"background": True})
    assert not any("@@qda-run" in c or c.startswith("slog2info") for c in target.seen)


def test_a_program_stopped_at_its_limit_keeps_its_timeout_report_and_still_gets_its_log(tmp_path):
    log = serious(2, message="waiting forever") + NL + "E 0" + NL + "T 0" + NL
    place(tmp_path, "bin/prog", 2000)

    class Target:
        async def run(self, argv, **kwargs):
            command = argv[-1]
            if command.startswith("ls -l"):
                return result("-rwxr-xr-x  1 root root 2000 2026-12-04 10:00 /tmp/prog" + NL)
            if "@@qda-run" in command:
                return replace(result(session_text(output="stuck", log=log), 137), duration_s=5.2)
            return result()

    out = asyncio.run(run.make(ToolContext(Target(), environ={}, workspace=tmp_path))(binary="bin/prog", timeout_s=5))
    assert out["timed_out"] is True and out["exit_code"] == 137 and "hints" not in out
    assert out["log"]["lines"][0]["msg"] == "waiting forever"
