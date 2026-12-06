"""`controlmyphone setup`: a friendly setup page in the browser.

Runs a tiny web server on 127.0.0.1 only, with a random secret in the URL so
other websites cannot talk to it. Everything happens on this computer.
"""
from __future__ import annotations

import base64
import json
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import os
from pathlib import Path

from . import __version__, app_backend, installer, wireless
from .adb import Adb, AdbError, find_adb
from .device import Phone, PhoneError

APK = Path(__file__).resolve().parent / "assets" / "ControlMyPhone.apk"
APK_URL = os.environ.get("CONTROLMYPHONE_APK_URL", "")
_lan: dict = {"url": ""}

TOKEN = secrets.token_urlsafe(16)
_qr: dict = {"status": "idle"}
_lock = threading.Lock()


def _adb() -> Adb | None:
    try:
        return Adb(find_adb())
    except AdbError:
        return None


def status() -> dict:
    adb = _adb()
    devices = []
    if adb:
        try:
            devices = [{"serial": d.serial, "state": d.state, "model": d.model,
                        "transport": d.transport, "text": d.describe(), "online": d.online}
                       for d in adb.devices()]
        except AdbError:
            pass
    apps = []
    for dev in app_backend.saved_devices():
        try:
            ok = bool(app_backend.AppClient(dev).hello(timeout=1.5).get("paired"))
        except PhoneError:
            ok = False
        apps.append({"name": dev.name or dev.model, "address": dev.address, "online": ok})
    return {
        "version": __version__,
        "adb": adb.path if adb else None,
        "devices": devices,
        "apps": apps,
        "apk_url": _lan["url"] or APK_URL,
        "connected": any(d["online"] for d in devices) or any(a["online"] for a in apps),
        "qr": {k: v for k, v in _qr.items() if k in ("status", "result")},
        "desktop": installer.is_in_claude_desktop(),
        "claude_code": installer.claude_code_available(),
        "config": installer.server_command(),
    }


def _qr_worker(name: str, password: str) -> None:
    adb = _adb()
    try:
        if not adb:
            raise AdbError("adb missing")
        result = wireless.wait_for_qr_pair(adb, name, password, timeout=180)
        _qr.update(status="connected", result=result)
    except Exception as exc:  # noqa: BLE001
        _qr.update(status="failed", result=str(exc))


def start_qr() -> dict:
    name, password, payload = wireless.make_qr_payload()
    with _lock:
        _qr.clear()
        _qr.update(status="waiting", result="")
    threading.Thread(target=_qr_worker, args=(name, password), daemon=True).start()
    return {"png": base64.b64encode(wireless.qr_png(payload)).decode()}


def pair_code(body: dict) -> dict:
    adb = _adb()
    if not adb:
        raise AdbError("adb missing")
    out = wireless.pair(adb, body.get("pair", ""), body.get("code", ""))
    if body.get("connect"):
        out += "\n" + wireless.connect(adb, body["connect"])
    return {"message": out}


def test_phone() -> dict:
    adb_phone = None
    try:
        adb_phone = Phone(Adb(find_adb()), max_image_side=640)
    except AdbError:
        pass
    p = app_backend.pick(adb_phone)
    p.max_image_side = 640
    p.key("wakeup")
    shot = p.screenshot()
    info = p.info()
    return {"image": base64.b64encode(shot.data).decode(), "format": shot.format,
            "message": f"{info.get('brand', '')} {info.get('model', '')}, Android {info.get('android', '')}, "
                       f"battery {info.get('battery', '?')}"}


def app_scan() -> dict:
    found = app_backend.discover(4)
    return {"phones": [{"name": d.name, "host": d.host, "port": d.port, "model": d.model} for d in found],
            "message": f"Found {len(found)} phone(s)" if found else
            "No phone found. Is the ControlMyPhone AI app switched on and on the same Wi-Fi? "
            "You can also type the address shown in the app."}


def app_pair(body: dict) -> dict:
    addr = (body.get("address") or "").strip()
    host, port = body.get("host"), int(body.get("port") or app_backend.DEFAULT_PORT)
    if addr:
        host, _, p = addr.partition(":")
        port = int(p) if p.isdigit() else app_backend.DEFAULT_PORT
    if not host:
        raise PhoneError("Type the phone address shown in the ControlMyPhone AI app, e.g. 192.168.1.20:8765")
    dev = app_backend.pair(host, port)
    return {"message": f"Connected to {dev.name}! You can close this page."}


