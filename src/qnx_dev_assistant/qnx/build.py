"""Read the output of the SDP's ``make`` and ``qcc``, and find what a build produced.

The QNX recursive ``make`` prints every command it runs, so a one-file build is about 35
lines per architecture. What matters is the compiler and linker diagnostics (gcc's
``file:line:col: error: message``, the linker's ``undefined reference`` and ``cannot find
-l``), so those are parsed out and everything else is dropped.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .output import sanitize

# Architecture name used by the tools -> folder under nto/ in a QNX recursive-make project.
ARCH_DIRS = {"x86_64": "x86_64", "aarch64le": "aarch64"}
MAX_ERRORS = 5
MAX_WARNINGS = 3
MAX_MESSAGE = 160

_GCC = re.compile(r"^(?P<file>.+?):(?P<line>\d+):(?:(?P<col>\d+):)? (?P<sev>fatal error|error|warning): (?P<msg>.+)$")
_UNDEFINED = re.compile(r"^(?P<file>.+?):\(\.[\w.]+\+0x[0-9a-f]+\): (?P<msg>undefined reference to .+)$")  # (.text.startup+0x5)
_NO_LIBRARY = re.compile(r"-ld: (?P<msg>cannot find -l[\w.+-]+)")
_MAKE_ERROR = re.compile(r"^\S*make\S*: \*\*\* (?P<msg>.+)$", re.I)
_RECURSION = re.compile(r"^\[.*\] Error \d+$")  # "make: *** [recurse.mk:134: all] Error 2": noise after the real error
_NOT_ARTIFACTS = {".o", ".dep", ".use", ".d", ".pinfo", ".map"}
MAX_BINARIES = 10


@dataclass
class Diagnostics:
    errors: list[dict[str, str]] = field(default_factory=list)
    error_count: int = 0
    warnings: list[dict[str, str]] = field(default_factory=list)
    warning_count: int = 0


def _where(file: str, line: str | None, col: str | None, project: Path, sdp: str) -> str:
    text = file.strip().replace("\\", "/")
    root = project.as_posix().rstrip("/") + "/"
    if text.lower().startswith(root.lower()):
        text = text[len(root):]
    elif sdp and text.lower().startswith(sdp.lower()):
        text = "<SDP>" + text[len(sdp):]
    return ":".join(p for p in (text, line, col) if p)


def _shorten(text: str, project: Path, sdp: str) -> str:
    """Drop the project folder from paths inside a message and name the SDP folder."""
    text = re.sub(re.escape(project.as_posix().rstrip("/") + "/"), "", text, flags=re.I)
    return re.sub(re.escape(sdp), "<SDP>", text, flags=re.I) if sdp else text


def _message(text: str, project: Path, sdp: str) -> str:
    clean, _ = sanitize(_shorten(text.strip().replace("\\", "/"), project, sdp), MAX_MESSAGE)
    return clean.replace("\n", " ")


def parse_diagnostics(text: str, project: Path, sdp_root: Path | None = None) -> Diagnostics:
    """Errors and warnings from compiler, linker and make output, deduplicated, in order."""
    sdp = sdp_root.as_posix().rstrip("/") if sdp_root else ""
    found = Diagnostics()
    seen: set[tuple[str, str, str]] = set()
    for raw in text.splitlines():
        line = raw.rstrip()
        entry: tuple[str, str, str] | None = None
        if m := _GCC.match(line):
            severity = "warning" if m["sev"] == "warning" else "error"
            entry = (severity, _where(m["file"], m["line"], m["col"], project, sdp), _message(m["msg"], project, sdp))
        elif m := _UNDEFINED.match(line):
            entry = ("error", _where(m["file"], None, None, project, sdp), _message(m["msg"], project, sdp))
        elif m := _NO_LIBRARY.search(line):
            entry = ("error", "link", _message(m["msg"], project, sdp))
        elif (m := _MAKE_ERROR.match(line)) and not _RECURSION.match(m["msg"]):
            entry = ("error", "make", _message(m["msg"], project, sdp))
        if entry is None or entry in seen:
            continue
        seen.add(entry)
        severity, where, message = entry
        item = {"where": where, "message": message}
        if severity == "error":
            found.error_count += 1
            if len(found.errors) < MAX_ERRORS:
                found.errors.append(item)
        else:
            found.warning_count += 1
            if len(found.warnings) < MAX_WARNINGS:
                found.warnings.append(item)
    return found


def tail_lines(text: str, count: int = 15) -> str:
    """The last non-empty lines, for a failure that has no recognisable diagnostic."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    return "\n".join(lines[-count:])


def architectures(project: Path) -> dict[str, str]:
    """The architectures a recursive-make project has: name -> folder under nto/."""
    nto = project / "nto"
    return {name: folder for name, folder in ARCH_DIRS.items() if (nto / folder).is_dir()}


def find_binaries(project: Path, folder: str) -> list[dict[str, object]]:
    """Files in the variant folders (``nto/<folder>/o``, ``o-le``, ``so``...) that are build products."""
    base = project / "nto" / folder
    found: list[dict[str, object]] = []
    try:
        variants = sorted(p for p in base.iterdir() if p.is_dir() and (p / "Makefile").is_file())
    except OSError:
        return found
    for variant in variants:
        for item in sorted(variant.iterdir()):
            if item.is_symlink() or not item.is_file() or item.name == "Makefile" or item.suffix in _NOT_ARTIFACTS:
                continue
            found.append({"path": item.relative_to(project).as_posix(), "bytes": item.stat().st_size})
    return found[:MAX_BINARIES]
