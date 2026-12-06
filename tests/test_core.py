from pathlib import Path

import pytest

from controlmyphone import wireless
from controlmyphone.adb import Adb, parse_devices
from controlmyphone.device import Phone, PhoneError, _escape_input_text
from controlmyphone.ui import parse_elements

FIX = Path(__file__).parent / "fixtures"


def test_parse_devices_states():
    out = ("List of devices attached\n"
           "12685154BF002762 device usb:1-1 product:KL5 model:TECNO_KL5 transport_id:1\n"
           "192.168.1.23:5555 offline\n"
           "ABC unauthorized usb:1-2 transport_id:3\n"
           "XYZ no permissions (user in plugdev group); see [http://developer.android.com/tools/device.html]\n")
    devs = parse_devices(out)
    assert [d.state for d in devs] == ["device", "offline", "unauthorized", "no permissions"]
    assert devs[0].model == "TECNO KL5" and devs[0].transport == "usb"
    assert devs[1].transport == "wifi"
    assert "Allow" in devs[2].describe()


def test_ui_parser_filters_and_numbers():
    els = parse_elements((FIX / "window_dump.xml").read_text(), (720, 1600))
    labels = [e.label for e in els]
    assert "Momi AlBalushi House" in labels and "Directions" in labels
    assert "Offscreen" not in labels                      # outside screen
    assert all(e.bounds != (0, 0, 0, 0) for e in els)      # zero-size dropped
    directions = next(e for e in els if e.text == "Directions")
    assert directions.center == (140, 540)
    assert "click" in directions.flags
    search = next(e for e in els if "edit" in e.flags)
    assert "focused" in search.flags
    assert [e.index for e in els] == list(range(1, len(els) + 1))
    assert "desc=" not in directions.line()               # desc equal to text is not repeated


def test_input_escaping():
    assert _escape_input_text("hello world") == "hello%sworld"


def test_select_single_device(fake_adb):
    p = Phone(Adb())
    assert p.select(None) == "12685154BF002762"


def test_select_errors(fake_adb, monkeypatch):
    monkeypatch.setenv("FAKE_DEVICES", "List of devices attached\n\n")
    with pytest.raises(PhoneError, match="No phone connected"):
        Phone(Adb()).select(None)
    monkeypatch.setenv("FAKE_DEVICES", "List of devices attached\nAAA unauthorized\n")
    with pytest.raises(PhoneError, match="Allow"):
        Phone(Adb()).select(None)
    monkeypatch.setenv("FAKE_DEVICES", "List of devices attached\nAAA device\nBBB device\n")
    with pytest.raises(PhoneError, match="Several phones"):
        Phone(Adb()).select(None)


def test_same_phone_twice_over_wifi_is_one_phone(fake_adb, monkeypatch):
    monkeypatch.setenv("FAKE_DEVICES", "List of devices attached\n"
                       "adb-12685154BF002762-dT9Sjv._adb-tls-connect._tcp device product:KL5 model:TECNO_KL5\n"
                       "192.168.1.101:45909 device product:KL5 model:TECNO_KL5\n")
    assert Phone(Adb()).select(None) == "192.168.1.101:45909"


def test_screenshot_scales_and_tap_maps_back(fake_adb):
    p = Phone(Adb(), max_image_side=800)
    p.select(None)
    shot = p.screenshot()
    assert (shot.screen_width, shot.screen_height) == (720, 1600)
    assert shot.height == 800 and shot.width == 360 and shot.format == "jpeg"
    assert shot.data[:2] == b"\xff\xd8"
    # tap the middle of the scaled image -> middle of the real screen
    assert p.tap(180, 400) == (360, 800)
    assert "input tap 360 800" in fake_adb.shell()


def test_tap_text_and_element(fake_adb):
    p = Phone(Adb())
    p.select(None)
    e = p.tap_text("direct")
    assert e.text == "Directions"
    assert "input tap 140 540" in fake_adb.shell()
    p.tap_element(1)
    assert any(c.startswith("input tap") for c in fake_adb.shell())
    with pytest.raises(PhoneError):
        p.tap_text("does-not-exist")


