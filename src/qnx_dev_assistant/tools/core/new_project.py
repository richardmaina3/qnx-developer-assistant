"""qnx_new_project: start a QNX project from one of our templates, and build it to prove it works.

A QNX project is more than a source file: recursive make (``Makefile``, ``common.mk`` and a ``Makefile`` in
``nto/<cpu>/<variant>/``), and a ``<name>.use`` usage file the build fails without. The templates carry all of
it, so a newcomer starts from a program that builds for both architectures with no edits, and each template
shows one thing that is particular to QNX:

* ``hello``: the project layout and a first program (the general starting point)
* ``message_passing``: native message passing, ``MsgSend`` blocking until the server's ``MsgReply``
* ``resource_manager``: a ``/dev/<name>`` device served by the program (``resmgr`` and ``iofunc``)
* ``realtime``: a periodic thread woken by a native timer pulse, its wake-up lateness measured at a priority you choose

The templates are our own code (``qnx_dev_assistant/templates``). The only thing substituted in them is the
project name, which is validated first, so nothing a caller types can become code. The tool never overwrites:
a folder that exists is refused. It writes only inside the workspace, then runs ``qnx_build`` on each project.
"""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass
from importlib import resources
from importlib.resources.abc import Traversable
from pathlib import Path
from typing import Annotated, Any, Awaitable, Callable, Literal

from pydantic import Field, StringConstraints

from ...context import ToolContext
from ...spec import SafetyClass, ToolSpec
from ...validation import PathRejected, confine_path
from . import build as qnx_build

PLACEHOLDER = "@NAME@"
NAME_PATTERN = r"^[a-z][a-z0-9_]{0,23}$"  # short enough for the _server and _client suffixes and for a /dev path
ProjectName = Annotated[str, StringConstraints(pattern=NAME_PATTERN)]
TemplateName = Literal["hello", "message_passing", "resource_manager", "realtime"]


@dataclass(frozen=True)
class Template:
    parts: tuple[tuple[str, str], ...]  # (folder inside the template, suffix of the project's name)
    teaches: str
    next_steps: tuple[str, ...]          # {p} stands for the first project's name, {n} for the name given


TEMPLATES: dict[str, Template] = {
    "hello": Template(
        parts=(("", ""),),
        teaches="A QNX project is recursive make plus a <name>.use file; this one builds for x86_64 and aarch64le. Edit {p}/{p}.cpp.",
        next_steps=("qnx_run binary={p}/nto/x86_64/o/{p} args=[world]",),
    ),
    "message_passing": Template(
        parts=(("server", "_server"), ("client", "_client")),
        teaches="MsgSend blocks the client until the server calls MsgReply; the server registers the name {n} with name_attach, the client finds it with name_open.",
        next_steps=("qnx_run binary={n}_server/nto/x86_64/o/{n}_server background=true",
                    "qnx_run binary={n}_client/nto/x86_64/o/{n}_client args=[hi]",
                    "for the blocked states, start the server with args=[6000] and look with qnx_processes while the client waits"),
    ),
    "resource_manager": Template(
        parts=(("", ""),),
        teaches="A resource manager owns a path: /dev/{n} is served by this process, and open, read and write on it arrive as messages.",
        next_steps=("qnx_run binary={p}/nto/x86_64/o/{p} background=true timeout_s=60",
                    "in your own terminal: ssh qnx-qemu cat /dev/{n}   and   ssh qnx-qemu \"echo new text > /dev/{n}\""),
    ),
    "realtime": Template(
        parts=(("", ""),),
        teaches=("QNX schedules by priority: a thread above the busy threads' priority 5 preempts them at once, so its wake-ups stay close to on time; "
                 "at 5 or below it waits its turn. The timer is a native one: SIGEV_PULSE delivers a pulse, MsgReceivePulse waits for it."),
        next_steps=("qnx_run binary={p}/nto/x86_64/o/{p} args=[60]   then   qnx_run binary={p}/nto/x86_64/o/{p} args=[5]   and compare p99 and missed",
                    "to see the threads, start it with args=[60,10,20] background=true and call qnx_processes name={p} while it runs"),
    ),
}


def _error(problem: str, fix: str) -> dict[str, Any]:
    return {"status": "error", "problem": problem, "fix": fix}


def _template_root(template: str, folder: str) -> Traversable:
    root = resources.files("qnx_dev_assistant").joinpath("templates", template)
    return root.joinpath(folder) if folder else root


def _files(node: Traversable, prefix: str = "") -> list[tuple[str, Traversable]]:
    """Every file under ``node`` as (path relative to it, file), in a fixed order."""
    found: list[tuple[str, Traversable]] = []
    for item in sorted(node.iterdir(), key=lambda entry: entry.name):
        relative = f"{prefix}{item.name}"
        if item.is_dir():
            found.extend(_files(item, relative + "/"))
        else:
            found.append((relative, item))
    return found


def render(template: str, name: str) -> dict[str, dict[str, str]]:
    """The files of a template for a project name: {project folder: {relative path: text}}. Nothing is written."""
    chosen = TEMPLATES[template]
    projects: dict[str, dict[str, str]] = {}
    for folder, suffix in chosen.parts:
        files = {}
        for relative, item in _files(_template_root(template, folder)):
            text = item.read_text(encoding="utf-8").replace("\r\n", "\n")
            files[relative.replace(PLACEHOLDER, name)] = text.replace(PLACEHOLDER, name)
        projects[name + suffix] = files
    return projects


