"""End-to-end: start the real MCP server over stdio and call tools like an AI app would."""
import os
import sys

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import ROOT


def _params(extra_env=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = str(ROOT / "src")
    env.update(extra_env or {})
    return StdioServerParameters(command=sys.executable, args=["-m", "controlmyphone"], env=env)


async def _session_run(params, fn):
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await fn(session)


def _texts(result):
    return [c.text for c in result.content if getattr(c, "type", "") == "text"]


def test_tools_listed_and_working(fake_adb):
    async def flow(s):
        tools = {t.name for t in (await s.list_tools()).tools}
        shot = await s.call_tool("screenshot", {})
        ui = await s.call_tool("get_ui_elements", {})
        tap = await s.call_tool("tap_text", {"text": "Directions"})
        info = await s.call_tool("device_info", {})
        return tools, shot, ui, tap, info

    tools, shot, ui, tap, info = anyio.run(_session_run, _params(), flow)
    for name in ("screenshot", "get_ui_elements", "tap", "tap_element", "type_text", "press_key",
                 "open_app", "open_url", "send_file_to_phone", "wifi_pair_qr", "wifi_pair_code",
                 "wifi_connect", "wifi_from_usb", "list_devices"):
        assert name in tools
    assert "run_shell" not in tools and "install_apk" not in tools   # off by default
    kinds = [c.type for c in shot.content]
    assert "image" in kinds and "text" in kinds
    assert "Directions" in "\n".join(_texts(ui))
    assert "Tapped" in "\n".join(_texts(tap))
    assert "TECNO KL5" in "\n".join(_texts(info))
    assert any("input tap 140 540" in c for c in fake_adb.shell())


def test_read_only_mode_blocks_touch(fake_adb):
    async def flow(s):
        return await s.call_tool("tap", {"x": 10, "y": 10})

    res = anyio.run(_session_run, _params({"CONTROLMYPHONE_READ_ONLY": "1"}), flow)
    assert "read-only" in "\n".join(_texts(res))
    assert not any(c.startswith("input tap") for c in fake_adb.shell())


def test_shell_tool_opt_in(fake_adb):
    async def flow(s):
        return {t.name for t in (await s.list_tools()).tools}

    tools = anyio.run(_session_run, _params({"CONTROLMYPHONE_ALLOW_SHELL": "1"}), flow)
    assert "run_shell" in tools


def test_qr_tool_returns_image(fake_adb):
    async def flow(s):
        return await s.call_tool("wifi_pair_qr", {"timeout_seconds": 2})

    res = anyio.run(_session_run, _params(), flow)
    assert "image" in [c.type for c in res.content]