def test_type_text_ascii_quoting(fake_adb):
    p = Phone(Adb())
    p.select(None)
    p.type_text("R-79 Gulshan's \"house\" & co; $HOME", submit=True)
    cmds = fake_adb.shell()
    typed = [c for c in cmds if c.startswith("input text")]
    assert typed and "%s" in typed[0]
    assert typed[0].startswith("input text '")          # shell-quoted, so ; & $ are safe
    assert cmds[-1] == "input keyevent 66"


def test_type_text_unicode_needs_keyboard(fake_adb, monkeypatch):
    p = Phone(Adb())
    p.select(None)
    with pytest.raises(PhoneError, match="ADBKeyBoard"):
        p.type_text("سلام")
    monkeypatch.setenv("FAKE_ADBKEYBOARD", "package:com.android.adbkeyboard\n")
    assert p.type_text("سلام") == "ADBKeyBoard"
    assert any("ADB_INPUT_B64" in c for c in fake_adb.shell())


def test_keys_and_apps(fake_adb):
    p = Phone(Adb())
    p.select(None)
    assert p.key("back") == 4 and p.key("HOME") == 3 and p.key("66") == 66
    with pytest.raises(PhoneError):
        p.key("banana")
    assert p.launch("whatsapp") == "com.whatsapp"
    assert p.launch("maps") == "com.google.android.apps.maps"
    assert p.current_app().startswith("com.google.android.apps.maps")
    with pytest.raises(PhoneError):
        p.launch("snapchat")


def test_scroll_direction(fake_adb):
    p = Phone(Adb())
    p.select(None)
    p.scroll("down")
    swipe = [c for c in fake_adb.shell() if c.startswith("input swipe")][-1]
    x1, y1, x2, y2 = map(int, swipe.split()[2:6])
    assert y1 > y2  # finger moves up to reveal content below


def test_push_to_gallery(fake_adb, tmp_path):
    f = tmp_path / "house.jpg"
    f.write_bytes(b"jpg")
    p = Phone(Adb())
    p.select(None)
    remote = p.push(str(f), to_gallery=True)
    assert remote == "/sdcard/Pictures/ControlMyPhone/house.jpg"
    assert any("MEDIA_SCANNER_SCAN_FILE" in c for c in fake_adb.shell())
    with pytest.raises(PhoneError):
        p.push(str(tmp_path / "missing.jpg"))


def test_info(fake_adb):
    p = Phone(Adb())
    p.select(None)
    info = p.info()
    assert info["model"] == "TECNO KL5" and info["battery"] == "87%" and info["screen"] == "720x1600"


def test_wireless_pair_and_connect(fake_adb):
    adb = Adb()
    assert "Successfully paired" in wireless.pair(adb, "192.168.1.23:37155", "123 456")
    with pytest.raises(Exception, match="Pairing failed"):
        wireless.pair(adb, "192.168.1.23:37155", "000000")
    assert "connected to 192.168.1.23:5555" in wireless.connect(adb, "192.168.1.23")
    with pytest.raises(Exception):
        wireless.connect(adb, "not-an-ip")


def test_qr_payload_and_mdns(fake_adb, monkeypatch):
    name, pwd, payload = wireless.make_qr_payload()
    assert payload == f"WIFI:T:ADB;S:{name};P:{pwd};;"
    assert wireless.qr_png(payload)[:4] == b"\x89PNG"
    monkeypatch.setenv("FAKE_MDNS", "List of discovered mdns services\n"
                       f"{name}\t_adb-tls-pairing._tcp.\t192.168.1.23:37155\n"
                       "adb-12685154BF002762-x\t_adb-tls-connect._tcp.\t192.168.1.23:41234\n")
    # make the fake accept our random password
    monkeypatch.setattr(wireless, "pair", lambda adb, addr, code: f"Successfully paired to {addr}")
    result = wireless.wait_for_qr_pair(Adb(), name, pwd, timeout=5, poll=0.1)
    assert "Successfully paired to 192.168.1.23:37155" in result
    assert "connected to 192.168.1.23:41234" in result


def test_usb_to_wifi(fake_adb):
    p = Phone(Adb())
    p.select(None)
    out = wireless.usb_to_wifi(p.adb)
    assert "192.168.1.23:5555" in out
