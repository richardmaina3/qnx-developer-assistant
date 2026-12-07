"""qnx_doctor: diagnose the host, the SDP and the target, and say what to do next.

It checks the configuration, the SDP environment, ssh reachability, the versions and the
target's boot log. It only reads and prints; it never edits the user's SSH config or the
target. Steps are labelled "agent" (the agent may run it, the client asks for approval) or
"you" (needs a password or your own terminal). Every cause it names was seen in real
output: ssh failures are classified from captured ssh messages (tests/fixtures/target-failures.json).
"""

from __future__ import annotations

import os
import re
from typing import Any, Awaitable, Callable

from ...context import ToolContext
from ...qnx.output import sanitize
from ...qnx.runner import RunnerError
from ...qnx.sdp_env import SdpNotFound, find_tool, sdp_version
from ...qnx.ssh import TemplateError, ssh_run, target_os_version
from ...spec import SafetyClass, ToolSpec

NOTE = "Commands are proposed, not run; each needs the user's approval. 'you' steps must be run in the user's own terminal."
ALIAS_BLOCK = "Host {alias}\n    HostName 127.0.0.1\n    Port {port}\n    User root\n    MACs hmac-sha2-256\n    IdentityFile <path to your private key>\n    IdentitiesOnly yes"
_WINDOWS = os.name == "nt"

# ssh messages seen in captured real output, in the order they are tried.
_SSH_CAUSES: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("mac", re.compile(r"Corrupted MAC|message authentication code|no matching MAC", re.I)),
    ("key", re.compile(r"Permission denied", re.I)),
    ("alias", re.compile(r"Could not resolve hostname", re.I)),
    ("down", re.compile(r"Connection refused|actively refused|timed out|No route to host|Network is unreachable", re.I)),
)
_CORRUPTION = re.compile(r"Corrupted file system", re.I)
_SETTING_NAME = re.compile(r"\bQNX_[A-Z_]+\b")
_SETTING_EXAMPLE = {
    "QNX_TOOLSETS": ("toolsets", "core"),
    "QNX_EXCLUDE_TOOLS": ("tools", ""),
    "QNX_MAX_SAFETY": ("safety", "deploy"),
    "QNX_MAX_RUN_SECONDS": ("run_seconds", "60"),
}


def _problem(check: str, problem: str, steps: list[dict[str, str]], cause: str | None = None, **extra: Any) -> dict[str, Any]:
    found: dict[str, Any] = {"check": check, "problem": problem, "steps": steps}
    if cause:
        found["cause"] = cause
    return {**found, **extra}


def _you(command: str, note: str | None = None) -> dict[str, str]:
    step = {"who": "you", "command": command}
    if note:
        step["note"] = note
    return step


def _config_steps(ctx: ToolContext) -> list[dict[str, str]]:
    name = next(iter(_SETTING_NAME.findall(ctx.config_error or "")), None)
    if name in _SETTING_EXAMPLE:
        key, default = _SETTING_EXAMPLE[name]
        choices = ", ".join(ctx.valid.get(key, ()))
        action = f'set it to a valid value, for example "{name}": "{default}"' if default else f"remove {name}"
        return [
            _you(f'In your MCP client\'s entry for this server (Claude Code and Copilot Chat in VS Code: the workspace .mcp.json), under "env", {action}.',
                 f"Valid: {choices}. Variables exported in a terminal do not reach the server."),
            _you("Restart or reconnect the server (in Claude Code: /mcp)", "Only the doctor is available until then."),
        ]
    return [
        _you("Check QNX_TOOLSETS, QNX_EXCLUDE_TOOLS, QNX_MAX_SAFETY and QNX_MAX_RUN_SECONDS in your MCP client's server entry (under \"env\"), then restart the server",
             "Only the doctor is available until then."),
    ]


