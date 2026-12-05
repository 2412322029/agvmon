#!/usr/bin/env python3
"""Create web/dist/version.json and web/dist/agvmon-web.zip for in-app updates.

Runs automatically after the frontend build (web/package.json 的 postbuild)；
也可以手动执行：
    cd web && npm run build
    python mobile/pack_web.py
"""

import hashlib
import json
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DIST = ROOT.parent / "web" / "dist"
ZIP_NAME = "agvmon-web.zip"
VERSION_FILE = "version.json"


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    if not (DIST / "index.html").is_file():
        print("error: 找不到 web/dist/index.html，请先在 web/ 下执行 npm run build", file=sys.stderr)
        return 1

    for name in (ZIP_NAME, VERSION_FILE):
        old = DIST / name
        if old.exists():
            old.unlink()

    files = sorted(path for path in DIST.rglob("*") if path.is_file())
    with zipfile.ZipFile(DIST / ZIP_NAME, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in files:
            archive.write(path, path.relative_to(DIST).as_posix())

    digest = sha256(DIST / ZIP_NAME)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    try:
        commit = subprocess.check_output(
            ["git", "-C", str(ROOT.parent), "rev-parse", "--short", "HEAD"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except Exception:
        commit = "nogit"
    version = f"{stamp}-{commit}"

    info = {
        "version": version,
        "sha256": digest,
        "zip": ZIP_NAME,
        "size": (DIST / ZIP_NAME).stat().st_size,
        "built_at": datetime.now(timezone.utc).isoformat(),
    }
    (DIST / VERSION_FILE).write_text(json.dumps(info, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"web bundle {version} ({info['size'] // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())