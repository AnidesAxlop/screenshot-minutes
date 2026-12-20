"""Builds ScreenshotMinutes.exe (only when the code has changed) and copies it to the production folder.

Usage:
    python deploy.py                 # build if needed and deploy to the folder from deploy.toml
    python deploy.py --target C:\\X   # a different production folder
    python deploy.py --build-only    # build only (app\\dist)
    python deploy.py --force-build   # build even without changes
    python deploy.py --no-pause      # do not wait for Enter at the end (e.g. in scripts)

At the end the window waits for Enter, so the output (e.g. the list of new settings) does not disappear
when the script is started by double-click.

Deployment rules:
- config.toml in the production folder is NEVER overwritten. If it is missing, the default one is copied.
  If it exists, only new settings are added (with the default value and a comment); your lines stay
  unchanged. A config.toml.bak is made first, and an invalid result is rolled back.
- Every run is logged to deploy.log in the project folder.
- If the app is running, its EXE is renamed to *.old.exe (Windows allows renaming a running file)
  and the new EXE takes its place. The new version starts after the app is restarted.
- Logs and other files in the production folder are left untouched.
"""

from __future__ import annotations

import argparse
import builtins
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
APP = ROOT / "app"
DIST = APP / "dist"
BUILD = APP / "build"
EXE_NAME = "ScreenshotMinutes.exe"
EXE = DIST / EXE_NAME
STAMP = DIST / "build_stamp.json"
DEPLOY_CFG = ROOT / "deploy.toml"
DEPLOY_LOG = ROOT / "deploy.log"

_log_lines: list[str] = []


def print(*args, **kwargs):  # noqa: A001 - everything shown in the console also goes to deploy.log
    builtins.print(*args, **kwargs)
    _log_lines.append(" ".join(str(a) for a in args))


