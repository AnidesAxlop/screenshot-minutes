"""Capture sessions: the main one (endless) and additional ones (with a duration)."""

from __future__ import annotations

import logging
import re
import threading
import time
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

from . import capture
from .config import ImageSettings
from .i18n import t

log = logging.getLogger(__name__)

# Hooks called after each file is saved: hook(path, session).
# Future OCR processing (Tesseract) will plug in here - in a separate queue,
# so it does not slow down the captures themselves.
SavedHook = Callable[[Path, "CaptureSession"], None]

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def sanitize(text: str) -> str:
    return _INVALID_CHARS.sub("_", text).strip().rstrip(".")


@dataclass
class SessionSpec:
    name: str
    root: Path
    capture_mode: str
    interval: float                     # seconds
    folder_pattern: str
    file_pattern: str
    image_hq: ImageSettings
    image_lq: ImageSettings | None = None
    hq_every: int = 1
    duration: float | None = None       # seconds; None = endless
    description: str = ""
    skip_when_locked: bool = True


class CaptureSession(threading.Thread):
    def __init__(
        self,
        spec: SessionSpec,
        is_paused: Callable[[], bool],
        on_saved: list[SavedHook] | None = None,
        on_finished: Callable[["CaptureSession"], None] | None = None,
    ):
        super().__init__(name=f"session-{spec.name}", daemon=True)
        self.spec = spec
        self.is_paused = is_paused
        self.on_saved = on_saved if on_saved is not None else []
        self.on_finished = on_finished
        self._stop_event = threading.Event()
        self.started_at = datetime.now()
        self.ends_at = self.started_at + timedelta(seconds=spec.duration) if spec.duration else None
        self.count = 0
        self.skipped = 0
        self.errors = 0
        self.stopped_by_user = False
        self._lock_reason: str | None = None

    # --- control ---
    def stop(self, by_user: bool = True) -> None:
        self.stopped_by_user = by_user
        self._stop_event.set()

    @property
    def planned_count(self) -> int | None:
        if not self.spec.duration:
            return None
        return int(self.spec.duration // self.spec.interval)

    # --- paths ---
    def _target_path(self, now: datetime, img: ImageSettings) -> Path:
        desc = f" {sanitize(self.spec.description)}" if self.spec.description else ""
        folder = now.strftime(self.spec.folder_pattern).replace("{description}", desc)
        name = now.strftime(self.spec.file_pattern).replace("{description}", desc)
        return self.spec.root / folder / f"{name}{img.suffix}{img.extension}"

    # --- single screenshot ---
    def take_one(self) -> Path | None:
        if self.spec.skip_when_locked:
            reason = capture.lock_reason()
            if reason != self._lock_reason:  # log only state changes, not every skipped screenshot
                if reason:
                    log.info(t("log.session_paused_lock", name=self.spec.name, reason=reason))
                else:
                    log.info(t("log.session_resumed_lock", name=self.spec.name))
                self._lock_reason = reason
            if reason:
                self.skipped += 1
                return None
        use_hq = self.spec.image_lq is None or (self.count % self.spec.hq_every == 0)
        settings = self.spec.image_hq if use_hq else self.spec.image_lq
        now = datetime.now()
        img = capture.grab(self.spec.capture_mode)
        img = capture.process_image(img, settings)
        path = capture.save_image(img, self._target_path(now, settings), settings)
        self.count += 1
        log.debug(t("log.saved", name=self.spec.name, path=path))
        for hook in self.on_saved:
            try:
                hook(path, self)
            except Exception:
                log.exception(t("log.hook_error"))
        return path

    # --- loop ---
    def run(self) -> None:
        capture.lower_thread_priority()
        log.info(t("log.session_start", name=self.spec.name, interval=f"{self.spec.interval:g}",
                   duration=f"{self.spec.duration / 60:g} min" if self.spec.duration
                   else t("log.session_unlimited")))
        deadline = time.monotonic() + self.spec.duration if self.spec.duration else None
        next_at = time.monotonic()
        try:
            while not self._stop_event.is_set():
                if deadline is not None and time.monotonic() >= deadline:
                    break
                if self.is_paused():
                    self.skipped += 1
                else:
                    try:
                        self.take_one()
                    except Exception:
                        self.errors += 1
                        log.exception(t("log.capture_error", name=self.spec.name))
                next_at += self.spec.interval
                now = time.monotonic()
                if next_at < now:  # e.g. after sleep - do not catch up on missed ones
                    next_at = now + self.spec.interval
                wait = next_at - now
                if deadline is not None:
                    wait = min(wait, max(0.0, deadline - now))
                self._stop_event.wait(wait)
        finally:
            log.info(t("log.session_end", name=self.spec.name, count=self.count,
                       skipped=self.skipped, errors=self.errors))
            if self.on_finished:
                try:
                    self.on_finished(self)
                except Exception:
                    log.exception(t("log.finished_hook_error"))
