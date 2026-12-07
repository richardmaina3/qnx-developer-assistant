"""Scrub captured output so fixtures can be committed to a public repository.

Key material and tokens are refused outright (never replaced), because a replaced secret
was still read. Personal paths, user and host names, addresses and emails become
placeholders. ``scan_text`` is the CI check that a committed fixture is clean.
"""

from __future__ import annotations

import getpass
import os
import re
import socket
from typing import Any, Iterable, Mapping

from ..qnx.ssh import DEFAULT_ALIAS

PLACEHOLDER = re.compile(r"<[A-Z]+>")
ALLOWED_META = ("captured", "sdp_version", "target_os", "tool", "note", "truncated")

_PRIVATE_KEY = re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")
_TOKEN = re.compile(
    r"(sk-ant-[A-Za-z0-9_\-]{10,}|sk-[A-Za-z0-9]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9\-]{10,}|eyJ[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,}\.[A-Za-z0-9_\-]{10,})"
)
_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}")
_IPV4 = re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?![\d.])")
_MAC = re.compile(r"(?<![0-9A-Fa-f:\-])(?:[0-9A-Fa-f]{2}[:\-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:\-])")
_FINGERPRINT = re.compile(r"SHA256:[A-Za-z0-9+/=]{20,}")
_WIN_PROFILE = re.compile(r"([A-Za-z]:[\\/]+Users[\\/]+)([^\\/\s\"'<>|:*?]+)", re.I)
_POSIX_HOME = re.compile(r"(/(?:home|Users)/)([^/\s\"'<>]+)")
_NEUTRAL_PROFILES = {"public", "default", "all users", "default user"}
_KEEP_IPS = ("127.", "0.0.0.0", "10.0.2.")


class ScrubError(ValueError):
    """The text holds something that must never be committed."""


def local_names() -> set[str]:
    """User and host names of this machine (3 or more characters), for replacement and scanning."""
    names = {getpass.getuser(), os.environ.get("USERNAME", ""), os.environ.get("USER", ""), socket.gethostname(),
             os.environ.get("COMPUTERNAME", ""), os.environ.get("USERDOMAIN", "")}
    return {n for n in names if len(n) >= 3}


def refuse_secrets(text: str) -> None:
    if _PRIVATE_KEY.search(text):
        raise ScrubError("output contains a private key block; refusing to keep it")
    if _TOKEN.search(text):
        raise ScrubError("output contains something that looks like an API token or credential; refusing to keep it")


def _profile(match: re.Match[str]) -> str:
    return match.group(0) if match.group(2).lower() in _NEUTRAL_PROFILES else match.group(1) + "<USER>"


def _ip(match: re.Match[str]) -> str:
    return match.group(0) if match.group(0).startswith(_KEEP_IPS) else "<IP>"


def scrub_text(text: str, names: Iterable[str] | None = None) -> str:
    refuse_secrets(text)
    out = _WIN_PROFILE.sub(_profile, text)
    out = _POSIX_HOME.sub(lambda m: m.group(1) + "<USER>", out)
    out = _EMAIL.sub("<EMAIL>", out)
    out = _FINGERPRINT.sub("<FINGERPRINT>", out)
    out = _MAC.sub("<MAC>", out)
    out = _IPV4.sub(_ip, out)
    for name in sorted(local_names() if names is None else set(names), key=len, reverse=True):
        out = re.sub(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", "<NAME>", out, flags=re.I)
    return out


def scan_text(text: str, names: Iterable[str] | None = None) -> list[str]:
    """Findings that make text unsafe to commit. Never echoes the offending value."""
    findings: list[str] = []
    if _PRIVATE_KEY.search(text):
        findings.append("private key block")
    if _TOKEN.search(text):
        findings.append("token or credential")
    if _EMAIL.search(text):
        findings.append("email address")
    if _FINGERPRINT.search(text):
        findings.append("ssh key fingerprint")
    if _MAC.search(text):
        findings.append("MAC address")
    if any(not m.group(0).startswith(_KEEP_IPS) for m in _IPV4.finditer(text)):
        findings.append("IP address")
    for m in _WIN_PROFILE.finditer(text):
        if m.group(2).lower() not in _NEUTRAL_PROFILES:
            findings.append("user profile path")
            break
    if _POSIX_HOME.search(text):
        findings.append("home directory path")
    for name in local_names() if names is None else set(names):
        if re.search(rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])", text, flags=re.I):
            findings.append("local user or host name")
            break
    return findings


def head_tail(text: str, max_lines: int) -> tuple[str, bool]:
    lines = text.splitlines()
    if len(lines) <= max_lines:
        return text, False
    half = max_lines // 2
    omitted = len(lines) - 2 * half
    return "\n".join([*lines[:half], f"[... {omitted} lines omitted ...]", *lines[-half:]]) + "\n", True


def scrub_fixture(fixture: Mapping[str, Any], alias: str = DEFAULT_ALIAS, max_lines: int = 200,
                  normalised: str = DEFAULT_ALIAS) -> dict[str, Any]:
    """Return a committable copy: truncated, scrubbed, alias normalised (to ``normalised``), then verified clean."""
    truncated = False
    calls = []
    for call in fixture["calls"]:
        argv = [normalised if a == alias else scrub_text(a) for a in call["argv"]]
        stdout, t1 = head_tail(call.get("stdout", ""), max_lines)
        stderr, t2 = head_tail(call.get("stderr", ""), max_lines)
        truncated = truncated or t1 or t2
        entry = {"argv": argv, "returncode": call.get("returncode"), "stdout": scrub_text(stdout),
                 "stderr": scrub_text(stderr), "timed_out": bool(call.get("timed_out", False))}
        for key in ("scenario", "how"):
            if key in call:
                entry[key] = scrub_text(str(call[key]))
        if isinstance(call.get("saved_bytes"), int) and call["saved_bytes"] > 0:   # a file that was streamed off the target: only its size is kept
            entry["saved_bytes"] = call["saved_bytes"]
        if isinstance(call.get("duration_s"), (int, float)):  # how long it took, so replay can tell a timeout kill
            entry["duration_s"] = round(float(call["duration_s"]), 1)
        calls.append(entry)
    meta = {k: v for k, v in dict(fixture.get("meta", {})).items() if k in ALLOWED_META}
    if truncated:
        meta["truncated"] = True
    result = {"meta": meta, "calls": calls}
    leftovers = scan_text(repr(result))
    if leftovers:
        raise ScrubError("scrubbed fixture still contains: " + ", ".join(sorted(set(leftovers))))
    return result
