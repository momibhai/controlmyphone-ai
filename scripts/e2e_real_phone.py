"""Real-phone end-to-end test: talks to ControlMyPhone AI exactly like an AI app does
(MCP over stdio) and runs a safe, read-mostly routine on the connected phone.

    python scripts/e2e_real_phone.py

It only presses Home, opens Google Maps, reads the screen and presses Home again.
Results go to e2e_results/ (log + screenshots).
"""
from __future__ import annotations

import base64
import datetime as dt
import os
import sys
import time
from pathlib import Path

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "e2e_results"
OUT.mkdir(exist_ok=True)
LOG = OUT / "log.txt"
LOG.write_text("", encoding="utf-8")
results: list[tuple[str, bool]] = []


def log(msg: str) -> None:
    line = f"{dt.datetime.now():%H:%M:%S} {msg}"
    print(line, flush=True)
    with open(LOG, "a", encoding="utf-8") as fh:
        fh.write(line + "\n")


def text_of(res) -> str:
    return "\n".join(c.text for c in res.content if getattr(c, "type", "") == "text")


def save_images(res, name: str) -> int:
    n = 0
    for c in res.content:
        if getattr(c, "type", "") == "image":
            mime = getattr(c, "mimeType", None) or getattr(c, "mime_type", "")
            ext = "jpg" if "jpeg" in mime else "png"
            (OUT / f"{name}.{ext}").write_bytes(base64.b64decode(c.data))
            n += 1
    return n


async def step(session, title: str, tool: str, args: dict, expect: str = "", image: str = ""):
    t0 = time.time()
    try:
        res = await session.call_tool(tool, args)
        body = text_of(res)
        ok = not body.startswith("Error") and (not expect or expect.lower() in body.lower())
        if image:
            got = save_images(res, image)
            ok = ok and got > 0
            body += f"\n[{got} image saved as e2e_results/{image}]"
    except Exception as exc:  # noqa: BLE001
        body, ok = f"EXCEPTION {exc!r}", False
    results.append((title, ok))
    log(f"{'PASS' if ok else 'FAIL'}  {title}  ({tool}, {time.time() - t0:.1f}s)")
    for line in body.splitlines()[:25]:
        log("      " + line)
    return body


async def main() -> None:
    # CONTROLMYPHONE_CMD="C:\\path\\ControlMyPhone.exe" tests the one-file app instead
    exe = os.environ.get("CONTROLMYPHONE_CMD")
    command, args = (exe, ["serve"]) if exe else (sys.executable, ["-m", "controlmyphone"])
    params = StdioServerParameters(command=command, args=args, env=dict(os.environ))
    log(f"Starting ControlMyPhone AI server: {command} {' '.join(args)}")
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as s:
            await s.initialize()
            tools = [t.name for t in (await s.list_tools()).tools]
            log(f"PASS  MCP connected - {len(tools)} tools: {', '.join(tools)}")
            results.append(("MCP handshake", True))
            await step(s, "List devices", "list_devices", {}, "device")
            if not results[-1][1]:
                log("STOP  No phone connected. Plug in the USB cable (unlock the phone, tap Allow) "
                    "or connect over Wi-Fi with `controlmyphone setup`, then run this again.")
                (OUT / "DONE").write_text("no phone", encoding="utf-8")
                return
            await step(s, "Device info", "device_info", {}, "model")
            await step(s, "Press Home", "press_key", {"key": "home"}, "Pressed")
            await step(s, "Screenshot of home screen", "screenshot", {"max_side": 960}, "", "1_home")
            await step(s, "Read home screen elements", "get_ui_elements", {"limit": 40}, "elements")
            await step(s, "Open Google Maps by name", "open_app", {"app": "maps"}, "com.google.android.apps.maps")
            await step(s, "Wait for Maps to load", "wait", {"seconds": 3})
            await step(s, "Which app is in front", "current_app", {}, "maps")
            await step(s, "Read Maps screen", "get_ui_elements", {"limit": 40}, "elements")
            await step(s, "Find the search box", "find_elements", {"text": "search"})
            await step(s, "Screenshot of Maps", "screenshot", {"max_side": 960}, "", "2_maps")
            await step(s, "Back to Home", "press_key", {"key": "home", "look": True}, "Pressed", "3_home_again")
    passed = sum(ok for _, ok in results)
    log(f"RESULT: {passed}/{len(results)} steps passed")
    (OUT / "DONE").write_text(f"{passed}/{len(results)}", encoding="utf-8")


if __name__ == "__main__":
    anyio.run(main)
