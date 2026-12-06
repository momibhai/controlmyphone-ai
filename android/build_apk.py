"""Build ControlMyPhone.apk (the Easy Mode phone app) without Android Studio or Gradle.

    python android/build_apk.py            # downloads what it needs the first time
    python android/build_apk.py --accept-licenses   # also accepts the Android SDK license

What it needs (downloaded automatically into ~/.controlmyphone/android-build if missing):
  * a Java 17 JDK (Eclipse Temurin)            - or set JAVA_HOME
  * Android SDK build-tools 34 + platform 34   - or set ANDROID_HOME / ANDROID_SDK_ROOT
Installing the Android SDK requires accepting Google's Android SDK license; pass
--accept-licenses (or set PB_ACCEPT_ANDROID_LICENSES=1) to accept it.

Output: android/build/ControlMyPhone.apk, also copied into src/controlmyphone/assets/ so the
desktop app can hand it to phones.
"""
from __future__ import annotations

import argparse
import glob
import io
import os
import platform
import shutil
import subprocess
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
BUILD = HERE / "build"
TOOLS = Path(os.environ.get("CONTROLMYPHONE_HOME", Path.home() / ".controlmyphone")) / "android-build"
PLATFORM = "android-34"
BUILD_TOOLS = "34.0.0"
SYSTEM = platform.system()
WIN = SYSTEM == "Windows"
EXE = ".exe" if WIN else ""

CMDLINE_TOOLS = {
    "Windows": "https://dl.google.com/android/repository/commandlinetools-win-11076708_latest.zip",
    "Darwin": "https://dl.google.com/android/repository/commandlinetools-mac-11076708_latest.zip",
    "Linux": "https://dl.google.com/android/repository/commandlinetools-linux-11076708_latest.zip",
}
JDK = {
    "Windows": "https://api.adoptium.net/v3/binary/latest/17/ga/windows/x64/jdk/hotspot/normal/eclipse",
    "Darwin": "https://api.adoptium.net/v3/binary/latest/17/ga/mac/{arch}/jdk/hotspot/normal/eclipse",
    "Linux": "https://api.adoptium.net/v3/binary/latest/17/ga/linux/x64/jdk/hotspot/normal/eclipse",
}


def log(msg: str) -> None:
    print(f"[build] {msg}", flush=True)


def run(cmd: list[str], **kw) -> str:
    log(" ".join(str(c) for c in cmd[:4]) + (" ..." if len(cmd) > 4 else ""))
    proc = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, **kw)
    if proc.returncode != 0:
        print(proc.stdout[-4000:], proc.stderr[-4000:], sep="\n")
        raise SystemExit(f"FAILED: {cmd[0]}")
    return proc.stdout


