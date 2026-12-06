"""Cable-free connection helpers.

Three ways to get a phone onto adb without a USB cable:

1. QR code (Android 11+): we print a QR, the phone scans it from
   Developer options > Wireless debugging > Pair device with QR code,
   then we find it with mDNS and run `adb pair` + `adb connect`.
2. Pairing code (Android 11+): the phone shows IP:PORT and a 6-digit code.
3. Classic tcpip (any Android): needs the cable once, then `adb tcpip 5555`.

For a phone on another network (4G, office Wi-Fi...), put both the computer
and the phone on the same Tailscale/ZeroTier network and use option 2 or 3
with the phone's Tailscale IP.
"""
from __future__ import annotations

import re
import secrets
import string
import time
from dataclasses import dataclass

from .adb import Adb, AdbError

QR_PREFIX = "controlmyphone-"
_ADDR = re.compile(r"(\d{1,3}(?:\.\d{1,3}){3}|\[[0-9a-fA-F:]+\]):(\d+)")


@dataclass
class MdnsService:
    name: str
    kind: str      # _adb-tls-pairing._tcp or _adb-tls-connect._tcp
    address: str   # ip:port


def parse_mdns(output: str) -> list[MdnsService]:
    services = []
    for line in output.splitlines():
        if "_adb" not in line:
            continue
        parts = line.split()
        if len(parts) < 3:
            continue
        addr = _ADDR.search(line)
        if not addr:
            continue
        kind = next((p for p in parts if p.startswith("_adb")), "")
        services.append(MdnsService(parts[0], kind.rstrip("."), addr.group(0)))
    return services


def make_qr_payload() -> tuple[str, str, str]:
    """Return (service_name, password, qr_text) in the format Android expects."""
    alphabet = string.ascii_letters + string.digits
    name = QR_PREFIX + "".join(secrets.choice(alphabet) for _ in range(6))
    password = "".join(secrets.choice(alphabet) for _ in range(10))
    return name, password, f"WIFI:T:ADB;S:{name};P:{password};;"


def qr_png(text: str) -> bytes:
    import io

    import qrcode
    img = qrcode.make(text, box_size=8, border=3)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def qr_ascii(text: str) -> str:
    import io

    import qrcode
    qr = qrcode.QRCode(border=2)
    qr.add_data(text)
    qr.make(fit=True)
    buf = io.StringIO()
    qr.print_ascii(out=buf, invert=True)
    return buf.getvalue()


def _normalize(addr: str, default_port: int | None = None) -> str:
    addr = addr.strip()
    if default_port and not re.search(r":\d+$", addr):
        addr = f"{addr}:{default_port}"
    if not _ADDR.fullmatch(addr):
        raise AdbError(f"'{addr}' is not an address like 192.168.1.20:37155")
    return addr


def pair(adb: Adb, address: str, code: str) -> str:
    address = _normalize(address)
    code = code.strip().replace(" ", "")
    out = adb.text(["pair", address, code], use_serial=False, timeout=30, check=False)
    if "Successfully paired" not in out:
        raise AdbError("Pairing failed: " + (out.strip() or "no answer") +
                       ". Check the code has not expired and both are on the same Wi-Fi.")
    return out.strip()


def connect(adb: Adb, address: str) -> str:
    address = _normalize(address, 5555)
    out = adb.text(["connect", address], use_serial=False, timeout=20, check=False).strip()
    if "connected to" not in out or "cannot" in out or "failed" in out:
        raise AdbError(f"Could not connect to {address}: {out}. On Android 11+ use the port shown "
                       "on the Wireless debugging screen (not the pairing port).")
    return out


def disconnect(adb: Adb, address: str = "") -> str:
    args = ["disconnect"] + ([address] if address else [])
    return adb.text(args, use_serial=False, check=False).strip()


def wifi_ip(adb: Adb) -> str | None:
    """IP of the phone on Wi-Fi (needs a device selected)."""
    for cmd in ("ip -f inet addr show wlan0", "ip -f inet addr show", "ifconfig wlan0"):
        out = adb.shell(cmd, check=False)
        for ip in re.findall(r"inet (?:addr:)?(\d+\.\d+\.\d+\.\d+)", out):
            if not ip.startswith("127."):
                return ip
    return None


def usb_to_wifi(adb: Adb, port: int = 5555) -> str:
    """Classic method: phone on USB -> switch adbd to TCP -> connect over Wi-Fi."""
    ip = wifi_ip(adb)
    if not ip:
        raise AdbError("The phone does not seem to be on Wi-Fi. Turn Wi-Fi on and try again.")
    adb.text(["tcpip", str(port)], check=False)
    time.sleep(2.5)
    result = connect(adb, f"{ip}:{port}")
    return f"{result}. You can unplug the cable now. (Phone IP {ip}:{port})"


def mdns_services(adb: Adb) -> list[MdnsService]:
    out = adb.text(["mdns", "services"], use_serial=False, check=False, timeout=10)
    return parse_mdns(out)


def wait_for_qr_pair(adb: Adb, name: str, password: str, timeout: float = 90,
                     poll: float = 1.5) -> str:
    """Wait until the phone scanned our QR, then pair and connect."""
    deadline = time.time() + timeout
    paired_ip = None
    log = []
    while time.time() < deadline:
        for svc in mdns_services(adb):
            if paired_ip is None and svc.name == name and "pairing" in svc.kind:
                log.append(pair(adb, svc.address, password))
                paired_ip = svc.address.rsplit(":", 1)[0]
        if paired_ip:
            break
        time.sleep(poll)
    if not paired_ip:
        raise AdbError("The phone did not scan the QR code in time. Open Developer options > "
                       "Wireless debugging > Pair device with QR code and scan it. Computer and phone "
                       "must be on the same Wi-Fi (some routers block this - then use the pairing code).")
    # after pairing, the phone advertises its connect port
    connect_deadline = time.time() + 30
    while time.time() < connect_deadline:
        for svc in mdns_services(adb):
            if "connect" in svc.kind and svc.address.startswith(paired_ip + ":"):
                log.append(connect(adb, svc.address))
                return "\n".join(log)
        # many phones auto-connect right after pairing
        for line in adb.text(["devices"], use_serial=False, check=False).splitlines():
            if line.startswith(paired_ip + ":") and "\tdevice" in line:
                log.append(f"connected to {line.split()[0]}")
                return "\n".join(log)
        time.sleep(poll)
    log.append("Paired, but could not auto-connect. Look at Wireless debugging on the phone for "
               "'IP address & Port' and call wifi_connect with it.")
    return "\n".join(log)
