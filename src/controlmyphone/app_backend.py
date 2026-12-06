"""Easy Mode backend: talk to the ControlMyPhone AI Android app over Wi-Fi.

No developer options, no adb. The phone app (an accessibility service) runs a
tiny local web API, announces itself on the Wi-Fi as `_controlmyphone._tcp`, and
only answers computers the user approved with "Allow" on the phone.

AppPhone has the same methods as device.Phone, so every MCP tool works with it.
"""
from __future__ import annotations

import io
import json
import os
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

from .adb import bridge_home
from .device import Phone, PhoneError, Shot
from .ui import Element

SERVICE = "_controlmyphone._tcp.local."
DEFAULT_PORT = 8765


@dataclass
class AppDevice:
    name: str
    host: str
    port: int = DEFAULT_PORT
    token: str = ""
    model: str = ""

    @property
    def address(self) -> str:
        return f"{self.host}:{self.port}"


# ------------------------------------------------------------------ storage
def _store() -> Path:
    return bridge_home() / "app_devices.json"


def saved_devices() -> list[AppDevice]:
    try:
        raw = json.loads(_store().read_text(encoding="utf-8"))
        return [AppDevice(**d) for d in raw]
    except (OSError, ValueError, TypeError):
        return []


def save_device(dev: AppDevice) -> None:
    devices = [d for d in saved_devices() if d.model != dev.model and d.address != dev.address]
    devices.insert(0, dev)
    _store().parent.mkdir(parents=True, exist_ok=True)
    _store().write_text(json.dumps([asdict(d) for d in devices], indent=2), encoding="utf-8")


def forget_devices() -> None:
    try:
        _store().unlink()
    except OSError:
        pass


# ------------------------------------------------------------------- client
class AppClient:
    def __init__(self, dev: AppDevice, timeout: float = 20) -> None:
        self.dev = dev
        self.timeout = timeout

    def _url(self, path: str, query: dict | None = None) -> str:
        q = ("?" + urllib.parse.urlencode(query)) if query else ""
        return f"http://{self.dev.host}:{self.dev.port}{path}{q}"

    def request(self, path: str, body: dict | bytes | None = None, query: dict | None = None,
                timeout: float | None = None, raw: bool = False):
        data = None
        headers = {"X-Token": self.dev.token} if self.dev.token else {}
        if isinstance(body, (bytes, bytearray)):
            data = bytes(body)
            headers["Content-Type"] = "application/octet-stream"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self._url(path, query), data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            payload = self._send(req, timeout or self.timeout)
        except urllib.error.HTTPError as exc:
            try:
                msg = json.loads(exc.read()).get("error", str(exc))
            except ValueError:
                msg = str(exc)
            raise PhoneError(msg) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise PhoneError(f"Can't reach the ControlMyPhone AI app at {self.dev.address} ({exc}). "
                             "Is the phone on the same Wi-Fi and the ControlMyPhone AI switch on?") from exc
        if raw:
            return payload
        result = json.loads(payload or b"{}")
        if isinstance(result, dict) and result.get("error"):
            raise PhoneError(result["error"])
        return result

    @staticmethod
    def _send(req, timeout: float) -> bytes:
        """One quick retry on a dropped Wi-Fi packet; HTTP errors are not retried."""
        for attempt in (1, 2):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - LAN phone
                    return r.read()
            except urllib.error.HTTPError:
                raise
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
                if attempt == 2:
                    raise
                time.sleep(0.6)
        return b""

    def hello(self, timeout: float = 3) -> dict:
        return self.request("/hello", timeout=timeout)


def pair(host: str, port: int = DEFAULT_PORT, name: str | None = None, timeout: float = 100) -> AppDevice:
    """Ask the phone for access. The phone shows "Allow this computer?"; returns once tapped."""
    dev = AppDevice(name=name or "", host=host, port=port)
    client = AppClient(dev)
    hello = client.hello(timeout=5)
    computer = socket.gethostname() or "This computer"
    result = client.request("/pair", {"name": computer}, timeout=timeout)
    dev.token = result["token"]
    dev.model = result.get("model") or hello.get("model", "")
    dev.name = dev.name or f"{hello.get('brand', '')} {dev.model}".strip()
    save_device(dev)
    return dev