def download(url: str) -> bytes:
    log(f"downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "controlmyphone-build"})
    with urllib.request.urlopen(req, timeout=600) as r:  # noqa: S310 - fixed https URLs
        return r.read()


def find_java_home() -> Path:
    for cand in (os.environ.get("JAVA_HOME"),):
        if cand and (Path(cand) / "bin" / f"javac{EXE}").exists():
            return Path(cand)
    legacy = Path.home() / ".phone-bridge" / "android-build" / "jdk" / "*"  # earlier builds
    local = sorted(glob.glob(str(TOOLS / "jdk" / "*"))) + sorted(glob.glob(str(legacy)))
    for cand in local:
        home = Path(cand)
        if (home / "Contents" / "Home").exists():
            home = home / "Contents" / "Home"
        if (home / "bin" / f"javac{EXE}").exists():
            return home
    url = JDK[SYSTEM].format(arch="aarch64" if platform.machine() == "arm64" else "x64")
    data = download(url)
    dest = TOOLS / "jdk"
    dest.mkdir(parents=True, exist_ok=True)
    if data[:2] == b"PK":
        zipfile.ZipFile(io.BytesIO(data)).extractall(dest)
    else:
        tarfile.open(fileobj=io.BytesIO(data)).extractall(dest)  # noqa: S202 - official JDK archive
    return find_java_home()


def find_sdk(java_home: Path, accept: bool) -> Path:
    for var in ("ANDROID_HOME", "ANDROID_SDK_ROOT"):
        sdk = os.environ.get(var)
        if sdk and (Path(sdk) / "build-tools" / BUILD_TOOLS).exists() and (Path(sdk) / "platforms" / PLATFORM).exists():
            return Path(sdk)
    sdk = TOOLS / "sdk"
    if (sdk / "build-tools" / BUILD_TOOLS).exists() and (sdk / "platforms" / PLATFORM / "android.jar").exists():
        return sdk
    if not accept:
        raise SystemExit("The Android SDK must be installed, which means accepting Google's Android SDK "
                         "license. Re-run with --accept-licenses to accept it.")
    ct = sdk / "cmdline-tools" / "latest"
    if not (ct / "lib" / "sdkmanager-classpath.jar").exists():
        data = download(CMDLINE_TOOLS[SYSTEM])
        tmp = sdk / "_ct"
        zipfile.ZipFile(io.BytesIO(data)).extractall(tmp)
        (sdk / "cmdline-tools").mkdir(parents=True, exist_ok=True)
        if (sdk / "cmdline-tools" / "latest").exists():
            shutil.rmtree(sdk / "cmdline-tools" / "latest")
        shutil.move(str(tmp / "cmdline-tools"), str(sdk / "cmdline-tools" / "latest"))
        shutil.rmtree(tmp, ignore_errors=True)
    env = dict(os.environ, JAVA_HOME=str(java_home))
    # run sdkmanager's Java class directly: the .bat wrapper breaks on paths with spaces
    sdkmanager = [str(java_home / "bin" / f"java{EXE}"), f"-Dcom.android.sdkmanager.toolsdir={ct}",
                  "-classpath", str(ct / "lib" / "sdkmanager-classpath.jar"),
                  "com.android.sdklib.tool.sdkmanager.SdkManagerCli", f"--sdk_root={sdk}"]
    yes = "y\n" * 30
    log("accepting the Android SDK licenses")
    subprocess.run(sdkmanager + ["--licenses"], input=yes, text=True, capture_output=True, env=env)
    log("installing Android platform and build tools (one time, ~150 MB)")
    proc = subprocess.run(sdkmanager + [f"platforms;{PLATFORM}", f"build-tools;{BUILD_TOOLS}"],
                          input=yes, text=True, capture_output=True, env=env)
    if proc.returncode != 0 or not (sdk / "platforms" / PLATFORM / "android.jar").exists():
        print(proc.stdout[-3000:], proc.stderr[-3000:])
        raise SystemExit("sdkmanager failed")
    return sdk


def ensure_keystore(java_home: Path) -> tuple[Path, str]:
    ks = Path(os.environ.get("PB_KEYSTORE") or TOOLS / "controlmyphone-release.keystore")
    pw = os.environ.get("PB_KEYSTORE_PASS") or "controlmyphone"
    if not ks.exists():
        ks.parent.mkdir(parents=True, exist_ok=True)
        run([java_home / "bin" / f"keytool{EXE}", "-genkeypair", "-keystore", ks, "-storepass", pw,
             "-keypass", pw, "-alias", "controlmyphone", "-keyalg", "RSA", "-keysize", "2048",
             "-validity", "10000", "-dname", "CN=ControlMyPhone AI, O=ControlMyPhone AI, C=PK"])
    return ks, pw


def build(accept: bool) -> Path:
    java_home = find_java_home()
    log(f"JDK: {java_home}")
    sdk = find_sdk(java_home, accept)
    bt = sdk / "build-tools" / BUILD_TOOLS
    jar = sdk / "platforms" / PLATFORM / "android.jar"
    log(f"SDK: {sdk}")
    env = dict(os.environ, JAVA_HOME=str(java_home),
               PATH=str(java_home / "bin") + os.pathsep + os.environ.get("PATH", ""))

    if BUILD.exists():
        shutil.rmtree(BUILD)
    (BUILD / "gen").mkdir(parents=True)
    (BUILD / "classes").mkdir()
    (BUILD / "dex").mkdir()

    run([bt / f"aapt2{EXE}", "compile", "--dir", HERE / "res", "-o", BUILD / "res.zip"])
    run([bt / f"aapt2{EXE}", "link", "-I", jar, "--manifest", HERE / "AndroidManifest.xml",
         "--java", BUILD / "gen", "-o", BUILD / "base.apk", BUILD / "res.zip", "--auto-add-overlay"])

    sources = [str(p) for p in (HERE / "src").rglob("*.java")] + [str(p) for p in (BUILD / "gen").rglob("*.java")]
    # --release keeps java.* (incl. LambdaMetafactory) from the JDK; android.* comes from android.jar.
    # d8 then desugars lambdas for older Android versions.
    run([java_home / "bin" / f"javac{EXE}", "-encoding", "UTF-8", "--release", "11", "-nowarn",
         "-classpath", jar, "-d", BUILD / "classes", *sources], env=env)

    classes = [str(p) for p in (BUILD / "classes").rglob("*.class")]
    java = java_home / "bin" / f"java{EXE}"
    run([java, "-cp", bt / "lib" / "d8.jar", "com.android.tools.r8.D8", "--release", "--min-api", "26",
         "--lib", jar, "--output", BUILD / "dex", *classes], env=env)

    shutil.copy(BUILD / "base.apk", BUILD / "unaligned.apk")
    with zipfile.ZipFile(BUILD / "unaligned.apk", "a", zipfile.ZIP_DEFLATED) as z:
        z.write(BUILD / "dex" / "classes.dex", "classes.dex")
    run([bt / f"zipalign{EXE}", "-f", "-p", "4", BUILD / "unaligned.apk", BUILD / "aligned.apk"])

    ks, pw = ensure_keystore(java_home)
    out = BUILD / "ControlMyPhone.apk"
    signer = [java, "-jar", bt / "lib" / "apksigner.jar"]
    run(signer + ["sign", "--ks", ks, "--ks-pass", f"pass:{pw}", "--key-pass", f"pass:{pw}",
                  "--out", out, BUILD / "aligned.apk"], env=env)
    run(signer + ["verify", out], env=env)

    assets = ROOT / "src" / "controlmyphone" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    shutil.copy(out, assets / "ControlMyPhone.apk")
    log(f"DONE: {out} ({out.stat().st_size // 1024} KB) - also copied to {assets}")
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--accept-licenses", action="store_true",
                    help="accept the Android SDK license when installing the SDK")
    a = ap.parse_args()
    accept = a.accept_licenses or os.environ.get("PB_ACCEPT_ANDROID_LICENSES") == "1"
    try:
        build(accept)
    except SystemExit as exc:
        print(exc)
        (HERE / "BUILD_RESULT.txt").write_text(f"FAILED: {exc}", encoding="utf-8")
        sys.exit(1)
    (HERE / "BUILD_RESULT.txt").write_text("OK", encoding="utf-8")
