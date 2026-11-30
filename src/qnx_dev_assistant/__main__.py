"""Command line: serve over stdio (default), ``--check`` or ``--list-toolsets``.

In serve mode stdout carries only the MCP protocol; all logging goes to stderr.
"""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .registry import build_registry, discover
from .server.app import build_server


def _list_toolsets() -> int:
    specs = discover()
    for toolset in sorted({s.toolset for s in specs}):
        print(f"[{toolset}]")
        for s in specs:
            if s.toolset == toolset:
                print(f"  {s.name}  ({s.safety.name.lower()})  uses: {', '.join(s.qnx_tooling)}")
    print("Select with QNX_TOOLSETS (comma list, 'all'), QNX_EXCLUDE_TOOLS, QNX_MAX_SAFETY (observe|build|deploy|destructive).")
    return 0


def _check() -> int:
    registry = build_registry()
    print(f"safety cap: {registry.max_safety.name.lower()}")
    print("tools: " + ", ".join(s.name for s in registry.specs))
    if registry.degraded:
        print(f"CONFIGURATION ERROR: {registry.config_error}")
        print("The server would start in degraded mode with only qnx_doctor.")
        return 1
    print("configuration OK")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="qnx-dev-assistant", description="QNX Developer Assistant MCP server (stdio).")
    parser.add_argument("--check", action="store_true", help="validate the configuration and exit")
    parser.add_argument("--list-toolsets", action="store_true", help="list toolsets and tools and exit")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = parser.parse_args(argv)
    if args.list_toolsets:
        return _list_toolsets()
    if args.check:
        return _check()
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    server, registry = build_server()
    if registry.degraded:
        print(f"qnx-dev-assistant: configuration error, starting in degraded mode: {registry.config_error}", file=sys.stderr)
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