# ---------------------------------------------------------------- discovery
def discover(seconds: float = 3.0) -> list[AppDevice]:
    """Find ControlMyPhone AI apps on this Wi-Fi (mDNS / DNS-SD)."""
    try:
        from zeroconf import ServiceBrowser, ServiceListener, Zeroconf
    except ImportError:
        return []
    found: dict[str, AppDevice] = {}
    lock = threading.Lock()

    class Listener(ServiceListener):
        def add_service(self, zc, type_, name):
            info = zc.get_service_info(type_, name, timeout=2000)
            if not info:
                return
            addrs = [a for a in info.parsed_addresses() if ":" not in a] or info.parsed_addresses()
            if not addrs:
                return
            props = {k.decode(): (v.decode() if isinstance(v, bytes) else v)
                     for k, v in (info.properties or {}).items() if k}
            dev = AppDevice(name=name.split("._controlmyphone")[0], host=addrs[0], port=info.port,
                            model=props.get("model", ""))
            with lock:
                found[dev.address] = dev

        update_service = add_service

        def remove_service(self, zc, type_, name):
            pass

    zc = Zeroconf()
    try:
        ServiceBrowser(zc, SERVICE, Listener())
        time.sleep(seconds)
    finally:
        zc.close()
    return list(found.values())


def connect_saved(timeout: float = 3) -> "AppPhone | None":
    """Return an AppPhone for the first saved phone that answers (re-finding it if its IP changed)."""
    devices = saved_devices()
    if not devices:
        return None
    for dev in devices:
        try:
            if AppClient(dev).hello(timeout=timeout).get("paired"):
                return AppPhone(dev)
        except PhoneError:
            continue
    # the phone may have a new IP address: look for it by model name
    for found in discover(3):
        for dev in devices:
            if dev.model and found.model == dev.model:
                dev.host, dev.port = found.host, found.port
                try:
                    if AppClient(dev).hello(timeout=timeout).get("paired"):
                        save_device(dev)
                        return AppPhone(dev)
                except PhoneError:
                    pass
    return None


