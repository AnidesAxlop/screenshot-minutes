"""Builds app\\dist\\ScreenshotMinutes.exe with PyInstaller - only when the code has changed.

Usage:
    python build.py            # build if the sources changed since the last build
    python build.py --force    # build anyway

The decision is based on a hash of the source files stored in app\\dist\\build_stamp.json.
Also used by the GitHub release workflow (.github/workflows/release.yml).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
DIST = APP / "dist"
BUILD = APP / "build"
EXE_NAME = "ScreenshotMinutes.exe"
EXE = DIST / EXE_NAME
STAMP = DIST / "build_stamp.json"

# Files the EXE content depends on.
SOURCES = [
    APP / "ScreenshotMinutes.pyw",
    APP / "config.toml",
    APP / "icon.ico",
    APP / "requirements.txt",
    *sorted((APP / "screenshot_minutes").glob("*.py")),
    *sorted((APP / "screenshot_minutes" / "locales").glob("*.toml")),
]


def app_version() -> str:
    text = (APP / "screenshot_minutes" / "__init__.py").read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*"([^"]+)"', text)
    return m.group(1) if m else "?"


def sources_hash() -> str:
    h = hashlib.sha256()
    for p in SOURCES:
        h.update(p.relative_to(APP).as_posix().encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def build_needed() -> tuple[bool, str]:
    if not EXE.exists():
        return True, "no EXE yet"
    try:
        stamp = json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True, "no record of the previous build"
    if stamp.get("sources") != sources_hash():
        return True, "the code has changed since the last build"
    return False, f"EXE {stamp.get('version')} is up to date"


def build(log: Callable[[str], None] = print) -> None:
    log(f"Building EXE version {app_version()}...")
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", str(APP / "requirements.txt"),
                    "pyinstaller"], check=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", EXE.stem,
        "--icon", str(APP / "icon.ico"),
        "--add-data", f"{APP / 'config.toml'};.",
        "--add-data", f"{APP / 'screenshot_minutes' / 'locales'};screenshot_minutes/locales",
        "--distpath", str(DIST), "--workpath", str(BUILD), "--specpath", str(BUILD),
        str(APP / "ScreenshotMinutes.pyw"),
    ], check=True, cwd=APP)
    STAMP.write_text(json.dumps({"version": app_version(), "sources": sources_hash()}, indent=2),
                     encoding="utf-8")
    log(f"Built: {EXE}")


def ensure_built(force: bool = False, log: Callable[[str], None] = print) -> None:
    needed, reason = build_needed()
    if needed or force:
        log(f"Build: {reason if needed else 'forced'}")
        build(log)
    else:
        log(f"Build skipped: {reason}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Build ScreenshotMinutes.exe")
    ap.add_argument("--force", action="store_true", help="build even if the code has not changed")
    args = ap.parse_args()
    try:
        ensure_built(args.force)
    except subprocess.CalledProcessError as e:
        print(f"Build FAILED (exit code {e.returncode}) - see the output above.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
