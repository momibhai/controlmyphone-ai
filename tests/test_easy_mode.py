"""Easy Mode: the Android app backend, pairing, and the MCP server using it with no adb."""
import json
import os
import sys

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from conftest import ROOT
from fake_phone_app import FakeApp
from controlmyphone import app_backend
from controlmyphone.device import PhoneError


@pytest.fixture
def app(tmp_path, monkeypatch):
    monkeypatch.setenv("CONTROLMYPHONE_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(app_backend, "discover", lambda seconds=3: [])
    fake = FakeApp()
    yield fake
    fake.close()


def test_pair_saves_token(app):
    dev = app_backend.pair("127.0.0.1", app.port, timeout=5)
    assert dev.token == "tok123" and dev.model == "TECNO KL5"
    saved = app_backend.saved_devices()
    assert saved and saved[0].token == "tok123"


def test_pair_denied(app):
    app.allow = False
    with pytest.raises(PhoneError, match="Not allowed"):
        app_backend.pair("127.0.0.1", app.port, timeout=5)


def test_app_phone_actions(app, tmp_path):
    app_backend.pair("127.0.0.1", app.port, timeout=5)
    p = app_backend.connect_saved()
    assert isinstance(p, app_backend.AppPhone)
    assert p.info()["model"] == "TECNO KL5"
    shot = p.screenshot(800)
    assert (shot.width, shot.height) == (360, 800) and shot.scale == 0.5
    assert p.tap(180, 400) == (360, 800)                       # scaled back to real pixels
    els = p.elements()
    assert [e.label for e in els] == ["Directions", "Search here"]  # zero-size node dropped
    p.tap_text("direct")
    assert ("/tap", {"x": 140, "y": 540}) in app.calls
    p.type_text("سلام R-79", submit=True)                      # Unicode works in Easy Mode
    assert app.typed == "سلام R-79"
    f = tmp_path / "house.jpg"
    f.write_bytes(b"jpg")
    assert p.push(str(f), to_gallery=True) == "Pictures/ControlMyPhone/house.jpg"
    assert app.uploads["house.jpg"] == b"jpg"
    assert p.launch("whatsapp") == "com.whatsapp"
    p.scroll("down")
    with pytest.raises(PhoneError):
        p.pull("/sdcard/x", str(tmp_path))


def test_pick_falls_back_to_app_when_no_adb(app):
    with pytest.raises(PhoneError, match="Easy Mode"):
        app_backend.pick(None)
    app_backend.pair("127.0.0.1", app.port, timeout=5)
    assert isinstance(app_backend.pick(None), app_backend.AppPhone)


def test_unreachable_phone_message(app, tmp_path):
    app_backend.save_device(app_backend.AppDevice("x", "127.0.0.1", 1, "tok", "OTHER"))
    assert app_backend.connect_saved(timeout=0.5) is None


def test_mcp_server_uses_easy_mode_without_adb(app, tmp_path):
    app_backend.pair("127.0.0.1", app.port, timeout=5)
    env = dict(os.environ)
    env.update(PYTHONPATH=str(ROOT / "src"), CONTROLMYPHONE_ADB=str(tmp_path / "no-adb-here"),
               CONTROLMYPHONE_MODE="app")

    async def flow():
        params = StdioServerParameters(command=sys.executable, args=["-m", "controlmyphone"], env=env)
        async with stdio_client(params) as (r, w):
            async with ClientSession(r, w) as s:
                await s.initialize()
                info = await s.call_tool("device_info", {})
                ui = await s.call_tool("get_ui_elements", {})
                shot = await s.call_tool("screenshot", {"max_side": 640})
                typed = await s.call_tool("type_text", {"text": "hello"})
                devs = await s.call_tool("list_devices", {})
                return info, ui, shot, typed, devs

    info, ui, shot, typed, devs = anyio.run(flow)
    text = lambda r: "\n".join(c.text for c in r.content if c.type == "text")  # noqa: E731
    assert "Easy Mode app" in text(info)
    assert "Directions" in text(ui)
    assert "image" in [c.type for c in shot.content]
    assert "Typed 5" in text(typed)
    assert "easy-mode" in text(devs)
    assert app.typed == "hello"
    assert json.loads((tmp_path / "home" / "app_devices.json").read_text())[0]["token"] == "tok123"
