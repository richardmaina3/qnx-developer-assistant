"""qnx_doctor: diagnose the host, the SDP and the target, and say what to do next.

Skeleton for Step 4: it checks the configuration, the SDP environment and ssh reachability.
It only reads and prints; it never edits the user's SSH config or the target. Steps are
labelled "agent" (the agent may run it, the client asks for approval) or "you" (needs a
password or your own terminal). More checks and failure classification come in Step 5.
"""

from __future__ import annotations

from typing import Any, Awaitable, Callable

from ...context import ToolContext
from ...qnx.output import sanitize
from ...qnx.runner import RunnerError
from ...qnx.sdp_env import SdpNotFound, find_tool
from ...qnx.ssh import TemplateError, ssh_run
from ...spec import SafetyClass, ToolSpec

NOTE = "Commands are proposed, not run; each needs the user's approval. 'you' steps must be run in the user's own terminal."


def _problem(check: str, problem: str, steps: list[dict[str, str]]) -> dict[str, Any]:
    return {"check": check, "problem": problem, "steps": steps}


async def _check_config(ctx: ToolContext) -> dict[str, Any] | None:
    if not ctx.config_error:
        return None
    valid = {k: list(v) for k, v in ctx.valid.items()}
    return {
        **_problem("config", ctx.config_error, [
            {"who": "you", "command": "Fix the QNX_TOOLSETS, QNX_EXCLUDE_TOOLS or QNX_MAX_SAFETY setting, then restart the server",
             "note": "Only the doctor is available until then."},
        ]),
        "valid": valid,
    }


async def _check_sdp(ctx: ToolContext) -> dict[str, Any] | None:
    try:
        env = await ctx.sdp_env()
    except SdpNotFound as exc:
        return _problem("sdp", str(exc), [
            {"who": "you", "command": "Install QNX SDP 8.0 with the free QNX Everywhere license, or set QNX_SDP_ROOT to its folder"},
        ])
    except RunnerError as exc:
        return _problem("sdp", f"could not run the SDP environment script: {exc}", [])
    missing = [t for t in ("qcc", "make") if not find_tool(env, t)]
    if missing:
        return _problem("sdp", f"{', '.join(missing)} not found on the SDP path; the install may be incomplete", [
            {"who": "you", "command": "Re-run the QNX Software Center install for SDP 8.0"},
        ])
    return None


async def _check_target(ctx: ToolContext) -> dict[str, Any] | None:
    try:
        result = await ssh_run(ctx.runner, "echo_ok", alias=ctx.alias, timeout=20)
    except (TemplateError, RunnerError) as exc:
        return _problem("target", str(exc), [])
    if result.ok and result.stdout.strip() == "ok":
        return None
    detail, _ = sanitize((result.stderr or result.stdout).strip(), 300)
    problem = "ssh to the target timed out" if result.timed_out else f"ssh to the target failed: {detail or 'no output'}"
    return _problem("target", problem, [
        {"who": "you", "command": f"ssh {ctx.alias} \"echo ok\"", "note": "Run it in your own terminal to see the full error. Classification of common causes comes in Step 5."},
    ])


def make(ctx: ToolContext) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def qnx_doctor() -> dict[str, Any]:
        problems: list[dict[str, Any]] = []
        passed: list[str] = []
        for name, check in (("config", _check_config), ("sdp", _check_sdp), ("target", _check_target)):
            found = await check(ctx)
            (problems.append(found) if found else passed.append(name))
        return {
            "status": "problems" if problems else "ok",
            "passed": passed,
            "problems": problems,
            "note": NOTE,
        }

    return qnx_doctor


SPEC = ToolSpec(
    name="qnx_doctor",
    toolset="core",
    description=(
        "Check the QNX setup (SDP install, ssh key and alias, target reachable) and say what to fix. "
        "Run it first, and whenever a QNX tool fails. Reads only; prints fix commands, never changes anything."
    ),
    safety=SafetyClass.OBSERVE,
    factory=make,
    qnx_tooling=("qnxsdp-env", "qcc", "make", "ssh"),
    success_metric="Names the right cause and a working fix command for at least 5 of 6 known failure states; healthy passes in under 10 s.",
    example_output='{"status": "ok", "passed": ["config", "sdp", "target"], "problems": []}',
)
