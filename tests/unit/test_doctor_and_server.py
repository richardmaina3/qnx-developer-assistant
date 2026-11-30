import asyncio
import json
import os
import sys

import pytest
from mcp import Client, StdioServerParameters

from qnx_dev_assistant.context import ToolContext
from qnx_dev_assistant.qnx.replay import ReplayRunner
from qnx_dev_assistant.qnx.ssh import ssh_argv
from qnx_dev_assistant.server.app import INSTRUCTIONS, build_server
from qnx_dev_assistant.tools.core import doctor

ECHO = ssh_argv("qnx-qemu", "echo ok")
SDP_ENV = {"PATH": "x", "QNX_TARGET": "t"}


def result_data(result):
    if getattr(result, "structured_content", None):
        return result.structured_content
    return json.loads(result.content[0].text)


@pytest.fixture(autouse=True)
def fake_tools_on_path(monkeypatch):
    monkeypatch.setattr(doctor, "find_tool", lambda env, name: f"/sdp/{name}")


def call_doctor(runner, **ctx_kwargs):
    ctx = ToolContext(runner, environ={}, sdp_env=ctx_kwargs.pop("sdp_env", SDP_ENV), **ctx_kwargs)
    return asyncio.run(doctor.make(ctx)())


def test_doctor_healthy():
    out = call_doctor(ReplayRunner({"calls": [{"argv": ECHO, "returncode": 0, "stdout": "ok\n"}]}))
    assert out["status"] == "ok" and out["passed"] == ["config", "sdp", "target"] and out["problems"] == []


def test_doctor_reports_an_unreachable_target_with_a_step_for_the_user():
    out = call_doctor(ReplayRunner({"calls": [{"argv": ECHO, "returncode": 255, "stderr": "Corrupted MAC on input.\n"}]}))
    assert out["status"] == "problems"
    p = out["problems"][0]
    assert p["check"] == "target" and "Corrupted MAC" in p["problem"]
    assert p["steps"][0]["who"] == "you" and "ssh qnx-qemu" in p["steps"][0]["command"]
    assert out["passed"] == ["config", "sdp"]


def test_doctor_reports_a_missing_sdp(tmp_path, monkeypatch):
    monkeypatch.setenv("QNX_SDP_ROOT", str(tmp_path))
    runner = ReplayRunner({"calls": [{"argv": ECHO, "returncode": 0, "stdout": "ok\n"}]})
    ctx = ToolContext(runner, environ={"QNX_SDP_ROOT": str(tmp_path)})
    out = asyncio.run(doctor.make(ctx)())
    problem = next(p for p in out["problems"] if p["check"] == "sdp")
    assert "QNX_SDP_ROOT" in problem["problem"]


def test_doctor_in_degraded_mode_names_the_error_and_valid_choices():
    runner = ReplayRunner({"calls": [{"argv": ECHO, "returncode": 0, "stdout": "ok\n"}]})
    out = call_doctor(runner, config_error="unknown toolset 'bogus'", valid={"toolsets": ("core", "all")})
    cfg = next(p for p in out["problems"] if p["check"] == "config")
    assert "bogus" in cfg["problem"] and cfg["valid"]["toolsets"] == ["core", "all"]


# ---- server over the in-memory transport -----------------------------------
def make_server(env=None):
    runner = ReplayRunner({"calls": [{"argv": ECHO, "returncode": 0, "stdout": "ok\n"}]})
    return build_server(env or {}, context=ToolContext(runner, environ=env or {}, sdp_env=SDP_ENV))


def test_server_lists_the_doctor_with_explicit_annotations_and_instructions():
    server, registry = make_server()
    assert not registry.degraded

    async def go():
        async with Client(server) as c:
            tools = (await c.list_tools()).tools
            return c.instructions, tools, result_data(await c.call_tool("qnx_doctor", {}))

    instructions, tools, data = asyncio.run(go())
    assert instructions == INSTRUCTIONS and len(INSTRUCTIONS) < 2000
    assert [t.name for t in tools] == ["qnx_doctor"]
    a = tools[0].annotations
    assert a.read_only_hint is True and a.destructive_hint is False and a.open_world_hint is False
    assert data["status"] == "ok"


def test_server_degrades_to_the_doctor_on_a_bad_setting():
    server, registry = make_server({"QNX_TOOLSETS": "bogus"})
    assert registry.degraded

    async def go():
        async with Client(server) as c:
            return [t.name for t in (await c.list_tools()).tools], result_data(await c.call_tool("qnx_doctor", {}))

    names, data = asyncio.run(go())
    assert names == ["qnx_doctor"]
    config = next(p for p in data["problems"] if p["check"] == "config")
    assert "bogus" in config["problem"] and "core" in config["valid"]["toolsets"]


# ---- the real stdio server ---------------------------------------------------
def stdio_params(extra_env=None):
    env = {"QNX_TARGET_ALIAS": "qnx-qemu"}
    env.update(extra_env or {})
    return StdioServerParameters(command=sys.executable, args=["-m", "qnx_dev_assistant"], env=env)


def test_real_stdio_server_lists_tools_and_keeps_stdout_clean():
    async def go():
        async with Client(stdio_params()) as c:
            return [t.name for t in (await c.list_tools()).tools]

    assert asyncio.run(go()) == ["qnx_doctor"]


def test_real_stdio_server_in_degraded_mode_still_connects():
    async def go():
        async with Client(stdio_params({"QNX_TOOLSETS": "bogus"})) as c:
            return [t.name for t in (await c.list_tools()).tools]

    assert asyncio.run(go()) == ["qnx_doctor"]


@pytest.mark.integration
@pytest.mark.skipif(os.environ.get("QNX_RUN_INTEGRATION") != "1", reason="set QNX_RUN_INTEGRATION=1 with a running target")
def test_real_doctor_against_the_live_target():
    async def go():
        async with Client(stdio_params()) as c:
            return result_data(await c.call_tool("qnx_doctor", {}))

    data = asyncio.run(go())
    assert data["status"] == "ok", data
