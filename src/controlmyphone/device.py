"""High-level phone actions built on top of adb.

Coordinates: every method that takes x/y works in *screenshot pixels* - the
same pixels the AI saw in the most recent screenshot (which may be scaled down
to save tokens). The Phone object remembers that scale and converts back to
real screen pixels before touching the device. Before any screenshot is taken
the scale is 1.0, i.e. real pixels.
"""
from __future__ import annotations

import base64
import io
import os
import posixpath
import re
import shlex
import time
from dataclasses import dataclass
from pathlib import Path

from .adb import Adb, AdbError
from .ui import Element, parse_elements, render

KEYCODES = {
    "home": 3, "back": 4, "call": 5, "endcall": 6, "up": 19, "down": 20, "left": 21,
    "right": 22, "center": 23, "dpad_center": 23, "volume_up": 24, "volume_down": 25,
    "power": 26, "camera": 27, "clear": 28, "tab": 61, "space": 62, "enter": 66,
    "delete": 67, "backspace": 67, "menu": 82, "search": 84, "play_pause": 85,
    "next": 87, "previous": 88, "page_up": 92, "page_down": 93, "escape": 111,
    "forward_delete": 112, "move_home": 122, "move_end": 123, "mute": 164,
    "recents": 187, "app_switch": 187, "brightness_down": 220, "brightness_up": 221,
    "wakeup": 224, "sleep": 223, "screenshot": 120,
}

ADB_KEYBOARD_IME = "com.android.adbkeyboard/.AdbIME"


class PhoneError(RuntimeError):
    pass


@dataclass
class Shot:
    data: bytes
    format: str         # "jpeg" or "png"
    width: int          # width of the returned image
    height: int
    screen_width: int   # real screen size
    screen_height: int
    scale: float        # image px / screen px


def _escape_input_text(chunk: str) -> str:
    """`input text` turns %s into a space; everything else is protected by
    shlex.quote when the command is sent to the device shell."""
    return chunk.replace(" ", "%s")