async def _check_config(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    if not ctx.config_error:
        return None
    valid = {k: list(v) for k, v in ctx.valid.items()}
    return _problem("config", ctx.config_error, _config_steps(ctx), "config", valid=valid)


async def _check_sdp(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    try:
        env = await ctx.sdp_env()
    except SdpNotFound as exc:
        return _problem("sdp", str(exc), [
            _you("Install QNX SDP 8.0 with the free QNX Everywhere license, or set QNX_SDP_ROOT (in your MCP client's server entry) to its folder"),
        ], "sdp_missing")
    except RunnerError as exc:
        return _problem("sdp", f"could not run the SDP environment script: {exc}", [], "sdp_env")
    version = sdp_version(env)
    if version:
        info["sdp"] = version
    missing = [t for t in ("qcc", "make") if not find_tool(env, t)]
    if missing:
        return _problem("sdp", f"{', '.join(missing)} not found on the SDP path; the install may be incomplete", [
            _you("Re-run the QNX Software Center install for SDP 8.0"),
        ], "sdp_incomplete")
    return None


AARCH64_GUIDE = "docs/guides/aarch64-target.md"
AARCH64_PORT = 2223


def _ssh_steps(cause: str, alias: str, arch: str = "x86_64") -> list[dict[str, str]]:
    """What to do about an ssh failure, for the x86_64 target or (arch aarch64le) the optional second one."""
    port = AARCH64_PORT if arch == "aarch64le" else 2222
    if cause == "mac":
        return [_you(f"Add the line `MACs hmac-sha2-256` to the `Host {alias}` block in your SSH config (~/.ssh/config), then run the doctor again",
                     "Without it Windows OpenSSH and the QNX 8.0 sshd fail with \"Corrupted MAC on input\".")]
    if cause == "key":
        install = (
            f'type %USERPROFILE%\\.ssh\\qnx_qemu.pub | ssh root@{alias} "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys"'
            if _WINDOWS else
            f'cat ~/.ssh/qnx_qemu.pub | ssh root@{alias} "mkdir -p ~/.ssh && cat >> ~/.ssh/authorized_keys && chmod 700 ~/.ssh && chmod 600 ~/.ssh/authorized_keys"'
        )
        return [
            _you("ssh-keygen -t ed25519 -f ~/.ssh/qnx_qemu", "Only if you have no key for the target yet; an empty passphrase is fine for a local VM."),
            _you(install, "Asks for the target's password once (Windows: run it in cmd, not PowerShell). A rebuilt target image erases the key, so install it again then."),
            _you(f"Make sure the `Host {alias}` block has `IdentityFile ~/.ssh/qnx_qemu` and `IdentitiesOnly yes`"),
        ]
    if cause == "alias":
        return [
            _you(f"Add this block to your SSH config (~/.ssh/config), or set {'QNX_TARGET_ALIAS_AARCH64' if arch == 'aarch64le' else 'QNX_TARGET_ALIAS'} (in your MCP client's server entry) to an alias that exists:\n{ALIAS_BLOCK.format(alias=alias, port=port)}"),
        ]
    if cause == "down":
        if arch == "aarch64le":
            return [
                _you(f"Start the aarch64 target as {AARCH64_GUIDE} describes; wait until it has booted (about a minute), then run the doctor again."),
                _you(f"If it is running, check HostName and Port in the `Host {alias}` block (the usual port is {AARCH64_PORT})"),
            ]
        start = "mkqnximage-wrapper.bat --run" if _WINDOWS else "mkqnximage --run"
        return [
            _you(start, "Run it in the target's folder; wait until the target has booted, then run the doctor again."),
            _you(f"If the target is running, check HostName and Port in the `Host {alias}` block (the usual port is 2222)"),
        ]
    return [_you(f'ssh {alias} "echo ok"', "Run it in your own terminal to see the full error.")]


_SSH_PROBLEM = {
    "mac": "ssh and the QNX sshd could not agree on a message-authentication code",
    "key": "the target rejected the login: no usable ssh key",
    "alias": "the ssh alias is not defined",
    "down": "nothing answered at the address the alias points to; the QEMU target is probably not running",
}


def _ssh_failure(ctx: ToolContext, result: Any, alias: str | None = None, arch: str = "x86_64") -> dict[str, Any]:
    lines = [ln for ln in (result.stderr + "\n" + result.stdout).splitlines() if ln.strip() and not ln.startswith("Warning: Permanently added")]
    said, _ = sanitize("\n".join(lines).strip(), 300)
    if result.timed_out:
        cause = "timeout"
        problem = "ssh to the target did not answer in time; it may still be booting or hung"
    else:
        cause = next((name for name, pattern in _SSH_CAUSES if pattern.search(said)), "unknown")
        problem = _SSH_PROBLEM.get(cause) or f"ssh to the target failed: {said or 'no output'}"
    check = "target" if arch == "x86_64" else "target_aarch64"
    return _problem(check, problem if arch == "x86_64" else f"aarch64 target: {problem}", _ssh_steps(cause, alias or ctx.alias, arch), cause, ssh_said=said or None)


async def _check_target(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    try:
        result = await ssh_run(ctx.runner, "echo_ok", alias=ctx.alias, timeout=20, log_level="INFO")
    except (TemplateError, RunnerError) as exc:
        return _problem("target", str(exc), [], "ssh_unavailable")
    if result.ok and result.stdout.strip() == "ok":
        return None
    return _ssh_failure(ctx, result)


async def _check_aarch64(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    """The optional second target: reachable, and really an aarch64le system (an alias that points at the x86_64 one is the likely mistake)."""
    alias = ctx.alias_for("aarch64le")
    assert alias is not None   # the check applies only when the second alias is set
    try:
        result = await ssh_run(ctx.runner, "echo_ok", alias=alias, timeout=20, log_level="INFO")
        if not (result.ok and result.stdout.strip() == "ok"):
            return _ssh_failure(ctx, result, alias, "aarch64le")
        said = await ssh_run(ctx.runner, "uname", alias=alias, timeout=20)
    except (TemplateError, RunnerError) as exc:
        return _problem("target_aarch64", f"aarch64 target: {exc}", [], "ssh_unavailable")
    words = said.stdout.split()
    if not said.ok or not words or words[-1] != "aarch64le":
        found = words[-1] if words else "nothing"
        return _problem("target_aarch64", f"the alias {alias} answers, but it is not an aarch64le target (uname ends with {found})", [
            _you(f"Point the `Host {alias}` block at the aarch64 target (HostName 127.0.0.1, Port {AARCH64_PORT}), or correct QNX_TARGET_ALIAS_AARCH64 in your MCP client's server entry"),
        ], "wrong_architecture")
    version = target_os_version(said.stdout)
    info["target_aarch64"] = f"QNX {version} aarch64le" if version else "aarch64le"
    return None


async def _check_versions(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    result = await ssh_run(ctx.runner, "uname", alias=ctx.alias, timeout=20)
    version = target_os_version(result.stdout) if result.ok else None
    if not version:
        return None
    info["target"] = f"QNX {version}"
    sdp = info.get("sdp")
    if sdp and version.split(".")[:2] != sdp.split(".")[:2]:
        return _problem("version", f"the SDP is {sdp} but the target runs QNX {version}", [
            _you("Use an SDP and a target image of the same release (this project is tested with 8.0 for both)"),
        ], "version_mismatch")
    return None


async def _check_data(ctx: ToolContext, info: dict[str, str]) -> dict[str, Any] | None:
    result = await ssh_run(ctx.runner, "slog2info", alias=ctx.alias, timeout=30)
    line = next((ln for ln in result.stdout.splitlines() if _CORRUPTION.search(ln)), None)
    if not line:
        return None
    evidence, _ = sanitize(line.strip(), 200)
    return _problem("data", "the boot log reports a corrupted file system; /tmp and root's home live on the /data partition, which may be read-only", [
        _you(f'ssh root@{ctx.alias} "shutdown -b"', "Stop the target cleanly first; wait until it stops answering, then end its QEMU process. Never end QEMU first."),
        _you("Back up the target folder's local/ directory, rename its output/ to output.old/, then run `mkqnximage-wrapper.bat --build` and `--run` there" if _WINDOWS
             else "Back up the target folder's local/ directory, rename its output/ to output.old/, then run `mkqnximage --build` and `--run` there",
             "Do not use --wipe: it deletes local/ and output/. Install your ssh key again afterwards."),
    ], "data_corrupt", evidence=evidence)


Check = Callable[[ToolContext, dict[str, str]], Awaitable[dict[str, Any] | None]]
_CHECKS: tuple[tuple[str, Check, bool], ...] = (
    ("config", _check_config, False),
    ("sdp", _check_sdp, False),
    ("target", _check_target, False),
    ("version", _check_versions, True),  # needs a reachable target
    ("data", _check_data, True),
    ("target_aarch64", _check_aarch64, False),  # only when the user has set up an aarch64 target
)


def make(ctx: ToolContext) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def qnx_doctor() -> dict[str, Any]:
        problems: list[dict[str, Any]] = []
        passed: list[str] = []
        info: dict[str, str] = {}
        for name, check, needs_target in _CHECKS:
            if needs_target and "target" not in passed:
                continue
            if name == "target_aarch64" and not ctx.has_aarch64:
                continue   # a user with one target never hears about the other
            found = await check(ctx, info)
            (problems.append(found) if found else passed.append(name))
        return {
            "status": "problems" if problems else "ok",
            "passed": passed,
            "problems": problems,
            "info": info,
            "note": NOTE,
        }

    return qnx_doctor


SPEC = ToolSpec(
    name="qnx_doctor",
    toolset="core",
    description=(
        "Check the QNX setup (SDP install and version, ssh key and alias, target reachable, target /data healthy) "
        "and say what to fix. Run it first, and whenever a QNX tool fails. Reads only; prints fix commands, never changes anything."
    ),
    safety=SafetyClass.OBSERVE,
    factory=make,
    qnx_tooling=("qnxsdp-env", "qcc", "make", "ssh", "uname", "slog2info"),
    success_metric="Names the right cause and a working fix command for at least 5 of 6 known failure states; healthy passes in under 10 s.",
    example_output='{"status": "ok", "passed": ["config", "sdp", "target", "version", "data"], "problems": [], "info": {"sdp": "8.0", "target": "QNX 8.0.0"}}',
)
