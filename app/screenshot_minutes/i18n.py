"""Localization: user-visible texts are looked up by key in locales/<language>.toml.

Usage: ``t("menu.pause")`` or ``t("notify.custom_finished", count=5)`` (str.format placeholders).
Missing keys fall back to English, then to the key itself, so a missing translation never crashes the app.
"""

from __future__ import annotations

import ctypes
import logging
import tomllib
from pathlib import Path

log = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
FALLBACK = "en"

_strings: dict[str, str] = {}
_fallback: dict[str, str] = {}
current = FALLBACK

# Windows primary language IDs -> locale codes (only languages that have a dictionary are used)
_LANGID_TO_CODE = {0x09: "en", 0x15: "pl"}


def available() -> list[str]:
    return sorted(p.stem for p in LOCALES_DIR.glob("*.toml"))


def system_language() -> str:
    """Windows UI language as a locale code, e.g. 'pl'; English when there is no dictionary for it."""
    try:
        langid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
        code = _LANGID_TO_CODE.get(langid & 0x3FF, FALLBACK)
    except (AttributeError, OSError):
        code = FALLBACK
    return code if code in available() else FALLBACK


def _flatten(d: dict, prefix: str = "") -> dict[str, str]:
    out: dict[str, str] = {}
    for k, v in d.items():
        key = f"{prefix}{k}"
        if isinstance(v, dict):
            out.update(_flatten(v, key + "."))
        else:
            out[key] = str(v)
    return out


def _load(code: str) -> dict[str, str]:
    with open(LOCALES_DIR / f"{code}.toml", "rb") as f:
        return _flatten(tomllib.load(f))


def init(language: str = "") -> str:
    """Selects the language ('' = Windows UI language). Returns the code actually used."""
    global _strings, _fallback, current
    code = (language or "").strip().lower() or system_language()
    if code not in available():
        log.warning("Unknown language '%s', using '%s'", code, FALLBACK)
        code = FALLBACK
    _fallback = _load(FALLBACK)
    _strings = _fallback if code == FALLBACK else _load(code)
    current = code
    return code


def t(key: str, **params) -> str:
    """Text for the key in the current language, with {placeholders} filled in."""
    if not _fallback:
        init()
    text = _strings.get(key) or _fallback.get(key) or key
    if params:
        try:
            return text.format(**params)
        except (KeyError, IndexError, ValueError):
            log.warning("Bad placeholders in text '%s'", key)
    return text