class Phone:
    def __init__(self, adb: Adb, max_image_side: int = 1280) -> None:
        self.adb = adb
        self.max_image_side = max_image_side
        self.scale = 1.0
        self.last_elements: list[Element] = []
        self._screen: tuple[int, int] | None = None

    # ------------------------------------------------------------------ device
    def select(self, serial: str | None) -> str:
        """Pin to a device. With no serial, auto-pick the only online device."""
        devices = self.adb.devices()
        online = self._dedupe([d for d in devices if d.online])
        if serial:
            match = [d for d in devices if d.serial == serial]
            if not match:
                raise PhoneError(f"Device '{serial}' not found. Connected: "
                                 + (", ".join(d.serial for d in devices) or "none"))
            if not match[0].online:
                raise PhoneError(match[0].describe())
            chosen = serial
        elif len(online) == 1:
            chosen = online[0].serial
        elif not online:
            if devices:
                raise PhoneError("No usable phone. " + "; ".join(d.describe() for d in devices))
            raise PhoneError(
                "No phone connected. Plug in the USB cable with USB debugging on, "
                "or pair over Wi-Fi (wifi_pair_qr / wifi_pair_code / wifi_connect).")
        else:
            raise PhoneError("Several phones are connected - call select_device with one of: "
                             + ", ".join(d.serial for d in online))
        if chosen != self.adb.serial:
            self.adb.serial = chosen
            self._screen = None
            self.scale = 1.0
            self.last_elements = []
        return chosen

    def _dedupe(self, online: list) -> list:
        """Over Wi-Fi the same phone often appears twice (IP:port and an mDNS
        name). Keep one entry per physical phone, preferring IP:port."""
        if len(online) < 2:
            return online
        by_phone: dict[str, object] = {}
        for d in sorted(online, key=lambda d: ("._adb-tls-connect." in d.serial, d.serial)):
            try:
                # `adb get-serialno` returns the connection name over Wi-Fi, so ask the phone itself
                hw = self.adb.text(["-s", d.serial, "shell", "getprop ro.serialno"], use_serial=False,
                                   timeout=10).strip() or d.serial
            except AdbError:
                hw = d.serial
            by_phone.setdefault(hw, d)
        return list(by_phone.values())

    def ensure(self) -> None:
        """Make sure a device is selected and still online."""
        if self.adb.serial:
            for d in self.adb.devices():
                if d.serial == self.adb.serial and d.online:
                    return
            self.adb.serial = None
        self.select(None)

    def screen_size(self) -> tuple[int, int]:
        if self._screen:
            return self._screen
        out = self.adb.shell("wm size")
        sizes = re.findall(r"(\d+)x(\d+)", out)
        if not sizes:
            raise PhoneError(f"Could not read screen size: {out.strip()}")
        w, h = (int(v) for v in sizes[-1])  # last = override size if set
        # account for landscape rotation
        rot = self.adb.shell("dumpsys input | grep -m1 -i 'SurfaceOrientation'", check=False)
        m = re.search(r"SurfaceOrientation:\s*(\d)", rot)
        if m and m.group(1) in ("1", "3"):
            w, h = max(w, h), min(w, h)
        else:
            w, h = min(w, h), max(w, h)
        self._screen = (w, h)
        return self._screen

    def info(self) -> dict:
        props = {
            "brand": "ro.product.brand", "model": "ro.product.model",
            "android": "ro.build.version.release", "sdk": "ro.build.version.sdk",
        }
        result = {k: self.adb.shell(f"getprop {v}").strip() for k, v in props.items()}
        w, h = self.screen_size()
        result["screen"] = f"{w}x{h}"
        battery = self.adb.shell("dumpsys battery", check=False)
        m = re.search(r"level:\s*(\d+)", battery)
        if m:
            result["battery"] = m.group(1) + "%"
        result["serial"] = self.adb.serial or ""
        return result

    # ------------------------------------------------------------------ screen
    def screenshot(self, max_side: int | None = None) -> Shot:
        self._screen = None  # re-read on each screenshot in case of rotation
        png = self.adb.exec_out("screencap -p", timeout=20)
        if not png.startswith(b"\x89PNG"):
            # some old devices mangle line endings over `adb shell`
            png = png.replace(b"\r\n", b"\n")
        if not png.startswith(b"\x89PNG"):
            raise PhoneError("Screenshot failed (secure screen like a banking app, or the screen is off).")
        limit = max_side or self.max_image_side
        try:
            from PIL import Image as PILImage
        except ImportError:  # pragma: no cover - Pillow is a dependency
            PILImage = None
        if PILImage is None:
            w, h = self.screen_size()
            self.scale = 1.0
            return Shot(png, "png", w, h, w, h, 1.0)
        img = PILImage.open(io.BytesIO(png))
        sw, sh = img.size
        self._screen = (sw, sh)
        scale = min(1.0, limit / max(sw, sh)) if limit else 1.0
        if scale < 1.0:
            img = img.resize((max(1, round(sw * scale)), max(1, round(sh * scale))))
        buf = io.BytesIO()
        img.convert("RGB").save(buf, format="JPEG", quality=80, optimize=True)
        self.scale = scale
        return Shot(buf.getvalue(), "jpeg", img.size[0], img.size[1], sw, sh, scale)

    def to_device(self, x: float, y: float) -> tuple[int, int]:
        """Convert screenshot-space coordinates to real screen pixels."""
        return round(x / self.scale), round(y / self.scale)

    def to_image(self, x: int, y: int) -> tuple[int, int]:
        return round(x * self.scale), round(y * self.scale)

    def ui_dump(self) -> str:
        remote = "/sdcard/controlmyphone_ui.xml"
        out = self.adb.shell(f"uiautomator dump --compressed {remote}", check=False, timeout=25)
        if "ERROR" in out or "dumped" not in out.lower():
            out = self.adb.shell(f"uiautomator dump {remote}", check=False, timeout=25)
        xml = self.adb.exec_out(f"cat {remote}", timeout=15).decode("utf-8", "replace")
        if "<hierarchy" not in xml:
            raise PhoneError("Could not read the screen layout (" + out.strip()[:200]
                             + "). The app may block it - use screenshot instead.")
        return xml

    def elements(self) -> list[Element]:
        xml = self.ui_dump()
        size = self.screen_size()
        self.last_elements = parse_elements(xml, size)
        return self.last_elements

    def describe_elements(self, elements: list[Element] | None = None, limit: int = 150) -> str:
        elements = self.last_elements if elements is None else elements
        if self.scale != 1.0:
            # show centers in screenshot space so they line up with what the AI saw
            shown = []
            for e in elements:
                cx, cy = self.to_image(*e.center)
                shown.append(e.line().replace(f"({e.center[0]},{e.center[1]})", f"({cx},{cy})"))
            text = "\n".join(shown[:limit])
            if len(shown) > limit:
                text += f"\n... {len(shown) - limit} more elements"
            return text or render([])
        return render(elements, limit)

    def element(self, index: int) -> Element:
        if not self.last_elements:
            self.elements()
        for e in self.last_elements:
            if e.index == index:
                return e
        raise PhoneError(f"No element [{index}] - call get_ui_elements again, the screen may have changed.")

    def find(self, query: str) -> list[Element]:
        return [e for e in self.elements() if e.matches(query)]

    # ------------------------------------------------------------------- input
    def tap(self, x: float, y: float) -> tuple[int, int]:
        dx, dy = self.to_device(x, y)
        self.adb.shell(f"input tap {dx} {dy}")
        return dx, dy

    def tap_element(self, index: int) -> Element:
        e = self.element(index)
        cx, cy = e.center
        self.adb.shell(f"input tap {cx} {cy}")
        return e

    def tap_text(self, query: str, occurrence: int = 1) -> Element:
        matches = self.find(query)
        if not matches:
            raise PhoneError(f"Nothing on screen matches '{query}'.")
        clickable = [e for e in matches if "click" in e.flags] or matches
        if occurrence < 1 or occurrence > len(clickable):
            raise PhoneError(f"Only {len(clickable)} match(es) for '{query}'.")
        e = clickable[occurrence - 1]
        cx, cy = e.center
        self.adb.shell(f"input tap {cx} {cy}")
        return e

    def long_press(self, x: float, y: float, ms: int = 800) -> None:
        dx, dy = self.to_device(x, y)
        self.adb.shell(f"input swipe {dx} {dy} {dx} {dy} {int(ms)}")

    def swipe(self, x1: float, y1: float, x2: float, y2: float, ms: int = 300) -> None:
        a = self.to_device(x1, y1)
        b = self.to_device(x2, y2)
        self.adb.shell(f"input swipe {a[0]} {a[1]} {b[0]} {b[1]} {int(ms)}")

    def scroll(self, direction: str, amount: float = 0.6) -> None:
        """Scroll content. direction = up/down/left/right (direction the content moves into view)."""
        w, h = self.screen_size()
        amount = min(max(amount, 0.1), 0.9)
        cx, cy = w // 2, h // 2
        dy = int(h * amount / 2)
        dx = int(w * amount / 2)
        d = direction.lower()
        if d == "down":      # see content further down -> finger moves up
            pts = (cx, cy + dy, cx, cy - dy)
        elif d == "up":
            pts = (cx, cy - dy, cx, cy + dy)
        elif d == "right":
            pts = (cx + dx, cy, cx - dx, cy)
        elif d == "left":
            pts = (cx - dx, cy, cx + dx, cy)
        else:
            raise PhoneError("direction must be up, down, left or right")
        self.adb.shell("input swipe {} {} {} {} 350".format(*pts))

    def _ime(self) -> str:
        return self.adb.shell("settings get secure default_input_method", check=False).strip()

    def has_adb_keyboard(self) -> bool:
        out = self.adb.shell("pm list packages com.android.adbkeyboard", check=False)
        return "com.android.adbkeyboard" in out

    def type_text(self, text: str, submit: bool = False) -> str:
        """Type into the focused field. ASCII uses `input text`; other scripts
        (Urdu, Arabic, emoji...) need the free ADBKeyBoard app."""
        if not text:
            return "nothing to type"
        method = "input"
        if text.isascii():
            lines = text.split("\n")
            for i, line in enumerate(lines):
                for start in range(0, len(line), 80):
                    chunk = _escape_input_text(line[start:start + 80])
                    if chunk:
                        self.adb.shell(f"input text {shlex.quote(chunk)}")
                if i < len(lines) - 1:
                    self.key("enter")
        else:
            if not self.has_adb_keyboard():
                raise PhoneError(
                    "This text has non-English characters. Android's built-in input only types "
                    "English letters. Install the free ADBKeyBoard app (github.com/senzhk/ADBKeyBoard), "
                    "or use controlmyphone's install_adb_keyboard tool, then try again.")
            previous = self._ime()
            if previous != ADB_KEYBOARD_IME:
                self.adb.shell(f"ime enable {ADB_KEYBOARD_IME}", check=False)
                self.adb.shell(f"ime set {ADB_KEYBOARD_IME}", check=False)
                time.sleep(0.4)
            b64 = base64.b64encode(text.encode("utf-8")).decode()
            self.adb.shell(f"am broadcast -a ADB_INPUT_B64 --es msg {b64}")
            if previous and previous != ADB_KEYBOARD_IME:
                time.sleep(0.3)
                self.adb.shell(f"ime set {shlex.quote(previous)}", check=False)
            method = "ADBKeyBoard"
        if submit:
            self.key("enter")
        return method

    def clear_field(self, max_chars: int = 200) -> None:
        self.key("move_end")
        self.adb.shell("input keyevent " + " ".join(["67"] * max(1, min(max_chars, 500))))

    def key(self, name: str | int) -> int:
        if isinstance(name, int) or str(name).isdigit():
            code = int(name)
        else:
            key = str(name).lower().strip().removeprefix("keycode_")
            if key in ("notifications", "notification"):
                self.adb.shell("cmd statusbar expand-notifications", check=False)
                return -1
            if key in ("quick_settings", "quicksettings"):
                self.adb.shell("cmd statusbar expand-settings", check=False)
                return -1
            if key not in KEYCODES:
                raise PhoneError(f"Unknown key '{name}'. Use one of: {', '.join(sorted(KEYCODES))}, "
                                 "notifications, quick_settings, or a number.")
            code = KEYCODES[key]
        self.adb.shell(f"input keyevent {code}")
        return code

    def wake(self) -> None:
        self.adb.shell("input keyevent 224")

    # -------------------------------------------------------------------- apps
    def packages(self, query: str = "", third_party: bool = True) -> list[str]:
        flag = "-3" if third_party else ""
        out = self.adb.shell(f"pm list packages {flag}".strip())
        pkgs = sorted(line.split(":", 1)[1].strip() for line in out.splitlines() if ":" in line)
        if query:
            q = query.lower().replace(" ", "")
            pkgs = [p for p in pkgs if q in p.lower()]
        return pkgs

    def resolve_package(self, app: str) -> str:
        app = app.strip()
        known = KNOWN_APPS.get(app.lower().replace(" ", ""))
        all_pkgs = self.packages(third_party=False)
        if known and known in all_pkgs:
            return known
        if app in all_pkgs:
            return app
        q = app.lower().replace(" ", "")
        matches = [p for p in all_pkgs if q in p.lower()]
        if len(matches) == 1:
            return matches[0]
        if not matches:
            raise PhoneError(f"No installed app matches '{app}'. Use list_apps to see package names.")
        # prefer the shortest / most "main" looking package
        matches.sort(key=len)
        return matches[0]

    def launch(self, app: str) -> str:
        pkg = self.resolve_package(app)
        out = self.adb.shell(f"monkey -p {shlex.quote(pkg)} -c android.intent.category.LAUNCHER 1",
                             check=False)
        if "No activities found" in out or "monkey aborted" in out.lower():
            raise PhoneError(f"{pkg} has no launchable screen.")
        return pkg

    def stop(self, app: str) -> str:
        pkg = self.resolve_package(app)
        self.adb.shell(f"am force-stop {shlex.quote(pkg)}")
        return pkg

    def open_url(self, url: str) -> None:
        self.adb.shell(f"am start -a android.intent.action.VIEW -d {shlex.quote(url)}")

    def current_app(self) -> str:
        out = self.adb.shell("dumpsys window", check=False)
        for pattern in (r"mCurrentFocus=Window\{[^ ]+ [^ ]+ ([^/ }]+)(?:/([^ }]+))?",
                        r"mFocusedApp=.*? ([a-zA-Z0-9_.]+)/([^ }]+)"):
            m = re.search(pattern, out)
            if m:
                return m.group(1) + ("/" + m.group(2) if m.group(2) else "")
        return "unknown"

    # ------------------------------------------------------------------- files
    def push(self, local_path: str, remote_dir: str = "/sdcard/Download",
             to_gallery: bool = False) -> str:
        src = Path(local_path).expanduser()
        if not src.is_file():
            raise PhoneError(f"File not found on this computer: {src}")
        if to_gallery:
            remote_dir = "/sdcard/Pictures/ControlMyPhone"
        self.adb.shell(f"mkdir -p {shlex.quote(remote_dir)}", check=False)
        remote = posixpath.join(remote_dir, src.name)
        self.adb.text(["push", str(src), remote], timeout=300)
        # ask Android to index the file so it shows in Gallery / file pickers
        self.adb.shell("am broadcast -a android.intent.action.MEDIA_SCANNER_SCAN_FILE "
                       f"-d {shlex.quote('file://' + remote)}", check=False)
        self.adb.shell(f"content call --method scan_file --uri content://media/external/file "
                       f"--arg {shlex.quote(remote)}", check=False)
        return remote

    def pull(self, remote_path: str, local_dir: str) -> str:
        dest_dir = Path(local_dir).expanduser()
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / posixpath.basename(remote_path.rstrip("/"))
        self.adb.text(["pull", remote_path, str(dest)], timeout=300)
        return str(dest)

    def list_dir(self, remote_dir: str = "/sdcard") -> str:
        return self.adb.shell(f"ls -la {shlex.quote(remote_dir)}")

    def latest_photos(self, count: int = 10) -> list[str]:
        out = self.adb.shell(
            "ls -t /sdcard/DCIM/Camera /sdcard/Pictures/* /sdcard/Download "
            "/sdcard/Android/media/com.whatsapp/WhatsApp/Media/WhatsApp\\ Images 2>/dev/null "
            "| head -n 200", check=False)
        files, folder = [], ""
        for line in out.splitlines():
            line = line.strip()
            if line.endswith(":"):
                folder = line[:-1]
            elif line.lower().endswith((".jpg", ".jpeg", ".png", ".webp", ".heic")):
                files.append(posixpath.join(folder, line) if folder else line)
        return files[:count]


