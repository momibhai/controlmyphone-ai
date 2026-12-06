#!/usr/bin/env python3
"""A pretend `adb` used by the tests. It logs every call to $FAKE_ADB_LOG and
answers like a Tecno phone running Android 14 with Google Maps open."""
import os
import sys
from pathlib import Path

FIX = Path(__file__).parent / "fixtures"
args = sys.argv[1:]
with open(os.environ["FAKE_ADB_LOG"], "a", encoding="utf-8") as fh:
    fh.write(" ".join(args) + "\n")

serial = args[1] if args[:1] == ["-s"] else ""
if args[:1] == ["-s"]:
    args = args[2:]
if args[:2] == ["shell", "getprop ro.serialno"]:
    same = "12685154BF002762" in serial or serial.startswith("192.168.1.101")
    sys.stdout.write(("12685154BF002762" if same else serial) + "\n")
    sys.exit(0)


def out(text: str, code: int = 0) -> None:
    sys.stdout.write(text)
    sys.exit(code)


cmd = args[0] if args else ""
if cmd == "version":
    out("Android Debug Bridge version 1.0.41\nVersion 35.0.2-fake\n")
if cmd == "devices":
    out(os.environ.get("FAKE_DEVICES",
                       "List of devices attached\n12685154BF002762       device usb:1-1 product:KL5 model:TECNO_KL5 device:KL5 transport_id:1\n\n"))
if cmd == "exec-out":
    if args[1].startswith("screencap"):
        sys.stdout.buffer.write((FIX / "screen.png").read_bytes())
        sys.exit(0)
    if args[1].startswith("cat"):
        out((FIX / "window_dump.xml").read_text())
if cmd == "shell":
    c = args[1]
    if c == "wm size":
        out("Physical size: 720x1600\n")
    if c.startswith("dumpsys input"):
        out("    SurfaceOrientation: 0\n")
    if c.startswith("uiautomator dump"):
        out("UI hierchary dumped to: /sdcard/controlmyphone_ui.xml\n")
    if c.startswith("getprop"):
        prop = c.split()[1]
        out({"ro.product.brand": "TECNO", "ro.product.model": "TECNO KL5",
             "ro.build.version.release": "14", "ro.build.version.sdk": "34"}.get(prop, "") + "\n")
    if c == "dumpsys battery":
        out("Current Battery Service state:\n  level: 87\n")
    if c.startswith("pm list packages"):
        if "adbkeyboard" in c:
            out(os.environ.get("FAKE_ADBKEYBOARD", ""))
        pk = ["com.whatsapp", "com.google.android.apps.maps", "com.android.chrome", "com.facebook.katana"]
        out("".join(f"package:{p}\n" for p in pk))
    if c.startswith("monkey"):
        out("Events injected: 1\n")
    if c == "dumpsys window":
        out("  mCurrentFocus=Window{abc u0 com.google.android.apps.maps/com.google.android.maps.MapsActivity}\n")
    if c.startswith("ip -f inet addr show wlan0"):
        out("    inet 192.168.1.23/24 brd 192.168.1.255 scope global wlan0\n")
    if c.startswith("settings get secure default_input_method"):
        out("com.transsion.keyboard/.IME\n")
    if c.startswith("input keyevent 0"):
        out("")
    out("")
if cmd == "push":
    out(f"{args[1]}: 1 file pushed, 0 skipped.\n")
if cmd == "pull":
    Path(args[2]).write_bytes(b"fake")
    out("1 file pulled\n")
if cmd == "pair":
    if args[2] == "123456":
        out(f"Successfully paired to {args[1]} [guid=adb-12685154BF002762-x]\n")
    out("Failed: Wrong password or connection was dropped.\n", 1)
if cmd == "connect":
    out(f"connected to {args[1]}\n")
if cmd == "disconnect":
    out("disconnected everything\n")
if cmd == "tcpip":
    out("restarting in TCP mode port: 5555\n")
if cmd == "mdns":
    out(os.environ.get("FAKE_MDNS", "List of discovered mdns services\n"))
out("", 0)
