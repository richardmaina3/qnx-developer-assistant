"""Fixed ssh command templates for the single configured target.

ssh sends one string to the target's shell, so remote commands come only from the fixed
templates below; the few variable parts are validated against strict patterns and quoted,
and data (such as a binary) travels on standard input, never in the command string.
The target is the user's ssh host alias; no tool parameter chooses a host, user or port.
"""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import tempfile
from dataclasses import dataclass
from typing import Mapping

from .runner import Runner, RunResult

DEFAULT_ALIAS = "qnx-qemu"
_ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10")

_SLOTS = {
    "target_file": re.compile(r"^/tmp/[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"),
    "identifier": re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$"),
    "uint": re.compile(r"^[0-9]{1,6}$"),
    "process_name": re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"),
}
_ARG = re.compile(r"^[A-Za-z0-9_@%+=:,./-]{0,200}$")  # one program argument; the same set as validation.ProgramArg
MAX_ARGS = 8


def _render_args(value: object) -> str:
    """A list of program arguments as a command-line tail: each one checked, quoted, led by a space."""
    if isinstance(value, str) or not isinstance(value, (list, tuple)) or len(value) > MAX_ARGS:
        raise TemplateError(f"args must be a list of at most {MAX_ARGS} strings")
    for item in value:
        if not isinstance(item, str) or not _ARG.match(item):
            raise TemplateError("an argument has characters outside the allowed set")
    return "".join(" " + shlex.quote(item) for item in value)


class TemplateError(ValueError):
    pass


def target_alias(environ: Mapping[str, str] | None = None) -> str:
    """The one configured target alias (``QNX_TARGET_ALIAS``, default ``qnx-qemu``)."""
    alias = (environ if environ is not None else os.environ).get("QNX_TARGET_ALIAS", DEFAULT_ALIAS)
    if not _ALIAS.match(alias):
        raise TemplateError("QNX_TARGET_ALIAS must be a plain ssh host alias (letters, digits, '.', '_', '-')")
    return alias


@dataclass(frozen=True)
class RemoteTemplate:
    name: str
    template: str
    slots: Mapping[str, str] = None  # slot name -> kind in _SLOTS

    def render(self, **values: str) -> str:
        slots = dict(self.slots or {})
        if set(values) != set(slots):
            raise TemplateError(f"template {self.name!r} needs exactly these values: {sorted(slots)}")
        safe = {}
        for key, kind in slots.items():
            if kind == "args":
                safe[key] = _render_args(values[key])
                continue
            value = str(values[key])
            if not _SLOTS[kind].match(value):
                raise TemplateError(f"{key} does not match the allowed pattern for {kind}")
            safe[key] = shlex.quote(value)
        return self.template.format(**safe)


TEMPLATES: dict[str, RemoteTemplate] = {t.name: t for t in (
    RemoteTemplate("echo_ok", "echo ok"),
    RemoteTemplate("uname", "uname -a"),
    RemoteTemplate("pidin", "pidin"),
    RemoteTemplate("pidin_info", "pidin info"),
    # One row per thread, comma-separated, name last and not cut at 28 characters (the default format cuts it):
    # pid, tid, priority, state, what it is blocked on (empty when nothing), program path.
    RemoteTemplate("pidin_table", 'pidin -F "%a,%b,%p,%J,%B,%n"'),
    RemoteTemplate("slog2info", "slog2info"),
    # The log with the time, program, thread, event code and severity as a word on every line. The target cuts it
    # down first: the log is mostly noise and a long listing would push the newest lines past the output cap.
    # Serious lines only, or the lines that mention one program (any case); both keep the newest 500.
    RemoteTemplate("slog2info_serious", 'slog2info -S -t | grep -E "SLOG2_(SHUTDOWN|CRITICAL|ERROR|WARNING) " | tail -n 500'),
    RemoteTemplate("slog2info_program", "slog2info -S -t | grep -i -F {name} | tail -n 500", {"name": "process_name"}),
    RemoteTemplate("df", "df -h"),
    RemoteTemplate("mount", "mount"),
    RemoteTemplate("deploy", "cat > {path} && chmod 755 {path}", {"path": "target_file"}),
    RemoteTemplate("remote_size", "ls -l {path}", {"path": "target_file"}),
    # The target's own `timeout -s KILL` ends the program even if it ignores SIGTERM, and it is the only
    # reliable limit: killing the local ssh leaves the program running on the target.
    RemoteTemplate("run_timed", "timeout -s KILL {seconds} {path}{args}",
                   {"seconds": "uint", "path": "target_file", "args": "args"}),
    # Detached start: no stdin, output to a log file, and the exit status appended to it as "[exit N]".
    # The redirects are an `exec` inside the subshell: with the redirects written after the group, the
    # target's shell keeps the ssh session open until the program ends (measured, 2026-12-04).
    RemoteTemplate("run_background", '( exec </dev/null >{log} 2>&1; timeout -s KILL {seconds} {path}{args}; echo "[exit $?]" ) &',
                   {"seconds": "uint", "path": "target_file", "args": "args", "log": "target_file"}),
    RemoteTemplate("read_log", "tail -c 4000 {path}", {"path": "target_file"}),
    RemoteTemplate("process_ids", "slay -p {name}", {"name": "process_name"}),  # prints pids, kills nothing
    RemoteTemplate("stop_program", "slay -Q -s KILL {name}", {"name": "process_name"}),
)}


