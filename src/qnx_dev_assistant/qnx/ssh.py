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
DEFAULT_ALIAS_AARCH64 = "qnx-qemu-aarch64"   # only what fixtures and the doctor call it; the setting has no default
_ALIAS = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "LogLevel=ERROR", "-o", "ConnectTimeout=10")

_SLOTS = {
    "target_file": re.compile(r"^/tmp/[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"),
    "identifier": re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,63}$"),
    "uint": re.compile(r"^[0-9]{1,6}$"),
    "process_name": re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"),
    "stamp": re.compile(r"^\d\d \d\d \d\d:\d\d:\d\d$"),  # a time in the log's own order, "12 04 09:37:38" (month day time)
    "uint9": re.compile(r"^[0-9]{1,10}$"),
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


ARCHITECTURES = ("x86_64", "aarch64le")
AARCH64_VAR = "QNX_TARGET_ALIAS_AARCH64"


def target_alias(environ: Mapping[str, str] | None = None) -> str:
    """The configured x86_64 target alias (``QNX_TARGET_ALIAS``, default ``qnx-qemu``)."""
    alias = (environ if environ is not None else os.environ).get("QNX_TARGET_ALIAS", DEFAULT_ALIAS)
    if not _ALIAS.match(alias):
        raise TemplateError("QNX_TARGET_ALIAS must be a plain ssh host alias (letters, digits, '.', '_', '-')")
    return alias


def aarch64_alias(environ: Mapping[str, str] | None = None) -> str | None:
    """The aarch64le target alias (``QNX_TARGET_ALIAS_AARCH64``), or None when the user has not set one up.

    It is optional and has no default: without it every tool behaves as with a single x86_64 target."""
    env = environ if environ is not None else os.environ
    alias = (env.get(AARCH64_VAR) or "").strip()
    if not alias:
        return None
    if not _ALIAS.match(alias):
        raise TemplateError(f"{AARCH64_VAR} must be a plain ssh host alias (letters, digits, '.', '_', '-')")
    if alias == target_alias(env):
        raise TemplateError(f"{AARCH64_VAR} must name a different alias from QNX_TARGET_ALIAS: they are two targets")
    return alias


