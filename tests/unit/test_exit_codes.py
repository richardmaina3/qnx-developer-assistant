"""Exit statuses 129 to 159 explained as signals (explanations/exit_codes.json).

Every entry cites a scenario in tests/fixtures/signals.json: run_modes raising that signal in itself on the real
target, run through qnx_run. The tests replay each one, so no status is explained that was not seen for real.
"""

import asyncio
import json
from pathlib import Path

import pytest

from crashkit import fake_sdp_env, replayer
from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.explain import LAST_SIGNAL, SIGNAL_BASE, explain_exit, load_exit_codes
from qnx_dev_assistant.fixtures.capture import ENDING_SIGNALS, OTHER_SIGNALS, RUN_SCENARIOS, SIGNAL_SCENARIOS
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.tools.core import run

FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "signals.json").read_text(encoding="utf-8"))
RUN_FIXTURE = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "run-scenarios.json").read_text(encoding="utf-8"))
ENDING, OTHER = load_exit_codes()


def scenario_calls(name):
    return [c for c in FIXTURE["calls"] if c["scenario"] == name]


def program_run(name):
    """The call in which the target ran the program: its exit status is the one the shell reported."""
    return next(c for c in scenario_calls(name) if "@@qda-run" in c["argv"][-1])


def run_scenario(tmp_path, number):
    scenario = SIGNAL_SCENARIOS[f"signal_{number}"]
    size = int(next(c for c in scenario_calls(f"signal_{number}") if c["argv"][-1].startswith("ls -l "))["stdout"].split()[4])
    head = b"\x7fELF" + bytes([2, 1, 1, 0]) + bytes(8) + (3).to_bytes(2, "little") + (62).to_bytes(2, "little")
    path = tmp_path / scenario.binary
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(head + bytes(size - len(head)))
    ctx = ToolContext(replayer(scenario_calls(f"signal_{number}")), environ={}, workspace=tmp_path, sdp_env=fake_sdp_env(tmp_path))
    return asyncio.run(run.make(ctx)(binary=scenario.binary, args=list(scenario.args), timeout_s=scenario.timeout_s))


# ---- the data against what the target really did -----------------------------------------------------------
@pytest.mark.parametrize("entry", ENDING, ids=lambda e: e.id)
def test_each_signal_entry_matches_the_status_the_target_gave_when_that_signal_ended_the_program(entry):
    (number,) = entry.signals
    call = program_run(entry.evidence["scenario"])
    assert call["returncode"] == SIGNAL_BASE + number and entry.evidence["fixture"] == "signals.json"
    assert "raising signal" in call["stdout"] and "still running" not in call["stdout"]  # it did not get past the signal


@pytest.mark.parametrize("entry", ENDING, ids=lambda e: e.id)
def test_each_signal_entry_states_the_status_the_number_and_the_name_and_is_short(entry):
    (number,) = entry.signals
    assert entry.cause.startswith(f"Exit {SIGNAL_BASE + number} = {SIGNAL_BASE} + {number}: ended by signal {number} (SIG")
    assert entry.id.startswith(f"exit-{SIGNAL_BASE + number}-") and len(entry.cause) <= 140 and 0 < len(entry.next_step) <= 200


SIGNAL_NAMES = {1: "SIGHUP", 2: "SIGINT", 3: "SIGQUIT", 4: "SIGILL", 5: "SIGTRAP", 6: "SIGABRT", 7: "SIGEMT", 8: "SIGFPE", 9: "SIGKILL",
                10: "SIGBUS", 11: "SIGSEGV", 12: "SIGSYS", 13: "SIGPIPE", 14: "SIGALRM", 15: "SIGTERM", 16: "SIGUSR1", 17: "SIGUSR2",
                22: "SIGPOLL", 28: "SIGVTALRM", 29: "SIGPROF", 30: "SIGXCPU", 31: "SIGXFSZ"}  # as named in the SDP's <sys/siginfo.h>


@pytest.mark.parametrize("entry", ENDING, ids=lambda e: e.id)
def test_each_signal_entry_names_the_signal_the_sdp_header_gives_that_number(entry):
    (number,) = entry.signals
    assert f"({SIGNAL_NAMES[number]})" in entry.cause and entry.id == f"exit-{SIGNAL_BASE + number}-{SIGNAL_NAMES[number].lower()}"


def test_the_signals_that_do_not_end_a_program_never_produced_their_status_on_the_target():
    for number in OTHER.signals:
        call = program_run(f"signal_{number}")
        assert call["returncode"] != SIGNAL_BASE + number, number   # 0 (ignored), or 137 (stopped, then killed at the limit)
    assert set(OTHER.evidence["scenarios"]) == {f"signal_{n}" for n in OTHER.signals}


