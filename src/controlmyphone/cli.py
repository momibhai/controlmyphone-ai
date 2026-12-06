"""Command line: `controlmyphone` (runs the MCP server) plus setup helpers.

    controlmyphone                 run the MCP server on stdio (what AI apps call)
    controlmyphone setup           easy setup page in the browser (start here!)
    controlmyphone doctor         check adb, phone connection and settings
    controlmyphone devices         list phones
    controlmyphone pair-qr         connect a phone over Wi-Fi by scanning a QR code
    controlmyphone pair IP:PORT CODE [CONNECT_IP:PORT]
    controlmyphone connect IP:PORT
    controlmyphone wifi            phone on USB now -> switch to Wi-Fi
    controlmyphone screenshot [file.jpg]
    controlmyphone config          print the JSON to paste into Claude Desktop / Cursor
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from . import __version__, wireless
from .adb import Adb, AdbError, find_adb
from .device import Phone, PhoneError


def _ok(msg: str) -> None:
    print(f"  [OK]   {msg}")


def _bad(msg: str) -> None:
    print(f"  [FIX]  {msg}")


def cmd_doctor(_: argparse.Namespace) -> int:
    print(f"ControlMyPhone AI {__version__} - checking your setup\n")
    problems = 0
    try:
        path = find_adb()
        adb = Adb(path)
        _ok(f"adb found: {path} ({adb.version()})")
    except AdbError as exc:
        _bad(str(exc))
        return 1
    devices = adb.devices()
    if not devices:
        _bad("No phone found. Plug in the USB cable, turn on USB debugging "
             "(Settings > About phone > tap Build number 7 times > Developer options > USB debugging), "
             "or run: controlmyphone pair-qr")
        return 1
    for d in devices:
        (_ok if d.online else _bad)(d.describe())
        problems += 0 if d.online else 1
    online = [d for d in devices if d.online]
    if not online:
        return 1
    p = Phone(Adb(path, online[0].serial))
    try:
        info = p.info()
        _ok("Phone: " + ", ".join(f"{k}={v}" for k, v in info.items()))
        shot = p.screenshot(480)
        _ok(f"Screenshot works ({shot.screen_width}x{shot.screen_height})")
    except (AdbError, PhoneError) as exc:
        _bad(f"Screenshot failed: {exc}")
        problems += 1
    try:
        els = p.elements()
        _ok(f"Screen reading works ({len(els)} elements on screen)")
    except (AdbError, PhoneError) as exc:
        _bad(f"Screen reading failed: {exc}")
        problems += 1
    try:
        sdk = int(info.get("sdk", "0") or 0)
        if sdk >= 30:
            _ok("Android 11+ - cable-free pairing available: controlmyphone pair-qr")
        else:
            _ok("Android 10 or older - for Wi-Fi use: controlmyphone wifi (cable needed once)")
    except (ValueError, UnboundLocalError):
        pass
    try:
        tap_test = p.adb.shell("input keyevent 0", check=False)
        if "SecurityException" in tap_test or "INJECT_EVENTS" in tap_test:
            _bad("Touch input is blocked. On Xiaomi/Redmi/POCO also enable "
                 "'USB debugging (Security settings)' in Developer options.")
            problems += 1
        else:
            _ok("Touch/keyboard input allowed")
    except AdbError:
        pass
    print("\nAll good! Add ControlMyPhone AI to your AI app with: controlmyphone config" if not problems
          else f"\n{problems} thing(s) to fix above.")
    return 0 if not problems else 1


def cmd_devices(_: argparse.Namespace) -> int:
    devices = Adb().devices()
    if not devices:
        print("No phones connected.")
        return 1
    for d in devices:
        print(d.describe())
    return 0


def cmd_pair_qr(args: argparse.Namespace) -> int:
    adb = Adb()
    name, password, payload = wireless.make_qr_payload()
    png = Path.home() / ".controlmyphone" / "pair-qr.png"
    png.parent.mkdir(parents=True, exist_ok=True)
    png.write_bytes(wireless.qr_png(payload))
    try:
        print(wireless.qr_ascii(payload))
    except UnicodeEncodeError:  # old Windows consoles can't draw the QR blocks
        print("(This terminal can't draw the QR code - opening it as a picture instead.)")
    if os.name == "nt":
        try:
            os.startfile(str(png))  # type: ignore[attr-defined]
        except OSError:
            pass
    print("On your phone: Settings > Developer options > Wireless debugging >")
    print("               Pair device with QR code  -> scan the code above")
    print(f"(If the code above looks broken, open {png})")
    print("Phone and computer must be on the same Wi-Fi. Waiting...\n")
    try:
        print(wireless.wait_for_qr_pair(adb, name, password, args.timeout))
        return 0
    except AdbError as exc:
        print(f"Failed: {exc}")
        return 1


def cmd_pair(args: argparse.Namespace) -> int:
    adb = Adb()
    try:
        print(wireless.pair(adb, args.address, args.code))
        if args.connect:
            print(wireless.connect(adb, args.connect))
        else:
            print("Now run: controlmyphone connect IP:PORT  (from the main Wireless debugging screen)")
        return 0
    except AdbError as exc:
        print(f"Failed: {exc}")
        return 1


def cmd_connect(args: argparse.Namespace) -> int:
    try:
        print(wireless.connect(Adb(), args.address))
        return 0
    except AdbError as exc:
        print(f"Failed: {exc}")
        return 1


def cmd_wifi(args: argparse.Namespace) -> int:
    p = Phone(Adb())
    try:
        p.select(None)
        print(wireless.usb_to_wifi(p.adb, args.port))
        return 0
    except (AdbError, PhoneError) as exc:
        print(f"Failed: {exc}")
        return 1


def cmd_screenshot(args: argparse.Namespace) -> int:
    p = Phone(Adb())
    try:
        p.select(None)
        shot = p.screenshot()
        out = Path(args.file or f"phone-screenshot.{ 'jpg' if shot.format == 'jpeg' else 'png'}")
        out.write_bytes(shot.data)
        print(f"Saved {out} ({shot.width}x{shot.height})")
        return 0
    except (AdbError, PhoneError) as exc:
        print(f"Failed: {exc}")
        return 1


def cmd_setup(args: argparse.Namespace) -> int:
    from .wizard import run
    run(open_browser=not args.no_browser, port=args.port)
    return 0


def server_entry() -> dict:
    """Point the AI app at this exact program (the .exe, or the Python that has
    ControlMyPhone AI installed - works for venvs and avoids other copies on PATH)."""
    from .installer import server_command
    return server_command()


def cmd_config(_: argparse.Namespace) -> int:
    entry = server_entry()
    try:
        entry["env"] = {"CONTROLMYPHONE_ADB": find_adb()}
    except AdbError:
        pass
    print("Claude Desktop / Cursor / Windsurf - add this inside \"mcpServers\":\n")
    print(json.dumps({"controlmyphone": entry}, indent=2))
    if os.name == "nt":
        cfg = Path(os.environ.get("APPDATA", "")) / "Claude" / "claude_desktop_config.json"
    elif sys.platform == "darwin":
        cfg = Path.home() / "Library/Application Support/Claude/claude_desktop_config.json"
    else:
        cfg = Path.home() / ".config/Claude/claude_desktop_config.json"
    print(f"\nClaude Desktop config file: {cfg}")
    cmd = " ".join([entry["command"]] + entry["args"])
    print(f"\nClaude Code (one command):\n  claude mcp add controlmyphone -- {cmd}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="controlmyphone", description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--version", action="version", version=f"controlmyphone {__version__}")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("serve", help="run the MCP server on stdio (default)")
    st = sub.add_parser("setup", help="easy setup page in your browser (recommended)")
    st.add_argument("--no-browser", action="store_true")
    st.add_argument("--port", type=int, default=0)
    st.set_defaults(func=cmd_setup)
    sub.add_parser("doctor", help="check the setup").set_defaults(func=cmd_doctor)
    sub.add_parser("devices", help="list phones").set_defaults(func=cmd_devices)
    q = sub.add_parser("pair-qr", help="pair over Wi-Fi with a QR code (Android 11+)")
    q.add_argument("--timeout", type=float, default=120)
    q.set_defaults(func=cmd_pair_qr)
    pr = sub.add_parser("pair", help="pair over Wi-Fi with a pairing code (Android 11+)")
    pr.add_argument("address")
    pr.add_argument("code")
    pr.add_argument("connect", nargs="?")
    pr.set_defaults(func=cmd_pair)
    c = sub.add_parser("connect", help="connect to a paired phone over Wi-Fi")
    c.add_argument("address")
    c.set_defaults(func=cmd_connect)
    w = sub.add_parser("wifi", help="switch a USB-connected phone to Wi-Fi")
    w.add_argument("--port", type=int, default=5555)
    w.set_defaults(func=cmd_wifi)
    s = sub.add_parser("screenshot", help="save a screenshot")
    s.add_argument("file", nargs="?")
    s.set_defaults(func=cmd_screenshot)
    sub.add_parser("config", help="print MCP client config").set_defaults(func=cmd_config)
    args = parser.parse_args(argv)
    if not args.cmd and getattr(sys, "frozen", False):
        # ControlMyPhone.exe was double-clicked: open the friendly setup page
        return cmd_setup(argparse.Namespace(no_browser=False, port=0))
    if not args.cmd or args.cmd == "serve":
        from .server import main as serve
        serve()
        return 0
    try:
        return args.func(args)
    except AdbError as exc:
        print(f"Error: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
