import asyncio
import json
import sys
from pathlib import Path

import pytest

from qnx_dev_assistant.fixtures import scrub
from qnx_dev_assistant.fixtures.capture import capture_target
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv

NAMES = {"alice", "alicepc"}
FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"


@pytest.mark.parametrize("secret", [
    "-----BEGIN OPENSSH PRIVATE KEY-----\nabc", "key sk-ant-api03-abcdefghijklmnop", "ghp_" + "a" * 30,
    "AKIA" + "A" * 16, "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk",
])
def test_secrets_are_refused_not_replaced(secret):
    with pytest.raises(scrub.ScrubError):
        scrub.scrub_text(secret, NAMES)


def test_personal_details_become_placeholders():
    text = ("C:\\Users\\alice\\proj\\a.c: error\n/home/alice/x\nmail alice@example.com\nMAC 52:54:00:29:5c:8f\n"
            "ip 192.168.1.20 and 127.0.0.1 and 10.0.2.15\nSHA256:" + "A" * 43 + "\nhost AlicePC\n")
    out = scrub.scrub_text(text, NAMES)
    assert "C:\\Users\\<USER>\\proj\\a.c" in out and "/home/<USER>/x" in out
    assert "<EMAIL>" in out and "<MAC>" in out and "<IP>" in out and "<FINGERPRINT>" in out and "<NAME>" in out
    assert "127.0.0.1" in out and "10.0.2.15" in out
    assert scrub.scan_text(out, NAMES) == []


def test_neutral_profiles_are_kept_and_scrubbing_is_idempotent():
    out = scrub.scrub_text("C:\\Users\\Public\\x C:\\Users\\alice\\y", NAMES)
    assert "Users\\Public" in out
    assert scrub.scrub_text(out, NAMES) == out


def test_scan_reports_findings_without_echoing_them():
    findings = scrub.scan_text("mail bob@example.com at C:\\Users\\bob\\x ip 8.8.8.8", NAMES)
    assert set(findings) >= {"email address", "user profile path", "IP address"}
    assert not any("bob" in f or "8.8.8.8" in f for f in findings)


def test_head_tail_keeps_both_ends():
    text, truncated = scrub.head_tail("\n".join(str(i) for i in range(100)), 10)
    assert truncated and text.startswith("0\n") and "90 lines omitted" in text and text.strip().endswith("99")


def test_scrub_fixture_normalises_the_alias_truncates_and_whitelists_meta():
    raw = {"meta": {"captured": "2026-11-30", "secret_note": "C:\\Users\\alice", "sdp_version": "8.0.0"},
           "calls": [{"argv": ["ssh", "-o", "X=1", "my-board", "pidin"], "returncode": 0,
                      "stdout": "\n".join(f"line {i} C:\\Users\\alice\\x" for i in range(500)), "stderr": ""}]}
    out = scrub.scrub_fixture(raw, alias="my-board", max_lines=20)
    assert out["calls"][0]["argv"][-2] == "qnx-qemu" and out["meta"]["truncated"] is True
    assert "secret_note" not in out["meta"] and "alice" not in json.dumps(out).lower()


def test_scrub_fixture_refuses_when_something_slips_through():
    raw = {"calls": [{"argv": ["ssh", "h", "x"], "returncode": 0, "stdout": "token ghp_" + "b" * 30, "stderr": ""}]}
    with pytest.raises(scrub.ScrubError):
        scrub.scrub_fixture(raw, alias="h")


def test_capture_target_records_scrubs_and_finds_the_sdp_version():
    outputs = {"echo ok": "ok\n", "uname -a": "QNX box 8.0.0 2026/06/05-16:26:03EDT x86pc x86_64\n",
               "pidin": "pid name\n 1 /home/alice/app\n"}
    runner = ReplayRunner({"calls": [{"argv": ssh_argv("qnx-qemu", cmd), "returncode": 0, "stdout": out}
                                     for cmd, out in outputs.items()]})
    fixture = asyncio.run(capture_target(runner, ["echo_ok", "uname", "pidin"], alias="qnx-qemu"))
    assert fixture["meta"]["sdp_version"] == "8.0.0" and fixture["meta"]["target_os"] == "QNX"
    assert "/home/<USER>/app" in fixture["calls"][2]["stdout"]


def test_capture_rejects_unknown_or_parameterised_templates():
    for bad in ("deploy", "rm_everything"):
        with pytest.raises(ValueError):
            asyncio.run(capture_target(ReplayRunner({"calls": []}), [bad]))


def test_every_committed_fixture_is_clean_and_replayable():
    files = sorted(FIXTURES.glob("*.json"))
    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        assert data["calls"] and data["meta"].get("sdp_version"), f"{path.name} must record the SDP version"
        findings = scrub.scan_text(path.read_text(encoding="utf-8"))
        assert not findings, f"{path.name} contains: {findings}"
        ReplayRunner(data)