def write_deploy_log(code: int) -> None:
    try:
        with open(DEPLOY_LOG, "a", encoding="utf-8") as f:
            f.write(f"=== {datetime.now():%Y-%m-%d %H:%M:%S} deploy.py {' '.join(sys.argv[1:])}\n")
            for line in _log_lines:
                f.write(f"    {line}\n")
            f.write(f"    -> {'OK' if code == 0 else 'BŁĄD'} (kod {code})\n\n")
    except OSError as e:
        builtins.print(f"UWAGA: nie udało się zapisać {DEPLOY_LOG.name}: {e}")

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
        return True, "brak EXE"
    try:
        stamp = json.loads(STAMP.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True, "brak informacji o poprzedniej budowie"
    if stamp.get("sources") != sources_hash():
        return True, "kod zmienił się od ostatniej budowy"
    return False, f"EXE {stamp.get('version')} jest aktualny"


def build() -> None:
    print(f"Budowanie EXE w wersji {app_version()}...")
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
    print(f"Zbudowano: {EXE}")


_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_.\-]+)\s*\]\s*(#.*)?$")
_KEYLINE = re.compile(r"^\s*([A-Za-z0-9_\-]+)\s*=")


def _template_entries(lines: list[str]) -> dict[str, tuple[str, list[str]]]:
    """Map 'section.key' -> (section, lines: comments right above the key + the key line)."""
    entries, section, comments = {}, "", []
    for line in lines:
        if m := _HEADER.match(line):
            section, comments = m.group(1), []
        elif line.lstrip().startswith("#"):
            comments.append(line)
        elif m := _KEYLINE.match(line):
            full = f"{section}.{m.group(1)}" if section else m.group(1)
            entries[full] = (section, comments + [line])
            comments = []
        else:
            comments = []
    return entries


def _flatten(d: dict, prefix: str = "") -> dict:
    out = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        out.update(_flatten(v, key + ".") if isinstance(v, dict) else {key: v})
    return out


def merge_config(target_cfg: Path) -> None:
    """Adds the settings that are missing from the production config.toml.

    Existing lines are left untouched - new ones are only inserted at the end of the right section
    (or with a whole new section at the end of the file). A config.toml.bak is made first;
    if the result were invalid, the file is restored.
    """
    template_text = (APP / "config.toml").read_text(encoding="utf-8")
    raw = target_cfg.read_bytes()
    try:
        text = raw.decode("utf-8")
        new_keys = _flatten(tomllib.loads(template_text))
        cur = _flatten(tomllib.loads(text))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        print(f"UWAGA: produkcyjny config.toml nie daje się odczytać ({e}) - nic nie dopisano.")
        return
    missing = [k for k in new_keys if k not in cur]
    if not missing:
        print("config.toml: wszystkie ustawienia są na miejscu.")
        return

    nl = "\r\n" if "\r\n" in text else "\n"
    lines = text.splitlines()
    entries = _template_entries(template_text.splitlines())
    tag = f"# added by deploy.py ({app_version()}, {datetime.now():%Y-%m-%d})"

    def section_end(name: str) -> int | None:
        """Index before which to insert new lines in the section (after its last non-empty line)."""
        start = None
        for i, line in enumerate(lines):
            m = _HEADER.match(line)
            if m and m.group(1) == name:
                start = i
            elif m and start is not None:
                end = i
                break
        else:
            end = len(lines)
        if start is None:
            return None
        # skip blank lines and the comment block that belongs to the next section's header
        while end > start + 1 and (not lines[end - 1].strip() or lines[end - 1].lstrip().startswith("#")):
            end -= 1
        return end

    added, new_sections = [], {}
    for key in missing:
        if key not in entries:
            print(f"UWAGA: nie znaleziono wzoru dla {key} - pomijam.")
            continue
        section, block = entries[key]
        pos = section_end(section) if section else None
        if section and pos is None:
            new_sections.setdefault(section, []).extend(block)
        else:
            if pos is None:  # key without a section: before the first section
                pos = next((i for i, l in enumerate(lines) if _HEADER.match(l)), len(lines))
            lines[pos:pos] = [tag, *block]
        added.append(key)
    for section, block in new_sections.items():
        lines += ["", tag, f"[{section}]", *block]

    backup = target_cfg.with_name(target_cfg.name + ".bak")
    shutil.copy2(target_cfg, backup)
    target_cfg.write_bytes((nl.join(lines) + nl).encode("utf-8"))
    try:
        merged = _flatten(tomllib.loads(target_cfg.read_text(encoding="utf-8")))
        if any(merged.get(k) != v for k, v in cur.items()) or any(k not in merged for k in added):
            raise ValueError("wynik nie zgadza się z oczekiwanym")
    except (tomllib.TOMLDecodeError, ValueError) as e:
        shutil.copy2(backup, target_cfg)
        print(f"BŁĄD dopisywania do config.toml ({e}) - przywrócono oryginał. Dopisz ręcznie: {', '.join(added)}")
        return
    print(f"config.toml: dopisano {len(added)} nowych ustawień z wartościami domyślnymi "
          f"(kopia poprzedniej wersji: {backup.name}):")
    for k in added:
        print(f"  + {k} = {new_keys[k]!r}")


def deploy(target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    dest = target / EXE_NAME

    # clean up old copies from previous deployments (if they are no longer running)
    for old in target.glob(f"{EXE.stem}-*.old.exe"):
        try:
            old.unlink()
        except OSError:
            pass

    restart_needed = False
    if dest.exists():
        try:
            dest.unlink()
        except PermissionError:  # the EXE is running - rename it
            n = 1
            while (old := target / f"{EXE.stem}-{n}.old.exe").exists():
                n += 1
            dest.rename(old)
            restart_needed = True
            print(f"Aplikacja działa - dotychczasowy EXE przemianowano na {old.name}")
    shutil.copy2(EXE, dest)
    print(f"Wdrożono {EXE_NAME} {app_version()} do {target}")

    cfg = target / "config.toml"
    if not cfg.exists():
        shutil.copy2(APP / "config.toml", cfg)
        print("Skopiowano domyślny config.toml - sprawdź w nim ścieżki.")
    else:
        merge_config(cfg)

    if restart_needed:
        print("Zamknij aplikację (Zakończ w menu) i uruchom ją ponownie, żeby ruszyła nowa wersja.")


def target_from_config() -> Path | None:
    if not DEPLOY_CFG.exists():
        return None
    data = tomllib.loads(DEPLOY_CFG.read_text(encoding="utf-8"))
    value = str(data.get("target", "")).strip()
    return Path(value) if value else None


def main() -> int:
    ap = argparse.ArgumentParser(description="Budowa i wdrożenie Screenshot Minutes")
    ap.add_argument("--target", type=Path, help="folder produkcyjny (domyślnie z deploy.toml)")
    ap.add_argument("--build-only", action="store_true", help="tylko zbuduj EXE")
    ap.add_argument("--force-build", action="store_true", help="buduj nawet bez zmian w kodzie")
    ap.add_argument("--no-pause", action="store_true",
                    help="nie czekaj na Enter na końcu (domyślnie okno czeka, żeby wynik nie zniknął)")
    args = ap.parse_args()

    needed, reason = build_needed()
    if needed or args.force_build:
        print(f"Budowa: {reason if needed else 'wymuszona'}")
        build()
    else:
        print(f"Budowa pominięta: {reason}")

    if args.build_only:
        return 0
    target = args.target or target_from_config()
    if not target:
        hint = "" if DEPLOY_CFG.exists() else f" (skopiuj {DEPLOY_CFG.name}.example jako {DEPLOY_CFG.name})"
        print(f"Nie podano folderu produkcyjnego. Uzupełnij 'target' w {DEPLOY_CFG.name}{hint} albo użyj --target.")
        return 1
    try:
        deploy(target.resolve())
    except OSError as e:
        print(f"BŁĄD wdrożenia: {e}")
        return 1
    return 0


if __name__ == "__main__":
    pause = "--no-pause" not in sys.argv
    try:
        code = main()
    except subprocess.CalledProcessError as e:
        print(f"BŁĄD budowy (kod {e.returncode}) - szczegóły powyżej.")
        code = 1
    except Exception as e:  # so that on double-click the error does not vanish with the window
        print(f"BŁĄD: {e!r}")
        code = 1
    write_deploy_log(code)
    if pause:
        input("\nNaciśnij Enter, aby zamknąć okno...")
    sys.exit(code)