KNOWN_APPS = {
    "whatsapp": "com.whatsapp", "whatsappbusiness": "com.whatsapp.w4b",
    "chrome": "com.android.chrome", "maps": "com.google.android.apps.maps",
    "googlemaps": "com.google.android.apps.maps", "youtube": "com.google.android.youtube",
    "gmail": "com.google.android.gm", "camera": "com.android.camera",
    "settings": "com.android.settings", "playstore": "com.android.vending",
    "facebook": "com.facebook.katana", "messenger": "com.facebook.orca",
    "instagram": "com.instagram.android", "tiktok": "com.zhiliaoapp.musically",
    "telegram": "org.telegram.messenger", "photos": "com.google.android.apps.photos",
    "calculator": "com.android.calculator2", "phone": "com.android.dialer",
    "dialer": "com.google.android.dialer", "contacts": "com.android.contacts",
    "messages": "com.google.android.apps.messaging", "linkedin": "com.linkedin.android",
    "x": "com.twitter.android", "twitter": "com.twitter.android",
    "snapchat": "com.snapchat.android", "spotify": "com.spotify.music",
    "claude": "com.anthropic.claude",
}


def env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on")


__all__ = ["Phone", "PhoneError", "Shot", "KEYCODES", "AdbError", "env_flag"]