def lan_ip() -> str:
    """This computer's address on the local network (no traffic is sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# ------------------------------------------------------------------ AppPhone
def _elements_from_nodes(nodes: list[dict], screen: tuple[int, int]) -> list[Element]:
    width, height = screen
    out: list[Element] = []
    seen: set = set()
    for n in nodes:
        b = n.get("b") or [0, 0, 0, 0]
        x1, y1, x2, y2 = (int(v) for v in b)
        if x2 - x1 <= 1 or y2 - y1 <= 1 or x2 <= 0 or y2 <= 0 or x1 >= width or y1 >= height:
            continue
        text, desc = (n.get("text") or "").strip(), (n.get("desc") or "").strip()
        cls = n.get("cls", "")
        flags = []
        if n.get("click"):
            flags.append("click")
        if n.get("scroll"):
            flags.append("scroll")
        if n.get("edit") or "EditText" in cls:
            flags.append("edit")
        if "checked" in n:
            flags.append("checked" if n["checked"] else "unchecked")
        if n.get("focused"):
            flags.append("focused")
        if n.get("enabled") is False:
            flags.append("disabled")
        if n.get("password"):
            flags.append("password")
        if not (text or desc or flags):
            continue
        key = (text, desc, (x1, y1, x2, y2))
        if key in seen:
            continue
        seen.add(key)
        out.append(Element(len(out) + 1, cls, text, desc, n.get("id", ""), n.get("pkg", ""),
                           (x1, y1, x2, y2), flags))
    return out


class AppPhone(Phone):
    """Same interface as device.Phone, but speaks to the Easy Mode app."""

    mode = "app"

    def __init__(self, dev: AppDevice, max_image_side: int = 1280) -> None:
        super().__init__(adb=None, max_image_side=max_image_side)  # type: ignore[arg-type]
        self.dev = dev
        self.client = AppClient(dev)
        self._info: dict | None = None

    # device
    def select(self, serial: str | None) -> str:
        return self.dev.address

    def ensure(self) -> None:
        if not self.client.hello().get("paired"):
            raise PhoneError("This computer is no longer allowed on the phone. Connect again from ControlMyPhone AI setup.")

    def info(self) -> dict:
        i = self.client.request("/info")
        self._info = i
        self._screen = (int(i["width"]), int(i["height"]))
        return {"brand": i.get("brand", ""), "model": i.get("model", ""), "android": i.get("android", ""),
                "sdk": str(i.get("sdk", "")), "screen": f"{i['width']}x{i['height']}",
                "battery": f"{i.get('battery', '?')}%", "connection": f"Easy Mode app @ {self.dev.address}"}

    def screen_size(self) -> tuple[int, int]:
        if not self._screen:
            self.info()
        return self._screen  # type: ignore[return-value]

    # screen
    def screenshot(self, max_side: int | None = None) -> Shot:
        sw, sh = self.screen_size()
        limit = max_side or self.max_image_side
        data = self.client.request("/screenshot", query={"max": limit}, raw=True, timeout=30)
        try:
            from PIL import Image as PILImage
            w, h = PILImage.open(io.BytesIO(data)).size
        except Exception:  # noqa: BLE001 - fall back to computed size
            scale = min(1.0, limit / max(sw, sh))
            w, h = round(sw * scale), round(sh * scale)
        self.scale = w / sw if sw else 1.0
        return Shot(data, "jpeg", w, h, sw, sh, self.scale)

    def elements(self) -> list[Element]:
        data = self.client.request("/ui", timeout=25)
        self.last_elements = _elements_from_nodes(data.get("elements", []), self.screen_size())
        return self.last_elements

    def current_app(self) -> str:
        return self.client.request("/current").get("package", "unknown")

    # input
    def _tap_device(self, x: int, y: int) -> None:
        self.client.request("/tap", {"x": int(x), "y": int(y)})

    def tap(self, x: float, y: float) -> tuple[int, int]:
        dx, dy = self.to_device(x, y)
        self._tap_device(dx, dy)
        return dx, dy

    def tap_element(self, index: int) -> Element:
        e = self.element(index)
        self._tap_device(*e.center)
        return e

    def tap_text(self, query: str, occurrence: int = 1) -> Element:
        matches = self.find(query)
        if not matches:
            raise PhoneError(f"Nothing on screen matches '{query}'.")
        clickable = [e for e in matches if "click" in e.flags] or matches
        if occurrence < 1 or occurrence > len(clickable):
            raise PhoneError(f"Only {len(clickable)} match(es) for '{query}'.")
        e = clickable[occurrence - 1]
        self._tap_device(*e.center)
        return e

    def long_press(self, x: float, y: float, ms: int = 800) -> None:
        dx, dy = self.to_device(x, y)
        self.client.request("/longpress", {"x": dx, "y": dy, "ms": int(ms)})

    def swipe(self, x1: float, y1: float, x2: float, y2: float, ms: int = 300) -> None:
        a, b = self.to_device(x1, y1), self.to_device(x2, y2)
        self.client.request("/swipe", {"x1": a[0], "y1": a[1], "x2": b[0], "y2": b[1], "ms": int(ms)})

    def scroll(self, direction: str, amount: float = 0.6) -> None:
        w, h = self.screen_size()
        amount = min(max(amount, 0.1), 0.9)
        cx, cy, dy, dx = w // 2, h // 2, int(h * amount / 2), int(w * amount / 2)
        pts = {"down": (cx, cy + dy, cx, cy - dy), "up": (cx, cy - dy, cx, cy + dy),
               "right": (cx + dx, cy, cx - dx, cy), "left": (cx - dx, cy, cx + dx, cy)}.get(direction.lower())
        if not pts:
            raise PhoneError("direction must be up, down, left or right")
        self.client.request("/swipe", {"x1": pts[0], "y1": pts[1], "x2": pts[2], "y2": pts[3], "ms": 350})

    def type_text(self, text: str, submit: bool = False) -> str:
        if text:
            self.client.request("/type", {"text": text, "submit": submit})
        return "Easy Mode app"

    def clear_field(self, max_chars: int = 200) -> None:
        self.client.request("/clear", {})

    def key(self, name: str | int) -> int:
        key = str(name).lower().strip().removeprefix("keycode_")
        if key in ("wakeup", "wake"):
            return 0  # the screen must already be on for Easy Mode
        aliases = {"app_switch": "recents", "66": "enter", "67": "delete", "4": "back", "3": "home"}
        self.client.request("/key", {"key": aliases.get(key, key)})
        return 0

    def wake(self) -> None:
        pass

    # apps
    def packages(self, query: str = "", third_party: bool = True) -> list[str]:
        apps = self.client.request("/apps").get("apps", [])
        rows = sorted(f"{a['package']}  ({a['label']})" for a in apps)
        if query:
            q = query.lower().replace(" ", "")
            rows = [r for r in rows if q in r.lower().replace(" ", "")]
        return rows

    def launch(self, app: str) -> str:
        return self.client.request("/open_app", {"app": app}).get("package", app)

    def stop(self, app: str) -> str:
        raise PhoneError("Closing apps isn't possible in Easy Mode - use press_key('home') or press_key('recents').")

    def open_url(self, url: str) -> None:
        self.client.request("/open_url", {"url": url})

    # files
    def push(self, local_path: str, remote_dir: str = "", to_gallery: bool = False) -> str:
        src = Path(local_path).expanduser()
        if not src.is_file():
            raise PhoneError(f"File not found on this computer: {src}")
        res = self.client.request("/upload", src.read_bytes(), query={"name": src.name}, timeout=300)
        return res.get("path", src.name)

    def pull(self, remote_path: str, local_dir: str) -> str:
        raise PhoneError("Copying files from the phone needs the developer (adb) connection.")

    def list_dir(self, remote_dir: str = "/sdcard") -> str:
        raise PhoneError("Browsing phone folders needs the developer (adb) connection.")

    def latest_photos(self, count: int = 10) -> list[str]:
        raise PhoneError("Listing phone photos needs the developer (adb) connection.")


def preferred_mode() -> str:
    return os.environ.get("CONTROLMYPHONE_MODE", "auto").strip().lower()


NO_PHONE = ("No phone connected. Easiest: run ControlMyPhone AI setup and use Easy Mode (install the ControlMyPhone AI "
            "app on the phone, switch it on, click Connect). Or plug in a USB cable with USB debugging on, "
            "or pair over Wi-Fi (wifi_pair_qr).")


def pick(adb_phone: Phone | None, cached_app: "AppPhone | None" = None) -> Phone:
    """Choose a working connection: developer (adb) first, then the Easy Mode app.
    CONTROLMYPHONE_MODE=adb or =app forces one of them."""
    mode = preferred_mode()
    error: Exception | None = None
    if mode != "app" and adb_phone is not None:
        try:
            adb_phone.ensure()
            return adb_phone
        except Exception as exc:  # noqa: BLE001 - fall back to the app
            error = exc
    if mode != "adb":
        stale = cached_app is not None and any(
            d.address == cached_app.dev.address and d.token != cached_app.dev.token for d in saved_devices())
        if cached_app is not None and not stale:
            try:
                cached_app.ensure()
                return cached_app
            except PhoneError:
                pass
        app = connect_saved()
        if app is not None:
            return app
    if error and saved_devices() == [] and "No phone connected" not in str(error) and mode == "adb":
        raise error
    raise PhoneError(NO_PHONE if not error or "No phone connected" in str(error) else f"{error}\n{NO_PHONE}")
