"""Loading the configuration from a TOML file."""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import i18n
from .i18n import t

CAPTURE_MODES = ("active_monitor", "active_window", "all_screens")
FORMATS = ("png", "jpg")


def app_dir() -> Path:
    """App folder: next to the EXE (when built) or next to the entry script."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def bundled_default_config() -> Path:
    """Default config.toml bundled with the app (also inside the EXE)."""
    base = Path(getattr(sys, "_MEIPASS", app_dir()))
    return base / "config.toml"


@dataclass
class ImageSettings:
    format: str = "png"
    scale: float = 1.0
    colors: int = 0
    suffix: str = ""
    jpeg_quality: int = 85
    png_compress_level: int = 6

    @property
    def extension(self) -> str:
        return ".jpg" if self.format == "jpg" else ".png"


@dataclass
class GeneralSettings:
    skip_when_locked: bool = True
    notifications: bool = True
    log_file: str = "screenshot_minutes.log"
    error_log: str = "error.log"
    folder_opener: str = ""
    language: str = ""  # "" = Windows UI language; "en", "pl"


@dataclass
class MainSettings:
    enabled: bool = True
    root: str = r"%USERPROFILE%\Pictures\Screenshot Minutes"
    interval_seconds: float = 60
    hq_every: int = 1
    capture: str = "active_monitor"
    folder_pattern: str = r"%Y%m\%Y%m%d"
    file_pattern: str = "%Y%m%d_%H%M_%S"
    hq: ImageSettings = field(default_factory=ImageSettings)
    lq: ImageSettings = field(
        default_factory=lambda: ImageSettings(scale=0.8, colors=16, suffix=" lq", jpeg_quality=70)
    )


@dataclass
class CustomSettings:
    root: str = r"%USERPROFILE%\Pictures\Screenshot Minutes\Custom"
    capture: str = "all_screens"
    default_interval_seconds: float = 5
    default_duration_minutes: float = 120
    folder_pattern: str = r"%Y%m\%Y%m%d{description}"
    file_pattern: str = "%Y%m%d_%H%M%S"
    session_log: str = "_screenshot.log"
    image: ImageSettings = field(default_factory=ImageSettings)


@dataclass
class Config:
    path: Path
    general: GeneralSettings = field(default_factory=GeneralSettings)
    main: MainSettings = field(default_factory=MainSettings)
    custom: CustomSettings = field(default_factory=CustomSettings)
    # Raw data - useful for future modules (e.g. [ocr]).
    raw: dict = field(default_factory=dict)


class ConfigError(Exception):
    pass


def _fill(obj, data: dict, section: str):
    """Copies values from the dict into the dataclass, checking types."""
    for key, value in data.items():
        if not hasattr(obj, key):
            raise ConfigError(t("config.unknown_key", section=section, key=key))
        current = getattr(obj, key)
        if isinstance(current, ImageSettings):
            if not isinstance(value, dict):
                raise ConfigError(t("config.not_section", section=f"{section}.{key}"))
            _fill(current, value, f"{section}.{key}")
            _validate_image(current, f"{section}.{key}")
            continue
        if isinstance(current, bool):
            if not isinstance(value, bool):
                raise ConfigError(t("config.not_bool", section=section, key=key))
        elif isinstance(current, (int, float)):
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ConfigError(t("config.not_number", section=section, key=key))
            value = type(current)(value) if isinstance(current, float) else int(value)
        elif isinstance(current, str) and not isinstance(value, str):
            raise ConfigError(t("config.not_text", section=section, key=key))
        setattr(obj, key, value)


def _validate_image(img: ImageSettings, section: str):
    img.format = img.format.lower().replace("jpeg", "jpg")
    if img.format not in FORMATS:
        raise ConfigError(t("config.format", section=section, options=", ".join(FORMATS)))
    if not 0.05 <= img.scale <= 4:
        raise ConfigError(t("config.scale", section=section))
    if img.colors < 0 or img.colors > 256:
        raise ConfigError(t("config.colors", section=section))
    if not 1 <= img.jpeg_quality <= 100:
        raise ConfigError(t("config.jpeg_quality", section=section))
    if not 0 <= img.png_compress_level <= 9:
        raise ConfigError(t("config.png_compress_level", section=section))


def ensure_config_file(path: Path) -> None:
    """If the configuration file is missing, creates it from the default template."""
    if path.exists():
        return
    template = bundled_default_config()
    if template.exists() and template.resolve() != path.resolve():
        shutil.copyfile(template, path)


def load_config(path: Path | None = None) -> Config:
    path = path or (app_dir() / "config.toml")
    ensure_config_file(path)
    cfg = Config(path=path)
    if not path.exists():
        return cfg  # defaults only
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(t("config.syntax", file=path.name, error=e)) from e

    cfg.raw = data
    for name in ("general", "main", "custom"):
        if name in data:
            _fill(getattr(cfg, name), data[name], name)

    # environment variables in paths, e.g. %USERPROFILE%
    cfg.main.root = os.path.expandvars(cfg.main.root)
    cfg.custom.root = os.path.expandvars(cfg.custom.root)
    for name, section in (("main", cfg.main), ("custom", cfg.custom)):
        if section.capture not in CAPTURE_MODES:
            raise ConfigError(t("config.capture", section=name, options=", ".join(CAPTURE_MODES)))
    if cfg.main.interval_seconds < 1:
        raise ConfigError(t("config.interval"))
    if cfg.main.hq_every < 1:
        raise ConfigError(t("config.hq_every"))
    cfg.general.language = cfg.general.language.strip().lower()
    if cfg.general.language and cfg.general.language not in i18n.available():
        raise ConfigError(t("config.language", options=", ".join(i18n.available())))
    return cfg


def peek_language(path: Path) -> str:
    """[general] language read without validating the rest, so that config errors can be shown
    in the chosen language. '' when the file is missing or unreadable."""
    try:
        with open(path, "rb") as f:
            value = tomllib.load(f).get("general", {}).get("language", "")
        return value if isinstance(value, str) else ""
    except (OSError, tomllib.TOMLDecodeError, AttributeError):
        return ""
