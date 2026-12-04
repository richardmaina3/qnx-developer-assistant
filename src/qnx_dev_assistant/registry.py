"""Tool discovery and selection.

Tool modules live in ``tools/<toolset>/<tool>.py`` and export ``SPEC``. They are found by
scanning the package (no central list to conflict between pull requests) and sorted so the
tool list is identical on every connection. Selection happens once, at process start:

- ``QNX_TOOLSETS``   comma list of toolsets (default ``core``; ``default`` and ``all`` work)
- ``QNX_EXCLUDE_TOOLS``  comma list of tool names to leave out
- ``QNX_MAX_SAFETY``  observe | build | deploy | destructive (default ``deploy``)

An unknown name is never ignored. The server instead starts in degraded mode with only
the doctor tool, which reports the problem and the valid names.
"""

from __future__ import annotations

import importlib
import os
import pkgutil
from dataclasses import dataclass
from typing import Mapping

from . import tools as _tools_pkg
from .settings import run_ceiling
from .spec import SafetyClass, ToolSpec
from .validation import MAX_RUN_SECONDS

DOCTOR = "qnx_doctor"
DEFAULT_TOOLSET = "core"
DEFAULT_MAX_SAFETY = SafetyClass.DEPLOY
SAFETY_NAMES = {c.name.lower(): c for c in SafetyClass}


class ConfigError(ValueError):
    """The selection is invalid; the message lists the valid choices."""


@dataclass(frozen=True)
class Registry:
    specs: tuple[ToolSpec, ...]
    toolsets: tuple[str, ...]
    tool_names: tuple[str, ...]
    max_safety: SafetyClass
    config_error: str | None = None

    @property
    def degraded(self) -> bool:
        return self.config_error is not None

    @property
    def valid(self) -> dict[str, tuple[str, ...]]:
        return {
            "toolsets": (*self.toolsets, "all", "default"),
            "tools": self.tool_names,
            "safety": tuple(SAFETY_NAMES),
            "run_seconds": (f"1 to {MAX_RUN_SECONDS}",),
        }


def discover() -> list[ToolSpec]:
    specs: list[ToolSpec] = []
    for toolset in sorted(m.name for m in pkgutil.iter_modules(_tools_pkg.__path__) if m.ispkg):
        pkg = importlib.import_module(f"{_tools_pkg.__name__}.{toolset}")
        for mod_info in sorted(pkgutil.iter_modules(pkg.__path__), key=lambda m: m.name):
            module = importlib.import_module(f"{pkg.__name__}.{mod_info.name}")
            spec = getattr(module, "SPEC", None)
            if spec is None:
                continue
            if spec.toolset != toolset:
                raise ConfigError(f"{module.__name__}: SPEC.toolset {spec.toolset!r} does not match its folder {toolset!r}")
            specs.append(spec)
    names = [s.name for s in specs]
    if len(set(names)) != len(names):
        raise ConfigError(f"duplicate tool names: {sorted({n for n in names if names.count(n) > 1})}")
    return sorted(specs, key=lambda s: s.name)


def _csv(value: str) -> list[str]:
    return [p.strip().lower() for p in value.split(",") if p.strip()]


def select(all_specs: list[ToolSpec], environ: Mapping[str, str]) -> list[ToolSpec]:
    toolsets = sorted({s.toolset for s in all_specs})
    names = sorted(s.name for s in all_specs)

    wanted = _csv(environ.get("QNX_TOOLSETS", DEFAULT_TOOLSET)) or [DEFAULT_TOOLSET]
    chosen: set[str] = set()
    for item in wanted:
        if item == "all":
            chosen.update(toolsets)
        elif item == "default":
            chosen.add(DEFAULT_TOOLSET)
        elif item in toolsets:
            chosen.add(item)
        else:
            raise ConfigError(f"unknown toolset {item!r} in QNX_TOOLSETS. Valid: {', '.join([*toolsets, 'all', 'default'])}")

    excluded = set(_csv(environ.get("QNX_EXCLUDE_TOOLS", "")))
    for item in excluded:
        if item not in names:
            raise ConfigError(f"unknown tool {item!r} in QNX_EXCLUDE_TOOLS. Valid: {', '.join(names)}")

    cap_name = (environ.get("QNX_MAX_SAFETY") or DEFAULT_MAX_SAFETY.name).strip().lower()
    if cap_name not in SAFETY_NAMES:
        raise ConfigError(f"unknown safety class {cap_name!r} in QNX_MAX_SAFETY. Valid: {', '.join(SAFETY_NAMES)}")
    cap = SAFETY_NAMES[cap_name]

    try:
        run_ceiling(environ)  # a bad QNX_MAX_RUN_SECONDS is a configuration error, like a bad safety class
    except ValueError as exc:
        raise ConfigError(str(exc)) from None

    selected = [s for s in all_specs if s.toolset in chosen and s.name not in excluded and s.safety <= cap]
    if not selected:
        raise ConfigError("the selection leaves no tools; relax QNX_TOOLSETS, QNX_EXCLUDE_TOOLS or QNX_MAX_SAFETY")
    return selected


def build_registry(environ: Mapping[str, str] | None = None, all_specs: list[ToolSpec] | None = None) -> Registry:
    env = os.environ if environ is None else environ
    specs = all_specs if all_specs is not None else discover()
    toolsets = tuple(sorted({s.toolset for s in specs}))
    names = tuple(sorted(s.name for s in specs))
    try:
        cap_text = (env.get("QNX_MAX_SAFETY") or DEFAULT_MAX_SAFETY.name).strip().lower()
        cap = SAFETY_NAMES.get(cap_text, DEFAULT_MAX_SAFETY)
        return Registry(tuple(select(specs, env)), toolsets, names, cap)
    except ConfigError as exc:
        doctor = next((s for s in specs if s.name == DOCTOR), None)
        if doctor is None:
            raise
        return Registry((doctor,), toolsets, names, DEFAULT_MAX_SAFETY, config_error=str(exc))
