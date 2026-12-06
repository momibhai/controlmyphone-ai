"""A pretend ControlMyPhone AI Android app (same HTTP API as BridgeService.java)."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

FIX = Path(__file__).parent / "fixtures"


class FakeApp:
    def __init__(self, allow: bool = True) -> None:
        self.allow = allow
        self.tokens: set[str] = set()
        self.calls: list[tuple[str, dict]] = []
        self.typed = ""
        self.uploads: dict[str, bytes] = {}
        app = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body, ctype="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def _handle(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n) if n else b""
                try:
                    body = json.loads(raw) if raw and self.headers.get("Content-Type") == "application/json" else {}
                except ValueError:
                    body = {}
                p = u.path
                app.calls.append((p, body))
                authed = self.headers.get("X-Token") in app.tokens
                if p == "/hello":
                    return self._send(200, {"app": "controlmyphone", "model": "TECNO KL5", "brand": "TECNO",
                                            "paired": authed})
                if p == "/pair":
                    if not app.allow:
                        return self._send(403, {"error": "Not allowed on the phone"})
                    app.tokens.add("tok123")
                    return self._send(200, {"token": "tok123", "model": "TECNO KL5"})
                if not authed:
                    return self._send(401, {"error": "Not paired"})
                if p == "/info":
                    return self._send(200, {"brand": "TECNO", "model": "TECNO KL5", "android": "14", "sdk": 34,
                                            "width": 720, "height": 1600, "battery": 71})
                if p == "/ui":
                    return self._send(200, {"package": "com.google.android.apps.maps", "elements": [
                        {"text": "Directions", "desc": "", "id": "maps:id/dir", "cls": "android.widget.Button",
                         "pkg": "com.google.android.apps.maps", "b": [30, 500, 250, 580], "click": True},
                        {"text": "", "desc": "Search here", "id": "maps:id/search", "cls": "android.widget.EditText",
                         "b": [20, 60, 700, 140], "click": True, "edit": True, "focused": True},
                        {"text": "", "desc": "", "cls": "android.view.View", "b": [0, 0, 0, 0]},
                    ]})
                if p == "/screenshot":
                    from PIL import Image
                    import io
                    m = int(q.get("max", 1280))
                    s = min(1.0, m / 1600)
                    buf = io.BytesIO()
                    Image.new("RGB", (round(720 * s), round(1600 * s)), (20, 20, 20)).save(buf, "JPEG")
                    return self._send(200, buf.getvalue(), "image/jpeg")
                if p == "/type":
                    app.typed += body.get("text", "")
                    return self._send(200, {"ok": True})
                if p == "/upload":
                    app.uploads[q.get("name", "")] = raw
                    return self._send(200, {"ok": True, "path": "Pictures/ControlMyPhone/" + q.get("name", "")})
                if p == "/open_app":
                    return self._send(200, {"ok": True, "package": "com.whatsapp"})
                if p == "/current":
                    return self._send(200, {"package": "com.google.android.apps.maps"})
                if p == "/apps":
                    return self._send(200, {"apps": [{"package": "com.whatsapp", "label": "WhatsApp"}]})
                if p in ("/tap", "/swipe", "/longpress", "/key", "/clear", "/open_url"):
                    return self._send(200, {"ok": True})
                return self._send(404, {"error": "unknown"})

            do_GET = _handle
            do_POST = _handle

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
