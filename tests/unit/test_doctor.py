"""qnx_doctor against real captured output.

Healthy runs replay tests/fixtures/target-basic.json. Each ssh failure replays the real
message recorded in tests/fixtures/target-failures.json. Cases that cannot be induced
safely on the host (a corrupted /data, a target of another release, a timeout) are built
from the healthy capture plus one added line, and are marked "built" below.
"""

import asyncio
import json
from pathlib import Path

import pytest

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.fixtures.capture import FAILURE_SCENARIOS, capture_failures
from qnx_dev_assistant.qnx.replay import ReplayRunner, load_fixture
from qnx_dev_assistant.qnx.runner import RunResult
from qnx_dev_assistant.qnx.sdp_env import sdp_version
from qnx_dev_assistant.qnx.ssh import ssh_argv, target_os_version
from qnx_dev_assistant.tools.core import doctor

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
BASIC = load_fixture(FIXTURES / "target-basic.json")
FAILURES = load_fixture(FIXTURES / "target-failures.json")
ECHO = ssh_argv("qnx-qemu", "echo ok", "INFO")
UNAME = ssh_argv("qnx-qemu", "uname -a")
SLOG = ssh_argv("qnx-qemu", "slog2info")
SDP_ENV = {"PATH": "x", "QNX_TARGET": "t"}


def basic_call(command):
    return next(c for c in BASIC["calls"] if c["argv"][-1] == command)


def healthy_calls():
    return [
        {"argv": ECHO, "returncode": 0, "stdout": "ok\n"},
        {**basic_call("uname -a"), "argv": UNAME},
        {**basic_call("slog2info"), "argv": SLOG},
    ]


def failure_call(scenario):
    call = next(c for c in FAILURES["calls"] if c["scenario"] == scenario)
    assert call["argv"] == ECHO  # the fixture holds the call the doctor itself makes
    return call


def run_doctor(calls, sdp_env=SDP_ENV, **ctx_kwargs):
    runner = ReplayRunner({"calls": calls})
    ctx = ToolContext(runner, environ={}, sdp_env=sdp_env, **ctx_kwargs)
    return asyncio.run(doctor.make(ctx)()), runner


@pytest.fixture(autouse=True)
def fake_tools_on_path(monkeypatch):
    monkeypatch.setattr(doctor, "find_tool", lambda env, name: f"/sdp/{name}")


# ---- healthy ----------------------------------------------------------------
def test_healthy_target_passes_every_check_with_the_versions():
    out, _ = run_doctor(healthy_calls())
    assert out["status"] == "ok" and out["problems"] == []
    assert out["passed"] == ["config", "sdp", "target", "version", "data"]
    assert out["info"]["target"] == "QNX 8.0.0"


def test_the_real_boot_log_has_no_corruption_line():
    assert "orrupted" not in basic_call("slog2info")["stdout"]


# ---- ssh failures, replayed from real captured messages ----------------------
CASES = {
    "mac_mismatch": ("mac", "Corrupted MAC", "MACs hmac-sha2-256"),
    "no_usable_key": ("key", "Permission denied", "authorized_keys"),
    "target_unreachable": ("down", "Connection refused", "--run"),
    "unknown_alias": ("alias", "Could not resolve hostname", "HostName 127.0.0.1"),
}


def test_every_induced_scenario_has_a_case():
    assert set(CASES) == set(FAILURE_SCENARIOS) == {c["scenario"] for c in FAILURES["calls"]}


@pytest.mark.parametrize("scenario", sorted(CASES))
def test_each_ssh_failure_names_its_cause_and_a_fix_for_the_user(scenario):
    cause, said, fix = CASES[scenario]
    out, runner = run_doctor([failure_call(scenario)])
    problem = next(p for p in out["problems"] if p["check"] == "target")
    assert problem["cause"] == cause
    assert said in problem["ssh_said"] and "Warning: Permanently added" not in problem["ssh_said"]
    assert all(step["who"] == "you" for step in problem["steps"])
    assert any(fix in step["command"] for step in problem["steps"])
    assert out["passed"] == ["config", "sdp"], "later checks need a reachable target"
    assert runner.seen == [tuple(ECHO)], "nothing else is run against an unreachable target"


def test_the_mac_fix_names_the_alias_in_use():
    out, _ = run_doctor([failure_call("mac_mismatch")])
    step = out["problems"][0]["steps"][0]
    assert "Host qnx-qemu" in step["command"] and "Corrupted MAC on input" in step["note"]


def test_a_timeout_is_reported_without_claiming_a_cause():  # built: no real timeout was captured
    out, _ = run_doctor([{"argv": ECHO, "returncode": None, "stderr": "", "timed_out": True}])
    problem = out["problems"][0]
    assert problem["cause"] == "timeout" and "may still be booting" in problem["problem"]
    assert problem["steps"][0]["command"] == 'ssh qnx-qemu "echo ok"'


def test_an_unrecognised_ssh_error_is_shown_and_left_to_the_user():  # built
    out, _ = run_doctor([{"argv": ECHO, "returncode": 255, "stderr": "something new went wrong\n"}])
    problem = out["problems"][0]
    assert problem["cause"] == "unknown" and "something new went wrong" in problem["problem"]
    assert problem["steps"][0]["command"] == 'ssh qnx-qemu "echo ok"'


def test_target_text_is_cleaned_before_it_is_returned():  # built
    out, _ = run_doctor([{"argv": ECHO, "returncode": 255, "stderr": "\x1b[31mbad\x1b[0m\x07 news\n"}])
    assert out["problems"][0]["ssh_said"] == "bad news"


