"""The real-time template: what its source must contain, and the experiment captured on both real targets.

The program is built and run for real in test_new_project_live.py. Here the source is checked for the QNX calls and the
priority handling that make the measurement valid, and the two captured experiments (tests/fixtures/realtime-experiment*.json,
recorded with scripts/capture_fixture.py --realtime) are checked for the claim the documentation makes: under load, a
periodic thread at a higher priority wakes closer to its due time. Only the ordering is claimed, never the microseconds:
the targets are emulated.
"""

import json
import re
from pathlib import Path

import pytest

from qnx_dev_assistant.tools.core import new_project

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures"
RESULT = re.compile(r"(\d+) wake-ups, lateness in microseconds: median (\d+), p99 (\d+), max (\d+), missed (\d+)")
HEADER = re.compile(r"periodic thread at priority (\d+), every 10 ms for 5 s, against (\d+) busy threads at priority 5")


def source():
    return new_project.render("realtime", "ticker")["ticker"]["ticker.cpp"]


def code():
    return re.sub(r"//.*", "", source())


# ---- the source ----------------------------------------------------------------------------------------------
def test_the_wake_up_is_a_native_timer_pulse_received_with_msgreceivepulse():
    text = code()
    for needed in ("timer_create", "SIGEV_PULSE_INIT", "MsgReceivePulse", "ChannelCreate", "ConnectAttach", "timer_settime", "SCHED_RR"):
        assert needed in text, needed


def test_the_pulse_carries_the_threads_own_priority_not_the_inherit_setting_that_hid_the_effect():
    # With SIGEV_PULSE_PRIO_INHERIT the measured p99 was the same at priority 10 and 60 on both targets; an explicit priority restores it.
    text = code()
    assert "PRIO_INHERIT" not in text
    assert re.search(r"SIGEV_PULSE_INIT\(&event, connection_, priority, ", text)


def test_the_timer_is_armed_for_an_absolute_time_each_period_because_a_repeating_interval_drifts():
    text = code()
    assert "TIMER_ABSTIME" in text and "it_interval" not in text
    assert "timer.arm(due + period_ns)" in text and "now_ns() - due" in text


def test_the_load_is_one_busy_thread_per_cpu_below_the_shell_so_the_target_stays_usable_while_it_runs():
    text = code()
    assert "_SC_NPROCESSORS_ONLN" in text and "kLoadPriority = 5;" in text and "std::make_unique<Load>(cpus)" in text
    assert "stop_ = true;" in text and "worker.join();" in text   # the busy threads always stop and are joined


def test_the_limits_in_the_code_are_the_ones_the_usage_text_and_the_header_state():
    text, use = code(), new_project.render("realtime", "ticker")["ticker"]["ticker.use"]
    assert "kMinPriority = 1;" in text and "kMaxPriority = 63;" in text and "kMaxPeriodMs = 1000;" in text and "kMaxSeconds = 60;" in text
    for limit in ("priority is 1 to 63", "(default 5, the priority of the load)", "period_ms (default 10)", "seconds (default 5)", "noload"):
        assert limit in use, limit
    assert "usage: @NAME@ [priority 1-63] [period_ms 1-1000] [seconds 1-60] [load|noload]".replace("@NAME@", "ticker") in source()


def test_the_numbers_are_parsed_strictly_so_trailing_text_and_overflow_are_refused():
    text = code()
    assert "*end != '\\0'" in text and "errno != 0" in text and "parsed < low || parsed > high" in text
    assert "atoi" not in text and "atol" not in text


def test_the_figures_are_the_median_the_99th_percentile_the_maximum_and_the_wakeups_a_whole_period_late():
    text = code()
    assert "at(0.5), at(0.99), at(1.0)" in text and "late >= period_ns" in text
    assert "static_cast<std::size_t>(quantile * static_cast<double>(late_ns.size() - 1))" in text


def test_a_failed_priority_change_is_reported_with_its_reason_instead_of_measuring_the_wrong_thing():
    text = source()
    assert "pthread_setschedparam(pthread_self(), SCHED_RR, &param) == EOK" in text
    assert "setting a real-time priority needs root" in text


# ---- the captured experiment -------------------------------------------------------------------------------------
def experiment(name):
    """{run number: {priority: (p99, missed, median)}} from a captured fixture, requiring every call to be a clean run."""
    calls = json.loads((FIXTURES / name).read_text(encoding="utf-8"))["calls"]
    found = {}
    runs = [c for c in calls if c.get("scenario", "").startswith("rt_") and "wake-ups" in c.get("stdout", "")]
    for call in runs:
        _, priority, number = call["scenario"].split("_")
        assert call["returncode"] == 0 and not call["timed_out"], call["scenario"]
        # the call is the whole single-login capture (pids, program output, log): the program's two lines are in it
        assert HEADER.search(call["stdout"]).group(1) == priority, call["scenario"]
        wakeups, median, p99, _maximum, missed = map(int, RESULT.search(call["stdout"]).groups())
        assert wakeups == 500
        found.setdefault(int(number), {})[int(priority)] = (p99, missed, median)
    return found


@pytest.mark.parametrize("name", ["realtime-experiment.json", "realtime-experiment-aarch64.json"])
def test_the_experiment_has_five_runs_at_each_of_the_two_priorities(name):
    found = experiment(name)
    assert sorted(found) == [1, 2, 3, 4, 5] and all(sorted(pair) == [5, 60] for pair in found.values())


@pytest.mark.parametrize("name", ["realtime-experiment.json", "realtime-experiment-aarch64.json"])
def test_under_load_the_higher_priority_has_the_shorter_tail_in_every_pair_of_runs(name):
    for number, pair in experiment(name).items():
        assert pair[60][0] * 2 < pair[5][0], (name, number, pair)   # p99 at least halves
        assert pair[60][1] <= pair[5][1], (name, number, pair)      # and it misses no more wake-ups


def test_the_fixtures_name_the_target_release_and_were_run_under_the_load_the_text_describes():
    for name in ("realtime-experiment.json", "realtime-experiment-aarch64.json"):
        fixture = json.loads((FIXTURES / name).read_text(encoding="utf-8"))
        assert fixture["meta"]["sdp_version"].startswith("8.") and fixture["meta"]["target_os"] == "QNX"
        headers = [HEADER.search(c["stdout"]) for c in fixture["calls"] if "wake-ups" in c.get("stdout", "")]
        assert len(headers) == 10 and all(h and int(h.group(2)) == 2 for h in headers)   # two CPUs, so two busy threads