def target_aliases(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """The configured targets by architecture: always x86_64, and aarch64le when set up. The agent never names one."""
    aliases = {"x86_64": target_alias(environ)}
    if extra := aarch64_alias(environ):
        aliases["aarch64le"] = extra
    return aliases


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


# The awk program that cuts the log to a window (braces doubled: it goes through str.format). It reads `slog2info -S -t`
# and a start time in the log's own order in the variable s.
WINDOW_AWK = (
    'BEGIN{{split("Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec",n," ");for(i=1;i<=12;i++)m[n[i]]=sprintf("%02d",i)}} '
    '{{ts=m[$1]" "$2" "$3;sev="";for(i=4;i<=NF;i++)if($i~/^SLOG2_/){{sev=$i;break}}if(sev=="")next;'
    'bad=(sev~/SHUTDOWN|CRITICAL|ERROR|WARNING/);'
    'if(ts<s){{if(bad)e++;next}}'
    'if(bad){{if(++l<=1000)print "L "$0;else t=1}}else c[$4" "sev]++}} '
    'END{{print "E "e+0;print "T "t+0;for(k in c)print "C "c[k]" "k}}'
)

# Where the target's dumper writes the core file of a program that faults: `dumper -d /data/var/dumper -D cores` in the
# start-up script of an image made with mkqnximage, as <program name>.core (read from /proc/boot/startup.sh on the target).
DUMPER_DIR = "/data/var/dumper"

TEMPLATES: dict[str, RemoteTemplate] = {t.name: t for t in (
    RemoteTemplate("echo_ok", "echo ok"),
    RemoteTemplate("uname", "uname -a"),
    RemoteTemplate("pidin", "pidin"),
    RemoteTemplate("pidin_info", "pidin info"),
    # One row per thread, comma-separated, name last and not cut at 28 characters (the default format cuts it):
    # pid, tid, priority, state, what it is blocked on (empty when nothing), program path.
    RemoteTemplate("pidin_table", 'pidin -F "%a,%b,%p,%J,%B,%n"'),
    RemoteTemplate("slog2info", "slog2info"),
    # The log with the time, program, thread, event code and severity as a word on every line. The log is mostly
    # noise (about ten USB lines a second), so the target does the cutting and a long listing never has to cross ssh.
    # The target's clock in the form the window command takes, then each process with its start time (to the minute):
    # which sources in the log are old services and which began after your program did.
    RemoteTemplate("clock_and_processes", "date '+%m %d %H:%M:%S'; pidin -F \"%a,%t\""),
    RemoteTemplate("slog2info_program", "slog2info -S -t | grep -i -F {name} | tail -n 500", {"name": "process_name"}),
    RemoteTemplate("slog2info_pid", 'slog2info -S -t | grep -F ".{pid}" | tail -n 500', {"pid": "uint9"}),
    # Everything since a time: awk prints the warnings and worse in the window ("L ..."; at most 1000, "T 1" when cut),
    # how many came before it ("E n"), and a count of the other lines in it per process and severity ("C n ..."), so the
    # caller can name the programs that logged without reading the noise.
    RemoteTemplate("slog2info_window", "slog2info -S -t | awk -v s={start} '" + WINDOW_AWK + "'", {"start": "stamp"}),
    RemoteTemplate("df", "df -h"),
    RemoteTemplate("mount", "mount"),
    RemoteTemplate("deploy", "cat > {path} && chmod 755 {path}", {"path": "target_file"}),
    RemoteTemplate("remote_size", "ls -l {path}", {"path": "target_file"}),
    # The target's own `timeout -s KILL` ends the program even if it ignores SIGTERM, and it is the only
    # reliable limit: killing the local ssh leaves the program running on the target. The run is one ssh login that
    # also reads the log, because a finished program's log lines can be gone a few
    # logins later. Before the program: the target's clock and the process ids that exist (so the caller can tell old
    # services from new programs). After it: the log window since that clock, cut by the same awk as slog2info_window.
    # The markers are printed by the shell around the program, so the program's own output sits between the first
    # "@@qda-run" and the last "@@qda-log"; the exit status is the program's, passed on by `exit`.
    RemoteTemplate(
        "run_timed_logged",
        "rm -f " + DUMPER_DIR + "/{name}.core 2>/dev/null; "
        "s=$(date '+%m %d %H:%M:%S'); printf '@@qda-pids\\n'; pidin -F '%a' 2>/dev/null; printf '@@qda-run\\n'; "
        "timeout -s KILL {seconds} {path}{args}; r=$?; printf '\\n@@qda-log\\n'; "
        "slog2info -S -t 2>/dev/null | awk -v s=\"$s\" '" + WINDOW_AWK + "' 2>/dev/null; exit $r",
        {"seconds": "uint", "path": "target_file", "args": "args", "name": "process_name"},
    ),
    # The core file a faulting program left, copied to the host (the runner streams stdout to a file) and removed from the
    # target only when the copy succeeded: the target's /data partition is small and also holds the ssh keys. The run command
    # above removes an old core first, so a core found afterwards belongs to that run.
    RemoteTemplate("core_take", "cat " + DUMPER_DIR + "/{name}.core && rm -f " + DUMPER_DIR + "/{name}.core", {"name": "process_name"}),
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
    stdout_file: "str | os.PathLike[str] | None" = None,
    max_output: int | None = None,
    **values: str,
) -> RunResult:
    """Run one fixed template on the target and return the result. With ``stdout_file`` the command's output is
    written to that file instead of being returned (binary-safe, at most ``max_output`` bytes)."""
    try:
        tpl = TEMPLATES[template]
    except KeyError:
        raise TemplateError(f"unknown remote template {template!r}; known: {sorted(TEMPLATES)}") from None
    command = tpl.render(**values)
    # ssh runs from the temporary folder: a Git-for-Windows ssh treats the Windows-style
    # "UserKnownHostsFile NUL" as a file name and would write a file called NUL into the
    # server's working folder, which is usually the user's project.
    extra: dict[str, object] = {}
    if stdout_file is not None:
        extra["stdout_file"] = stdout_file
    if max_output is not None:
        extra["max_output"] = max_output
    return await runner.run(
        ssh_argv(alias or target_alias(), command, log_level), env=ssh_environment(), stdin=stdin, timeout=timeout,
        cwd=tempfile.gettempdir(), **extra,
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