ACTIONS = {
    "app-scan": lambda body: app_scan(),
    "app-pair": app_pair,
    "app-forget": lambda body: (app_backend.forget_devices(), {"message": "Forgot all Easy Mode phones"})[1],
    "download-adb": lambda body: {"message": "adb ready: " + installer.download_adb()},
    "qr": lambda body: start_qr(),
    "pair-code": pair_code,
    "usb-to-wifi": lambda body: {"message": wireless.usb_to_wifi(_selected_adb())},
    "add-desktop": lambda body: {"message": installer.add_to_claude_desktop()},
    "add-claude-code": lambda body: {"message": installer.add_to_claude_code()},
    "add-cursor": lambda body: {"message": installer.add_to_cursor()},
    "test": lambda body: test_phone(),
}


def _selected_adb() -> Adb:
    p = Phone(Adb(find_adb()))
    p.select(None)
    return p.adb


class Handler(BaseHTTPRequestHandler):
    server_version = "ControlMyPhoneSetup"

    def log_message(self, *args) -> None:  # keep the console quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _json(self, code: int, data: dict) -> None:
        self._send(code, json.dumps(data).encode(), "application/json")

    def _authorised(self) -> bool:
        q = parse_qs(urlparse(self.path).query)
        return q.get("t", [""])[0] == TOKEN or self.headers.get("X-Token") == TOKEN

    def do_GET(self) -> None:  # noqa: N802
        if not self._authorised():
            self._send(403, b"Open the link printed by controlmyphone setup.", "text/plain")
            return
        path = urlparse(self.path).path
        if path == "/":
            self._send(200, PAGE.replace("__TOKEN__", TOKEN).encode(), "text/html; charset=utf-8")
        elif path == "/api/status":
            self._json(200, status())
        elif path == "/api/apk-qr":
            url = _lan["url"] or APK_URL
            if not url:
                self._json(200, {"error": "The phone app is not included in this build."})
            else:
                self._json(200, {"png": base64.b64encode(wireless.qr_png(url)).decode(), "url": url})
        else:
            self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:  # noqa: N802
        if not self._authorised():
            self._json(403, {"error": "forbidden"})
            return
        name = urlparse(self.path).path.removeprefix("/api/")
        length = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(length) or b"{}")
        except ValueError:
            body = {}
        action = ACTIONS.get(name)
        if not action:
            self._json(404, {"error": "unknown action"})
            return
        try:
            self._json(200, action(body))
        except (AdbError, PhoneError, RuntimeError, OSError) as exc:
            self._json(200, {"error": str(exc)})


PHONE_PAGE = """<!doctype html><html><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>ControlMyPhone AI</title>
<style>body{font:18px/1.5 system-ui,sans-serif;margin:0;padding:24px;background:#f6f7fb;color:#1d2433}
a.b{display:block;text-align:center;background:#3b5bdb;color:#fff;padding:18px;border-radius:16px;
font-weight:700;text-decoration:none;font-size:21px;margin:18px 0}li{margin:10px 0}.m{color:#667085;font-size:15px}</style>
</head><body><h1>📱 ControlMyPhone AI</h1><p>Let the AI on your computer use this phone.</p>
<a class="b" href="/ControlMyPhone.apk">⬇️ Download the app</a><ol>
<li>Open the downloaded file and tap <b>Install</b>.<br><span class="m">If asked, allow your browser to
"Install unknown apps", then go back.</span></li>
<li>Open <b>ControlMyPhone AI</b> and tap <b>Turn on ControlMyPhone AI</b>. Switch it <b>ON</b>.</li>
<li>On the computer click <b>Find my phone → Connect</b>, then tap <b>Allow</b> here.</li></ol>
<p class="m">Only computers you allow can connect. Turn it off any time in the app.</p></body></html>"""


class _LanHandler(BaseHTTPRequestHandler):
    """Serves only the phone app download page on the local network."""

    def log_message(self, *args) -> None:
        pass

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/ControlMyPhone.apk" and APK.exists():
            data = APK.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.android.package-archive")
            self.send_header("Content-Disposition", 'attachment; filename="ControlMyPhone.apk"')
        elif path == "/":
            data = PHONE_PAGE.encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
        else:
            data = b"not found"
            self.send_response(404)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def start_lan_download() -> str:
    """Share ControlMyPhone.apk on the Wi-Fi so a phone can download it by scanning a QR."""
    if not APK.exists():
        return ""
    try:
        httpd = ThreadingHTTPServer(("0.0.0.0", 0), _LanHandler)  # noqa: S104 - only serves the public APK
    except OSError:
        return ""
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    _lan["url"] = f"http://{app_backend.lan_ip()}:{httpd.server_address[1]}/"
    return _lan["url"]


