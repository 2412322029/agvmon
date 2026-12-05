#!/usr/bin/env python3
"""Build the AGVmon Android shell without Gradle or Android Studio.

Usage:
    python build.py

The first run downloads the Android platform + build-tools packages (~120 MB)
from a mirror into mobile/.android-sdk. A JDK 17+ is required (JAVA_HOME or
javac on PATH).

Output: build/agvmon-0.1.0-debug.apk
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
SDK = ROOT / ".android-sdk"
RES = ROOT / "res"
SRC = ROOT / "src"
ASSETS = ROOT / "assets"
MANIFEST = ROOT / "AndroidManifest.xml"
WEB_DIST = ROOT.parent / "web" / "dist"

OUT_NAME = "agvmon-0.1.0-debug.apk"
VERSION_CODE = str(int(time.time()))
VERSION_NAME = "0.1." + datetime.now().strftime("%Y%m%d.%H%M")
MIN_SDK = "26"
TARGET_SDK = "34"
COMPILE_PLATFORM = "android-35"
BUILD_TOOLS = "35.0.0"

HOST_OS = "windows" if os.name == "nt" else ("macosx" if sys.platform == "darwin" else "linux")
EXE = ".exe" if os.name == "nt" else ""

MIRRORS = [
    os.environ.get("AGVMON_SDK_MIRROR", ""),
    "https://mirrors.cloud.tencent.com/AndroidSDK/",
    "https://dl.google.com/android/repository/",
]


def fail(message):
    print("error: " + message, file=sys.stderr)
    sys.exit(1)


def run(cmd, env=None):
    cmd = [str(part) for part in cmd]
    if os.name == "nt" and cmd[0].lower().endswith((".bat", ".cmd")):
        args = " ".join('"' + part.replace('"', '""') + '"' for part in cmd[1:])
        cmd = ["cmd", "/c", '"' + cmd[0] + '" ' + args]
    print("+ " + " ".join(cmd))
    subprocess.check_call(cmd, env=env)


def binary(directory, name):
    for suffix in (EXE, ".bat", ""):
        candidate = directory / (name + suffix)
        if candidate.exists():
            return candidate
    fail(f"在 {directory} 里找不到 {name}")


def find_jdk():
    candidates = []
    if os.environ.get("JAVA_HOME"):
        candidates.append(Path(os.environ["JAVA_HOME"]))
    javac_on_path = shutil.which("javac")
    if javac_on_path:
        candidates.append(Path(javac_on_path).resolve().parent.parent)
    if os.name == "nt":
        bases = [
            Path(r"C:\Program Files\Eclipse Adoptium"),
            Path(r"C:\Program Files\Java"),
            Path(r"C:\Program Files\Microsoft"),
            Path(r"C:\Program Files\Android\Android Studio\jbr"),
            Path.home() / ".jdks",
        ]
        for base in bases:
            if not base.is_dir():
                continue
            candidates.append(base)
            candidates.extend(sorted(base.glob("jdk*"), reverse=True))
            candidates.extend(sorted(base.glob("jbr*"), reverse=True))

    seen = set()
    for home in candidates:
        if home in seen or not home.is_dir():
            continue
        seen.add(home)
        javac_path = home / "bin" / ("javac.exe" if os.name == "nt" else "javac")
        if not javac_path.exists():
            continue
        try:
            result = subprocess.run(
                [str(javac_path), "-version"], capture_output=True, text=True, timeout=15
            )
            version = (result.stderr or result.stdout).strip().split()[-1]
            if int(version.split(".")[0]) >= 17:
                return home
        except (OSError, ValueError, IndexError):
            continue
    fail("需要 JDK 17 或更高版本，请安装 Temurin 17 后设置 JAVA_HOME")


def http_get_bytes(url):
    curl = shutil.which("curl")
    if curl:
        result = subprocess.run(
            [curl, "-fsSL", "--retry", "3", "--connect-timeout", "30", url],
            capture_output=True,
            timeout=120,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.decode(errors="replace").strip())
        return result.stdout
    with urllib.request.urlopen(url, timeout=60) as response:
        return response.read()


def download(url, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(f"下载 {url}")
    curl = shutil.which("curl")
    if curl:
        subprocess.check_call(
            [curl, "-fsSL", "--retry", "3", "--connect-timeout", "30", "-o", str(dest), url]
        )
        return
    with urllib.request.urlopen(url, timeout=60) as response, open(dest, "wb") as out:
        shutil.copyfileobj(response, out)


def sha1_file(path):
    digest = hashlib.sha1()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fetch_repository():
    last_error = None
    for base in MIRRORS:
        if not base:
            continue
        try:
            return ET.fromstring(http_get_bytes(urljoin(base, "repository2-3.xml"))), base
        except Exception as exc:  # noqa: BLE001 - 换下一个镜像
            last_error = exc
    fail(f"无法下载 Android SDK 仓库清单: {last_error}")


def find_archive(root, package_path, host_os):
    for package in root.iter("remotePackage"):
        if package.get("path") != package_path:
            continue
        for archive in package.iter("archive"):
            if archive.findtext("host-os") == host_os:
                return archive
    fail(f"SDK 仓库里找不到 {package_path}（{host_os or 'any'}）")


def install_package(root, base, package_path, host_os, target, label):
    archive = find_archive(root, package_path, host_os)
    relative = archive.findtext("complete/url")
    checksum = archive.findtext("complete/checksum")
    if not relative:
        fail(f"{label} 缺少下载地址")

    zip_path = SDK / "_downloads" / relative
    if not zip_path.exists():
        download(urljoin(base, relative), zip_path)
    if checksum:
        digest = sha1_file(zip_path)
        if digest.lower() != checksum.lower():
            zip_path.unlink()
            fail(f"{label} 校验失败，已删除下载文件，请重试")

    temp = SDK / "_extract"
    shutil.rmtree(temp, ignore_errors=True)
    temp.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as archive_file:
        archive_file.extractall(temp)
    entries = [item for item in temp.iterdir() if item.is_dir()]
    source = entries[0] if len(entries) == 1 else temp
    if target.exists():
        shutil.rmtree(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(source), str(target))
    shutil.rmtree(temp, ignore_errors=True)
    zip_path.unlink(missing_ok=True)
    print(f"已安装 {label} -> {target}")


def ensure_sdk():
    env_sdk = os.environ.get("ANDROID_HOME") or os.environ.get("ANDROID_SDK_ROOT")
    if env_sdk:
        candidate = Path(env_sdk)
        if (candidate / "platforms" / COMPILE_PLATFORM / "android.jar").exists() and (
            candidate / "build-tools" / BUILD_TOOLS
        ).is_dir():
            return candidate

    if (SDK / "platforms" / COMPILE_PLATFORM / "android.jar").exists() and (
        SDK / "build-tools" / BUILD_TOOLS
    ).is_dir():
        return SDK

    print("首次构建：准备 Android SDK 组件（platform + build-tools）")
    root, base = fetch_repository()
    install_package(
        root,
        base,
        f"platforms;{COMPILE_PLATFORM}",
        None,
        SDK / "platforms" / COMPILE_PLATFORM,
        "platform " + COMPILE_PLATFORM,
    )
    install_package(
        root,
        base,
        f"build-tools;{BUILD_TOOLS}",
        HOST_OS,
        SDK / "build-tools" / BUILD_TOOLS,
        "build-tools " + BUILD_TOOLS,
    )
    if not (SDK / "platforms" / COMPILE_PLATFORM / "android.jar").exists():
        fail("SDK 安装后仍找不到 android.jar")
    return SDK


def repack(source, target, dex):
    with zipfile.ZipFile(source) as zin, zipfile.ZipFile(target, "w") as zout:
        for info in zin.infolist():
            data = zin.read(info.filename)
            if info.filename == "resources.arsc":
                info.compress_type = zipfile.ZIP_STORED
            zout.writestr(info, data)
        zout.write(dex, "classes.dex", compress_type=zipfile.ZIP_DEFLATED)


def web_bundle_is_current():
    """pack_web.py 现在由 web 的 postbuild 自动执行；dist 没变时不再重新打包。"""
    version_file = WEB_DIST / "version.json"
    zip_file = WEB_DIST / "agvmon-web.zip"
    if not version_file.is_file() or not zip_file.is_file():
        return False
    packed_at = version_file.stat().st_mtime
    for path in WEB_DIST.rglob("*"):
        if not path.is_file() or path.name in ("version.json", "agvmon-web.zip"):
            continue
        if path.stat().st_mtime > packed_at:
            return False
    return True


def stage_web():
    if not (WEB_DIST / "index.html").is_file():
        fail("找不到 web/dist/index.html，请先在 web/ 下执行 npm run build")
    if web_bundle_is_current():
        print("前端包已打包，跳过 pack_web")
    else:
        run([sys.executable, ROOT / "pack_web.py"], None)
    target = ASSETS / "app"
    shutil.rmtree(target, ignore_errors=True)
    shutil.copytree(WEB_DIST, target, ignore=shutil.ignore_patterns("agvmon-web.zip"))
    version = "?"
    try:
        version = json.loads((target / "version.json").read_text(encoding="utf-8")).get("version", "?")
    except Exception:
        pass
    print(f"内置前端: {version}")


def load_env():
    values = {}
    path = ROOT.parent / ".env"
    if not path.is_file():
        return values
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def upload_apk(apk):
    """Upload the signed APK to the cloud update server (update_server.py)."""
    env = load_env()
    base = os.environ.get("UPDATE_URL") or env.get("UPDATE_URL", "")
    api_key = os.environ.get("UPDATE_API_KEY") or env.get("UPDATE_API_KEY", "")
    if not base or not api_key:
        print("跳过 APK 上传：未配置 UPDATE_URL / UPDATE_API_KEY")
        return
    curl = shutil.which("curl")
    if not curl:
        print("跳过 APK 上传：未找到 curl")
        return

    try:
        commit = subprocess.check_output(
            ["git", "-C", str(ROOT.parent), "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        commit = "nogit"

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"agvmon_v{VERSION_NAME}_{commit}_{stamp}_android.apk"
    url = base.rstrip("/") + "/agvmon/api/update/upload"
    cmd = [
        curl,
        "-fsS",
        "-X",
        "POST",
        url,
        "-H",
        "X-API-Key: " + api_key,
        "-F",
        f"file=@{apk};filename={filename};type=application/vnd.android.package-archive",
        "-F",
        f"version={VERSION_NAME}",
        "-F",
        f"version_code={VERSION_CODE}",
        "-F",
        f"build_time={datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S')}",
        "-F",
        f"git_hash={commit}",
        "-F",
        "channel=stable",
        "-F",
        "platform=android",
    ]
    print(f"上传 APK 到 {base} …")
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    except subprocess.TimeoutExpired:
        print("APK 上传超时")
        return
    if result.returncode == 0:
        print("APK 上传成功")
    else:
        print("APK 上传失败: " + (result.stderr.strip()[:300] or f"exit {result.returncode}"))


def build(upload=True):
    jdk = find_jdk()
    sdk = ensure_sdk()
    build_tools = sdk / "build-tools" / BUILD_TOOLS
    android_jar = sdk / "platforms" / COMPILE_PLATFORM / "android.jar"
    aapt2 = binary(build_tools, "aapt2")
    zipalign = binary(build_tools, "zipalign")
    d8_jar = build_tools / "lib" / "d8.jar"
    apksigner_jar = build_tools / "lib" / "apksigner.jar"
    if not d8_jar.exists() or not apksigner_jar.exists():
        fail(f"build-tools 缺少 d8.jar / apksigner.jar: {build_tools / 'lib'}")
    java = jdk / "bin" / ("java.exe" if os.name == "nt" else "java")
    javac = jdk / "bin" / ("javac.exe" if os.name == "nt" else "javac")
    keytool = jdk / "bin" / ("keytool.exe" if os.name == "nt" else "keytool")

    env = os.environ.copy()
    env["JAVA_HOME"] = str(jdk)
    env["PATH"] = str(jdk / "bin") + os.pathsep + env.get("PATH", "")

    shutil.rmtree(BUILD, ignore_errors=True)
    (BUILD / "classes").mkdir(parents=True)
    (BUILD / "dex").mkdir(parents=True)

    stage_web()

    print("编译资源")
    compiled_res = BUILD / "resources.zip"
    run([aapt2, "compile", "--dir", RES, "-o", compiled_res], env)

    unsigned = BUILD / "app-unsigned.apk"
    run(
        [
            aapt2,
            "link",
            "-o",
            unsigned,
            "-I",
            android_jar,
            "--manifest",
            MANIFEST,
            "-R",
            compiled_res,
            "--auto-add-overlay",
            "-A",
            ASSETS,
            "--min-sdk-version",
            MIN_SDK,
            "--target-sdk-version",
            TARGET_SDK,
            "--version-code",
            VERSION_CODE,
            "--version-name",
            VERSION_NAME,
        ],
        env,
    )

    print("编译 Java")
    java_files = sorted(SRC.rglob("*.java"))
    if not java_files:
        fail("src/ 下没有 Java 源码")
    run(
        [javac, "-encoding", "UTF-8", "--release", "11", "-classpath", android_jar, "-d", BUILD / "classes"]
        + java_files,
        env,
    )

    print("转换 dex")
    class_files = sorted((BUILD / "classes").rglob("*.class"))
    run(
        [java, "-cp", d8_jar, "com.android.tools.r8.D8", "--lib", android_jar, "--min-api", MIN_SDK, "--output", BUILD / "dex"]
        + class_files,
        env,
    )
    dex = BUILD / "dex" / "classes.dex"
    if not dex.exists():
        fail("d8 没有产出 classes.dex")

    unsigned_with_dex = BUILD / "app-with-dex.apk"
    repack(unsigned, unsigned_with_dex, dex)

    aligned = BUILD / "app-aligned.apk"
    run([zipalign, "-f", "-p", "4", unsigned_with_dex, aligned], env)

    keystore = ROOT / "debug.keystore"
    if not keystore.exists():
        print("生成调试签名")
        run(
            [
                keytool,
                "-genkeypair",
                "-keystore",
                keystore,
                "-storepass",
                "android",
                "-keypass",
                "android",
                "-alias",
                "androiddebugkey",
                "-keyalg",
                "RSA",
                "-keysize",
                "2048",
                "-validity",
                "10000",
                "-dname",
                "CN=Android Debug,O=Android,C=US",
            ],
            env,
        )

    print("签名")
    apk = BUILD / OUT_NAME
    run(
        [
            java,
            "-jar",
            apksigner_jar,
            "sign",
            "--ks",
            keystore,
            "--ks-pass",
            "pass:android",
            "--key-pass",
            "pass:android",
            "--out",
            apk,
            aligned,
        ],
        env,
    )
    run([java, "-jar", apksigner_jar, "verify", apk], env)

    if upload:
        upload_apk(apk)
    else:
        print("跳过 APK 上传（--no-upload）")

    size = apk.stat().st_size / 1024
    print(f"\n完成: {apk}")
    print(f"大小: {size:.0f} KB")
    return apk


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Build the AGVmon Android shell APK")
    parser.add_argument("--no-upload", action="store_true", help="只构建，不上传云端更新服务器")
    args = parser.parse_args()
    build(upload=not args.no_upload)