def _write(root: Path, files: dict[str, str]) -> None:
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _built(result: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    """Whether a qnx_build result is a clean build, and the part of it worth showing when it is not."""
    if result.get("status") == "ok":
        return True, None
    return False, {key: result[key] for key in ("status", "problem", "fix", "builds", "note") if key in result}


def make(ctx: ToolContext) -> Callable[..., Awaitable[dict[str, Any]]]:
    async def qnx_new_project(
        template: Annotated[TemplateName, Field(description="hello, message_passing (a server and a client), resource_manager or realtime")],
        name: Annotated[ProjectName, Field(description="Project name: lowercase letters, digits, underscores; at most 24")],
        build: Annotated[bool, Field(description="Build it for both architectures after writing it")] = True,
    ) -> dict[str, Any]:
        if template not in TEMPLATES or not re.fullmatch(NAME_PATTERN, name):
            return _error("the template or the name is not valid", "Use hello, message_passing, resource_manager or realtime, and a lowercase name of at most 24 characters.")
        projects = render(template, name)
        folders: dict[str, Path] = {}
        for project in projects:
            try:
                folders[project] = confine_path(ctx.workspace, project)
            except PathRejected as exc:
                return _error(str(exc), "Choose another name.")
            if folders[project].exists():
                return _error(f"{project} already exists in the workspace, and nothing is overwritten", "Choose another name, or remove that folder first.")
        created: list[Path] = []
        try:
            for project, files in projects.items():
                _write(folders[project], files)
                created.append(folders[project])
        except OSError as exc:
            for folder in created + [f for f in folders.values() if f.exists() and f not in created]:
                shutil.rmtree(folder, ignore_errors=True)  # only folders this call has just made: none existed before
            return _error(f"could not write the project: {exc.strerror or exc}", "Check that the workspace is writable.")

        chosen = TEMPLATES[template]
        first = next(iter(projects))
        result: dict[str, Any] = {"status": "ok", "template": template, "projects": []}
        failed = False
        for project, files in projects.items():
            edit = [f"{project}/{path}" for path in files if path.endswith((".cpp", ".use"))]
            entry: dict[str, Any] = {"project": project, "edit": edit, "binary": f"{project}/nto/x86_64/o/{project}"}
            if ctx.has_aarch64:   # the user has an aarch64 target: say where that build is (it is always built)
                entry["binary_aarch64"] = f"{project}/nto/aarch64/o-le/{project}"
            if build:
                ok, shown = _built(await qnx_build.make(ctx)(project=project))
                entry["built"] = ok
                if not ok:
                    entry["build"] = shown
                    failed = True
            result["projects"].append(entry)
        if failed:
            result["status"] = "created_but_not_built"
        elif build:
            result["built_for"] = "x86_64 and aarch64le"
        result["next"] = [step.format(p=first, n=name) for step in chosen.next_steps]
        if ctx.has_aarch64:
            result["next"].append("to run on the aarch64 target, pass binary_aarch64 to qnx_run instead")
        result["teaches"] = chosen.teaches.format(p=first, n=name)
        return result

    return qnx_new_project


SPEC = ToolSpec(
    name="qnx_new_project",
    toolset="core",
    description=(
        "Start a QNX project from a template and build it for x86_64 and aarch64le: hello (layout and a first program), "
        "message_passing (a server and a client using MsgSend and MsgReply), resource_manager (a /dev/<name> device) or "
        "realtime (a timer-pulse thread whose lateness is measured at your priority). "
        "Writes inside the workspace and never overwrites. Returns what to edit and what to run next."
    ),
    safety=SafetyClass.BUILD,
    factory=make,
    qnx_tooling=("qnxsdp-env", "make", "qcc", "recurse.mk", "name_attach", "resmgr_attach", "timer_create", "MsgReceivePulse"),
    success_metric=(
        "Each template builds with no edits for both architectures, with no warnings, and runs on the QEMU target: hello prints its "
        "greeting and the operating system it runs on, the message-passing pair exchanges a message (the server reports ready, the "
        "client prints the reply), and the resource manager serves /dev/<name> so that reading returns its text and writing "
        "replaces it, and realtime prints its lateness figures with a lower p99 at a high priority than at the load's priority 5 under load. "
        "A folder that exists is never overwritten, and names are limited to lowercase letters, digits and underscores."
    ),
    example_output=(
        '{"status": "ok", "template": "hello", "projects": [{"project": "greeter", "edit": ["greeter/greeter.cpp", '
        '"greeter/greeter.use"], "binary": "greeter/nto/x86_64/o/greeter", "built": true}], "built_for": "x86_64 and aarch64le", '
        '"next": ["qnx_run binary=greeter/nto/x86_64/o/greeter args=[world]"], "teaches": "A QNX project is recursive make plus '
        'a <name>.use file; this one builds for x86_64 and aarch64le. Edit greeter/greeter.cpp."}'
    ),
)