def ssh_environment(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment ssh runs with.

    Windows OpenSSH exits 255 with no output when PROGRAMDATA is missing, and an MCP client
    may start the server with a reduced environment, so make sure it is set.
    """
    env = dict(os.environ if base is None else base)
    if os.name == "nt" and not any(k.upper() == "PROGRAMDATA" for k in env):
        env["PROGRAMDATA"] = os.path.join(env.get("SYSTEMDRIVE", "C:") + os.sep, "ProgramData")
    return env


_LOG_LEVELS = ("ERROR", "INFO")


def ssh_argv(alias: str, remote_command: str, log_level: str = "ERROR") -> list[str]:
    """The ssh command line. ``INFO`` keeps connection errors such as "Corrupted MAC on input",
    which ``ERROR`` hides; the doctor uses it, other tools keep the quieter default."""
    if not _ALIAS.match(alias):
        raise TemplateError("invalid ssh host alias")
    if log_level not in _LOG_LEVELS:
        raise TemplateError(f"log_level must be one of {_LOG_LEVELS}")
    options = SSH_OPTIONS if log_level == "ERROR" else tuple(f"LogLevel={log_level}" if o == "LogLevel=ERROR" else o for o in SSH_OPTIONS)
    return ["ssh", *options, alias, remote_command]


async def ssh_run(
    runner: Runner,
    template: str,
    *,
    alias: str | None = None,
    stdin: bytes | None = None,
    timeout: float = 30.0,
    log_level: str = "ERROR",
    **values: str,
) -> RunResult:
    """Run one fixed template on the target and return the result."""
    try:
        tpl = TEMPLATES[template]
    except KeyError:
        raise TemplateError(f"unknown remote template {template!r}; known: {sorted(TEMPLATES)}") from None
    command = tpl.render(**values)
    # ssh runs from the temporary folder: a Git-for-Windows ssh treats the Windows-style
    # "UserKnownHostsFile NUL" as a file name and would write a file called NUL into the
    # server's working folder, which is usually the user's project.
    return await runner.run(
        ssh_argv(alias or target_alias(), command, log_level), env=ssh_environment(), stdin=stdin, timeout=timeout,
        cwd=tempfile.gettempdir(),
    )


SSH_FAILED = 255  # ssh's own exit code for a connection problem


async def ssh_run_retrying(
    runner: Runner,
    template: str,
    *,
    retry: bool = True,
    pause: float = 1.0,
    **kwargs: object,
) -> RunResult:
    """``ssh_run``, tried once more when ssh itself fails (exit 255 and no output).

    The target now and then refuses a connection. Use it for steps that are safe to repeat (copying, listing,
    stopping, reading); pass ``retry=False`` for anything that must not run twice, such as starting a program.
    """
    result = await ssh_run(runner, template, **kwargs)  # type: ignore[arg-type]
    if retry and result.returncode == SSH_FAILED and not result.stdout.strip():
        await asyncio.sleep(pause)
        result = await ssh_run(runner, template, **kwargs)  # type: ignore[arg-type]
    return result


_OS_VERSION = re.compile(r"^QNX\s+\S+\s+(\d+\.\d+\.\d+)\b")


def target_os_version(uname_output: str) -> str | None:
    """The QNX version in ``uname -a`` output from the target, such as ``8.0.0``."""
    match = _OS_VERSION.match(uname_output.strip())
    return match.group(1) if match else None
