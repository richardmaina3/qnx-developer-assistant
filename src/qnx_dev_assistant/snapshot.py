"""The tools/list payload of the default configuration, for snapshot tests and generated docs."""

from __future__ import annotations

import asyncio
from typing import Any, Mapping

from mcp import Client

from .context import ToolContext
from .qnx.replay import ReplayRunner
from .server.app import build_server


async def _payload(environ: Mapping[str, str]) -> list[dict[str, Any]]:
    server, _ = build_server(environ, context=ToolContext(ReplayRunner({"calls": []}), environ=environ, sdp_env={}))
    async with Client(server) as client:
        tools = (await client.list_tools()).tools
    return [t.model_dump(by_alias=True, exclude_none=True, mode="json") for t in tools]


def tools_list_payload(environ: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    return asyncio.run(_payload(environ or {}))