def test_every_signal_from_1_to_31_is_covered_exactly_once_and_matches_what_was_captured():
    listed = [signal for entry in ENDING for signal in entry.signals] + list(OTHER.signals)
    assert sorted(listed) == list(range(1, LAST_SIGNAL + 1))
    assert sorted(ENDING_SIGNALS + OTHER_SIGNALS) == list(range(1, LAST_SIGNAL + 1))
    assert {s for e in ENDING for s in e.signals} == set(ENDING_SIGNALS) and set(OTHER.signals) == set(OTHER_SIGNALS)


# ---- the lookup ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("code", [139, 134, 136, 132, 138, 143, 130])
def test_the_usual_crash_statuses_are_explained(code):
    hint = explain_exit(code)
    assert hint is not None and f"signal {code - 128}" in hint["cause"] and hint["next"]


def test_a_segmentation_fault_says_where_to_look_and_that_stdout_is_lost():
    assert "SIGSEGV" in explain_exit(139)["cause"] and "stderr" in explain_exit(139)["next"]


def test_a_status_above_128_that_no_signal_produces_says_the_program_returned_it_itself():
    hint = explain_exit(151)   # signal 23 stops a program; it does not end it
    assert hint == {"cause": "Exit 151 = 128 + 23, but signal 23 does not end a program on QNX, so no signal produced this status.",
                    "next": "The program most likely returned 151 itself. Look for exit(151) or a return value computed from an error count."}


@pytest.mark.parametrize("code", [-1, 0, 1, 2, 3, 127, 128, 160, 169, 255, 256])
def test_other_statuses_are_not_explained_as_signals(code):
    assert explain_exit(code) is None


def test_the_range_is_129_to_159():
    assert [c for c in range(0, 300) if explain_exit(c)] == list(range(129, 160))


# ---- through qnx_run, replaying the captured scenarios -----------------------------------------------------
@pytest.mark.parametrize("number", ENDING_SIGNALS)
def test_qnx_run_gives_a_failed_run_ended_by_a_signal_its_explanation_first(tmp_path, number):
    out = run_scenario(tmp_path, number)
    assert out["status"] == "failed" and out["exit_code"] == SIGNAL_BASE + number and "timed_out" not in out
    assert out["hints"] == [explain_exit(SIGNAL_BASE + number)]
    assert out["stdout"] == f"run_modes: raising signal {number}"


@pytest.mark.parametrize("number", [18, 19, 20, 21, 24, 25, 26, 27])
def test_a_program_that_survived_the_signal_ran_normally_and_gets_no_hint(tmp_path, number):
    out = run_scenario(tmp_path, number)
    assert out["status"] == "ok" and out["exit_code"] == 0 and "hints" not in out


def test_a_stopped_program_killed_at_its_limit_is_reported_as_timed_out_and_not_as_a_signal_exit(tmp_path):
    out = run_scenario(tmp_path, 23)   # signal 23 stops the program; the target's time limit then kills it (exit 137)
    assert out["exit_code"] == 137 and out["timed_out"] is True and "hints" not in out


def test_the_signal_explanation_comes_before_the_explanation_of_a_message_in_the_output():
    entry = {}
    run._hints(entry, "sh: ./x: Exec format error", 139)
    assert [h["cause"].split(":")[0] for h in entry["hints"]][0] == "Exit 139 = 128 + 11" and len(entry["hints"]) == 2


def test_a_status_that_is_not_a_signal_adds_nothing():
    entry = {}
    run._hints(entry, "plain output", 3)
    assert entry == {}


def test_a_background_program_that_ends_by_a_signal_gets_the_explanation_too(tmp_path):
    # the one captured background run that ended by a signal: the time limit's SIGKILL, seen in the 2 s wait
    scenario = RUN_SCENARIOS["background_hang"]
    calls = [c for c in RUN_FIXTURE["calls"] if c["scenario"] == "background_hang"]
    size = int(next(c for c in calls if c["argv"][-1].startswith("ls -l "))["stdout"].split()[4])
    head = b"ELF" + bytes([2, 1, 1, 0]) + bytes(8) + (3).to_bytes(2, "little") + (62).to_bytes(2, "little")
    path = tmp_path / scenario.binary
    path.parent.mkdir(parents=True)
    path.write_bytes(head + bytes(size - len(head)))
    ctx = ToolContext(ReplayRunner({"calls": calls}), environ={}, workspace=tmp_path)
    out = asyncio.run(run.make(ctx)(binary=scenario.binary, args=list(scenario.args), timeout_s=scenario.timeout_s, background=True))
    assert out["status"] == "failed" and out["exit_code"] == 137
    assert out["hints"] == [explain_exit(137)] and "SIGKILL" in out["hints"][0]["cause"]
