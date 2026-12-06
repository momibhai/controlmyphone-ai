import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from controlmyphone import installer, wizard


def test_merge_config_keeps_other_servers_and_backs_up(tmp_path, fake_adb):
    cfg = tmp_path / "claude_desktop_config.json"
    cfg.write_text(json.dumps({"mcpServers": {"n8n": {"command": "npx"}}, "theme": "dark"}))
    installer._merge_mcp_config(cfg, extra_env={"CONTROLMYPHONE_ADB": "C:\\adb.exe"})
    data = json.loads(cfg.read_text())
    assert data["theme"] == "dark"
    assert "n8n" in data["mcpServers"] and "controlmyphone" in data["mcpServers"]
    assert data["mcpServers"]["controlmyphone"]["args"] == ["-m", "controlmyphone"]
    assert data["mcpServers"]["controlmyphone"]["env"]["CONTROLMYPHONE_ADB"] == "C:\\adb.exe"
    assert list(tmp_path.glob("claude_desktop_config.json.backup-*"))


def test_merge_config_creates_file_and_rejects_broken_json(tmp_path):
    cfg = tmp_path / "new" / "config.json"
    installer._merge_mcp_config(cfg)
    assert "controlmyphone" in json.loads(cfg.read_text())["mcpServers"]
    bad = tmp_path / "bad.json"
    bad.write_text("{not json")
    with pytest.raises(RuntimeError, match="not valid JSON"):
        installer._merge_mcp_config(bad)
    assert bad.read_text() == "{not json"  # untouched


@pytest.fixture
def server(fake_adb):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), wizard.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()


def _get(url):
    with urllib.request.urlopen(url, timeout=10) as r:
        return r.status, r.read()


def _post(url, body=None):
    req = urllib.request.Request(url, data=json.dumps(body or {}).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def test_wizard_requires_token(server):
    with pytest.raises(urllib.error.HTTPError) as exc:
        _get(server + "/")
    assert exc.value.code == 403
    with pytest.raises(urllib.error.HTTPError):
        _post(server + "/api/add-desktop")


def test_wizard_page_status_qr_and_test(server):
    t = "?t=" + wizard.TOKEN
    code, page = _get(server + "/" + t)
    assert code == 200 and b"ControlMyPhone AI" in page and wizard.TOKEN.encode() in page
    _, raw = _get(server + "/api/status" + t)
    st = json.loads(raw)
    assert st["connected"] is True and st["devices"][0]["model"] == "TECNO KL5"
    qr = _post(server + "/api/qr" + t)
    assert qr["png"]
    shot = _post(server + "/api/test" + t)
    assert shot.get("image") and "TECNO" in shot["message"]
    bad = _post(server + "/api/pair-code" + t, {"pair": "192.168.1.5:37155", "code": "000000"})
    assert "Pairing failed" in bad["error"]
