import stat
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
FAKE = Path(__file__).parent / "fake_adb.py"


@pytest.fixture
def fake_adb(tmp_path, monkeypatch):
    FAKE.chmod(FAKE.stat().st_mode | stat.S_IEXEC | stat.S_IXGRP | stat.S_IXOTH)
    log = tmp_path / "adb.log"
    log.write_text("")
    monkeypatch.setenv("CONTROLMYPHONE_ADB", str(FAKE))
    monkeypatch.setenv("FAKE_ADB_LOG", str(log))
    monkeypatch.setenv("CONTROLMYPHONE_HOME", str(tmp_path / "home"))
    for var in ("CONTROLMYPHONE_READ_ONLY", "CONTROLMYPHONE_SERIAL", "FAKE_DEVICES", "FAKE_MDNS"):
        monkeypatch.delenv(var, raising=False)
    from controlmyphone import server
    server._phone = None

    class Log:
        path = log

        def calls(self):
            return [line for line in log.read_text().splitlines() if line]

        def shell(self):
            out = []
            for line in self.calls():
                parts = line.split(" ", 3) if line.startswith("-s ") else ["", ""] + line.split(" ", 1)
                if len(parts) >= 4 and parts[2] == "shell":
                    out.append(parts[3])
            return out

    return Log()