def run(open_browser: bool = True, port: int = 0) -> None:
    start_lan_download()
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={TOKEN}"
    print("ControlMyPhone AI setup is open in your browser.")
    print(f"If it didn't open, copy this link into your browser:\n  {url}")
    print("Keep this window open until you finish. Press Ctrl+C to close.")
    if open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nSetup closed.")
    finally:
        httpd.server_close()


PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ControlMyPhone AI setup</title>
<style>
:root{--bg:#f6f7fb;--card:#fff;--ink:#1d2433;--mute:#667085;--ok:#12a150;--bad:#d92d20;--acc:#3b5bdb;--line:#e4e7ec}
*{box-sizing:border-box}body{margin:0;font:16px/1.5 system-ui,-apple-system,Segoe UI,Roboto,sans-serif;background:var(--bg);color:var(--ink)}
.wrap{max-width:820px;margin:0 auto;padding:28px 18px 60px}
h1{font-size:28px;margin:0 0 4px}.sub{color:var(--mute);margin:0 0 24px}
.card{background:var(--card);border:1px solid var(--line);border-radius:16px;padding:20px 22px;margin:14px 0;box-shadow:0 1px 2px rgba(16,24,40,.04)}
.head{display:flex;align-items:center;gap:12px}.num{width:34px;height:34px;border-radius:50%;display:grid;place-items:center;background:#eef2ff;color:var(--acc);font-weight:700;flex:none}
.done .num{background:#e7f8ee;color:var(--ok)}.head h2{font-size:19px;margin:0;flex:1}
.pill{font-size:13px;padding:3px 10px;border-radius:99px;background:#f2f4f7;color:var(--mute)}.done .pill{background:#e7f8ee;color:var(--ok)}
button{font:inherit;font-weight:600;border:0;border-radius:10px;padding:11px 18px;background:var(--acc);color:#fff;cursor:pointer;margin:6px 8px 0 0}
button.ghost{background:#eef2ff;color:var(--acc)}button:disabled{opacity:.5;cursor:wait}
ol{padding-left:22px;margin:10px 0}li{margin:5px 0}b{font-weight:650}
.tabs{display:flex;gap:8px;margin:12px 0}.tabs button{background:#f2f4f7;color:var(--ink)}.tabs button.on{background:var(--acc);color:#fff}
.msg{margin-top:10px;padding:10px 12px;border-radius:10px;background:#f2f4f7;white-space:pre-wrap;font-size:14px;display:none}
.msg.err{background:#fef3f2;color:var(--bad)}.msg.ok{background:#e7f8ee;color:#085d2f}
#qrimg{width:260px;height:260px;border:1px solid var(--line);border-radius:12px;display:none;margin-top:10px}
input{font:inherit;padding:10px;border:1px solid var(--line);border-radius:10px;width:100%;margin:4px 0}
.row{display:grid;grid-template-columns:1fr 1fr 1fr;gap:8px}
#shot{max-width:240px;border-radius:14px;border:1px solid var(--line);display:none;margin-top:12px}
.big{font-size:20px;font-weight:700;color:var(--ok)}code{background:#f2f4f7;padding:2px 6px;border-radius:6px}
.dev{font-family:ui-monospace,Consolas,monospace;font-size:14px}
</style></head><body><div class="wrap">
<h1>📱 ControlMyPhone AI</h1><p class="sub">Connect your Android phone to your AI assistant in 4 easy steps. Everything stays on this computer.</p>

<div class="card" id="c1"><div class="head"><div class="num">1</div><h2>Computer is ready</h2><span class="pill" id="p1">checking…</span></div>
<div id="adbinfo"></div>
<button id="dl" style="display:none" onclick="act('download-adb',this,'m1')">⬇️ Download adb for me (free, from Google)</button>
<div class="msg" id="m1"></div></div>

<div class="card" id="c2"><div class="head"><div class="num">2</div><h2>Developer connection only: 2 phone settings</h2><span class="pill">skip for Easy mode</span></div>
<ol>
<li>Open <b>Settings → About phone</b> and tap <b>Build number</b> 7 times. <span style="color:var(--mute)">(Can't find it? Type <b>build</b> in the Settings search.)</span> Enter your phone PIN if asked.</li>
<li>Go back to <b>Settings → System → Developer options</b>. Turn ON <b>Wireless debugging</b> (for Wi-Fi) or <b>USB debugging</b> (for cable). <span style="color:var(--mute)">Xiaomi/Redmi: also turn on "USB debugging (Security settings)".</span></li>
</ol></div>

<div class="card" id="c3"><div class="head"><div class="num">3</div><h2>Connect the phone</h2><span class="pill" id="p3">not connected</span></div>
<div class="tabs"><button class="on" id="t-easy" onclick="tab('easy')">✨ Easy (recommended)</button><button id="t-qr" onclick="tab('qr')">📶 Developer Wi-Fi QR</button><button id="t-usb" onclick="tab('usb')">🔌 USB cable</button><button id="t-code" onclick="tab('code')">🔢 Pairing code</button></div>
<div id="v-easy"><p><b>No developer settings needed.</b> Phone and computer on the same Wi-Fi.</p>
<ol><li><b>Scan this QR with the phone camera</b> → download &amp; install the ControlMyPhone AI app.</li>
<li>Open the app → tap <b>Turn on ControlMyPhone AI</b> → switch it <b>ON</b>.</li>
<li>Click <b>Find my phone</b> → <b>Connect</b> → tap <b>Allow</b> on the phone.</li></ol>
<img id="apkqr" alt="QR to download the phone app" style="width:220px;height:220px;border:1px solid var(--line);border-radius:12px;display:none"><div id="apkurl" class="dev"></div>
<p style="color:var(--mute);font-size:14px">If Windows asks whether ControlMyPhone AI may use the network, click <b>Allow</b>.</p>
<button onclick="findPhones(this)">🔍 Find my phone</button><div id="found"></div>
<p style="margin-bottom:4px">Not found? Type the <b>Phone address</b> shown in the app:</p>
<div class="row" style="grid-template-columns:2fr 1fr"><input id="manual" placeholder="e.g. 192.168.1.101:8765"><button onclick="pairManual(this)">Connect</button></div>
<div class="msg" id="m3e"></div></div>
<div id="v-qr" style="display:none"><p>Phone and computer on the <b>same Wi-Fi</b>. Click the button, then on the phone open <b>Developer options → Wireless debugging → Pair device with QR code</b> and scan.</p>
<button onclick="qr(this)">Show QR code</button><br><img id="qrimg" alt="QR code"><div class="msg" id="m3q"></div></div>
<div id="v-usb" style="display:none"><p>Plug the phone into this computer with a USB cable. <b>Unlock the phone</b> and tap <b>Allow</b> on “Allow USB debugging?” (tick “Always allow”). It will show up below automatically.</p>
<button class="ghost" onclick="act('usb-to-wifi',this,'m3u')">Connected by cable? Switch it to Wi-Fi so I can unplug</button><div class="msg" id="m3u"></div></div>
<div id="v-code" style="display:none"><p>On the phone: <b>Wireless debugging → Pair device with pairing code</b>. Type what it shows:</p>
<div class="row"><input id="pair" placeholder="IP:port in the popup e.g. 192.168.1.5:37155"><input id="code" placeholder="6-digit code"><input id="conn" placeholder="IP:port on Wireless debugging screen"></div>
<button onclick="paircode(this)">Pair</button><div class="msg" id="m3c"></div></div>
<div id="devs" class="dev"></div></div>

<div class="card" id="c4"><div class="head"><div class="num">4</div><h2>Add to your AI app</h2><span class="pill" id="p4">not added</span></div>
<button onclick="act('add-desktop',this,'m4')">➕ Add to Claude Desktop</button>
<button id="cc" style="display:none" onclick="act('add-claude-code',this,'m4')">➕ Add to Claude Code</button>
<button class="ghost" onclick="act('add-cursor',this,'m4')">➕ Add to Cursor</button>
<div class="msg" id="m4"></div>
<details style="margin-top:10px"><summary>Other apps (manual)</summary><p>Add this MCP server:</p><pre id="cfg" style="white-space:pre-wrap"></pre></details></div>

<div class="card" id="c5"><div class="head"><div class="num">✓</div><h2>Test it</h2></div>
<button onclick="testphone(this)">📸 Show my phone screen here</button><div class="msg" id="m5"></div><img id="shot" alt="phone screen">
<p style="color:var(--mute);margin-bottom:0">Then open your AI app and say: <b>“Take a screenshot of my phone and tell me what's on it.”</b></p></div>
</div>
<script>
const T="__TOKEN__";
async function api(p,body){const r=await fetch(p+"?t="+T,{method:body?"POST":"GET",headers:{"X-Token":T,"Content-Type":"application/json"},body:body?JSON.stringify(body):undefined});return r.json()}
function show(id,text,kind){const m=document.getElementById(id);m.style.display="block";m.className="msg "+(kind||"");m.textContent=text}
async function act(a,btn,mid,body){btn.disabled=true;show(mid,"Working…");try{const r=await api("/api/"+a,body||{});r.error?show(mid,r.error,"err"):show(mid,r.message||"Done","ok")}catch(e){show(mid,String(e),"err")}btn.disabled=false;refresh()}
function tab(n){for(const k of["easy","qr","usb","code"]){document.getElementById("v-"+k).style.display=k==n?"":"none";document.getElementById("t-"+k).className=k==n?"on":""}}
async function apkqr(){const r=await api("/api/apk-qr");const i=document.getElementById("apkqr");
if(r.error){document.getElementById("apkurl").textContent=r.error;return}i.src="data:image/png;base64,"+r.png;i.style.display="block";document.getElementById("apkurl").textContent=r.url}
async function findPhones(btn){btn.disabled=true;show("m3e","Looking for phones on your Wi-Fi…");const r=await api("/api/app-scan",{});btn.disabled=false;
if(r.error){show("m3e",r.error,"err");return}show("m3e",r.message,r.phones.length?"ok":"err");
document.getElementById("found").innerHTML=r.phones.map(p=>`<div style="margin:8px 0">📱 <b>${p.name}</b> <span class="dev">${p.host}:${p.port}</span> <button onclick="pairPhone(this,'${p.host}',${p.port})">Connect</button></div>`).join("")}
function pairPhone(btn,host,port){show("m3e","👉 Now tap Allow on the phone…");act("app-pair",btn,"m3e",{host:host,port:port})}
function pairManual(btn){show("m3e","👉 Now tap Allow on the phone…");act("app-pair",btn,"m3e",{address:document.getElementById("manual").value})}
async function qr(btn){btn.disabled=true;const r=await api("/api/qr",{});btn.disabled=false;if(r.error){show("m3q",r.error,"err");return}
const i=document.getElementById("qrimg");i.src="data:image/png;base64,"+r.png;i.style.display="block";show("m3q","Waiting for the phone to scan… (up to 3 minutes)")}
function paircode(btn){act("pair-code",btn,"m3c",{pair:document.getElementById("pair").value,code:document.getElementById("code").value,connect:document.getElementById("conn").value})}
async function testphone(btn){btn.disabled=true;show("m5","Taking a screenshot…");const r=await api("/api/test",{});btn.disabled=false;
if(r.error){show("m5",r.error,"err");return}show("m5","✅ It works! "+r.message,"ok");const s=document.getElementById("shot");s.src="data:image/"+r.format+";base64,"+r.image;s.style.display="block"}
function mark(id,ok,txt){const c=document.getElementById("c"+id);c.classList.toggle("done",ok);const p=document.getElementById("p"+id);if(p)p.textContent=txt}
async function refresh(){let s;try{s=await api("/api/status")}catch(e){return}
mark(1,!!s.adb,s.adb?"ready":"adb missing");document.getElementById("adbinfo").innerHTML=s.adb?"<p>adb found: <code>"+s.adb+"</code></p>":"<p>This computer needs <b>adb</b> (Google's free phone connector). One click:</p>";
document.getElementById("dl").style.display=s.adb?"none":"inline-block";
mark(3,s.connected,s.connected?"connected ✓":"not connected");
const rows=s.devices.map(d=>(d.online?"🟢 ":"🟠 ")+d.text).concat(s.apps.map(a=>(a.online?"🟢 ":"⚪ ")+a.name+" [easy mode "+a.address+"]"+(a.online?": connected":": not reachable")));
document.getElementById("devs").innerHTML=rows.length?rows.join("<br>"):"<span style='color:var(--mute)'>No phone yet.</span>";
if(s.qr.status==="connected")show("m3q","✅ Connected over Wi-Fi!\n"+s.qr.result,"ok");if(s.qr.status==="failed")show("m3q",s.qr.result,"err");
mark(4,s.desktop,s.desktop?"added to Claude Desktop ✓":"not added");document.getElementById("cc").style.display=s.claude_code?"inline-block":"none";
document.getElementById("cfg").textContent=JSON.stringify({"mcpServers":{"controlmyphone":s.config}},null,2)}
refresh();apkqr();setInterval(refresh,2500);
</script></body></html>"""