# ---- the target's boot log and versions ---------------------------------------
def corrupted_log():  # built: the real boot log plus the line seen on a corrupted target
    line = "Nov 27 11:44:21.000 random.12345 slog 0 /var/db/duid: Corrupted file system detected\n"
    call = {**basic_call("slog2info"), "argv": SLOG}
    return {**call, "stdout": call["stdout"] + line}


def test_a_corruption_line_in_the_boot_log_gives_the_safe_repair_steps():  # built
    calls = healthy_calls()[:2] + [corrupted_log()]
    out, _ = run_doctor(calls)
    problem = next(p for p in out["problems"] if p["check"] == "data")
    assert problem["cause"] == "data_corrupt" and "Corrupted file system" in problem["evidence"]
    commands = [s["command"] for s in problem["steps"]]
    assert commands[0] == 'ssh root@qnx-qemu "shutdown -b"'
    assert "output.old" in commands[1] and "--build" in commands[1]
    assert "Do not use --wipe" in problem["steps"][1]["note"]
    assert out["passed"] == ["config", "sdp", "target", "version"]


def test_a_target_of_another_release_than_the_sdp_is_flagged(tmp_path):  # built: target release edited
    header = tmp_path / "usr" / "include" / "sys"
    header.mkdir(parents=True)
    (header / "nto_version.h").write_text("#define _NTO_VERSION\t800\t/* version number * 100 */\n")
    old = {**basic_call("uname -a"), "argv": UNAME}
    old["stdout"] = old["stdout"].replace("8.0.0", "7.1.0")
    out, _ = run_doctor([healthy_calls()[0], old, healthy_calls()[2]], sdp_env={**SDP_ENV, "QNX_TARGET": str(tmp_path)})
    problem = next(p for p in out["problems"] if p["check"] == "version")
    assert "SDP is 8.0" in problem["problem"] and "QNX 7.1.0" in problem["problem"]
    assert out["info"] == {"sdp": "8.0", "target": "QNX 7.1.0"}


def test_sdp_version_is_read_from_the_header_and_absent_without_it(tmp_path):
    assert sdp_version({}) is None and sdp_version({"QNX_TARGET": str(tmp_path)}) is None
    header = tmp_path / "usr" / "include" / "sys"
    header.mkdir(parents=True)
    (header / "nto_version.h").write_text("#define _NTO_VERSION\t800\n")
    assert sdp_version({"QNX_TARGET": str(tmp_path)}) == "8.0"


def test_target_os_version_comes_from_uname():
    assert target_os_version(basic_call("uname -a")["stdout"]) == "8.0.0"
    assert target_os_version("Linux host 6.1") is None


# ---- configuration errors ---------------------------------------------------
@pytest.mark.parametrize("error, example", [
    ("unknown toolset 'bogus' in QNX_TOOLSETS. Valid: core, all, default", '"QNX_TOOLSETS": "core"'),
    ("unknown safety class 'x' in QNX_MAX_SAFETY. Valid: observe, build, deploy, destructive", '"QNX_MAX_SAFETY": "deploy"'),
    ("unknown tool 'x' in QNX_EXCLUDE_TOOLS. Valid: qnx_doctor", "remove QNX_EXCLUDE_TOOLS"),
    ("QNX_MAX_RUN_SECONDS must be a whole number of seconds from 1 to 120, not '500'", '"QNX_MAX_RUN_SECONDS": "60"'),
])
def test_config_errors_say_where_the_setting_lives_and_give_a_valid_example(error, example):
    valid = {"toolsets": ("core", "all", "default"), "tools": ("qnx_doctor",), "safety": ("observe", "deploy"),
             "run_seconds": ("1 to 120",)}
    out, _ = run_doctor(healthy_calls(), config_error=error, valid=valid)
    problem = next(p for p in out["problems"] if p["check"] == "config")
    first = problem["steps"][0]
    assert ".mcp.json" in first["command"] and example in first["command"]
    assert "do not reach the server" in first["note"]
    assert "/mcp" in problem["steps"][1]["command"]


def test_an_unnamed_config_error_still_gets_a_step():
    out, _ = run_doctor(healthy_calls(), config_error="the selection leaves no tools; relax the settings")
    steps = next(p for p in out["problems"] if p["check"] == "config")["steps"]
    assert len(steps) == 1 and "QNX_TOOLSETS" in steps[0]["command"]


# ---- size ------------------------------------------------------------------
def test_the_largest_result_stays_within_the_response_budget():
    out, _ = run_doctor([failure_call("no_usable_key")])
    assert len(json.dumps(out)) / 4 < 1500  # rough tokens: characters / 4


# ---- failure capture ----------------------------------------------------------
class FakeSsh:
    def __init__(self):
        self.argvs = []

    async def run(self, argv, **kwargs):
        self.argvs.append(list(argv))
        if argv[-1] == "uname -a":
            return RunResult(tuple(argv), 0, "QNX host 8.0.0 2024/01/01 x86pc x86_64\n", "", 0.0)
        return RunResult(tuple(argv), 255, "", "ssh: failed for /home/alice/x\n", 0.0)


def test_failure_capture_records_the_doctors_argv_and_how_each_failure_was_induced():
    runner = FakeSsh()
    fixture = asyncio.run(capture_failures(runner, alias="qnx-qemu"))
    assert fixture["meta"]["sdp_version"] == "8.0.0"
    assert [c["scenario"] for c in fixture["calls"]] == list(FAILURE_SCENARIOS)
    assert all(c["argv"] == ECHO and c["how"] for c in fixture["calls"])
    assert "/home/<USER>/x" in fixture["calls"][0]["stderr"]
    induced = [a for a in runner.argvs if a[-1] == "echo ok"]
    assert any("MACs=umac-128-etm@openssh.com" in a for a in induced) and any("Port=2299" in a for a in induced)
    assert induced[-1][-2] == "qnx-no-such-alias"
