"""System tray app: main session, pause, additional sessions."""

from __future__ import annotations

import ctypes
import logging
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import messagebox, ttk

import pystray
from PIL import Image, ImageDraw

from . import APP_NAME, __version__, capture
from .config import Config, ConfigError, GeneralSettings, app_dir, load_config, peek_language
from .i18n import t
from .session import CaptureSession, SessionSpec, sanitize
from . import i18n

log = logging.getLogger(__name__)


# ----------------------------------------------------------------- icon
def make_icon(paused: bool, custom_running: bool) -> Image.Image:
    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    body = (120, 120, 120) if paused else (33, 115, 70)
    d.rounded_rectangle((4, 16, 60, 54), radius=8, fill=body)
    d.rectangle((20, 9, 38, 18), fill=body)
    d.ellipse((20, 22, 44, 46), fill=(255, 255, 255))
    d.ellipse((26, 28, 38, 40), fill=body)
    if paused:  # pause symbol
        d.rectangle((40, 36, 47, 62), fill=(230, 140, 0))
        d.rectangle((52, 36, 59, 62), fill=(230, 140, 0))
    elif custom_running:  # red "recording" dot
        d.ellipse((40, 38, 62, 60), fill=(220, 30, 30), outline=(255, 255, 255), width=2)
    return img


def capture_label(mode: str) -> str:
    return t(f"capture.{mode}")


def fmt_interval(seconds: float) -> str:
    return f"{seconds:g} s" if seconds < 60 else f"{seconds / 60:g} min"


# ----------------------------------------------------------- application
class App:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.lock = threading.RLock()
        self.paused = False
        self.pause_until: datetime | None = None
        self.main_session: CaptureSession | None = None
        self.custom_sessions: list[CaptureSession] = []
        self.saved_hooks: list = []  # place for future OCR
        self._custom_seq = 0
        self.ui_queue: queue.Queue = queue.Queue()

        self.root = tk.Tk()
        self.root.withdraw()
        # errors in tkinter dialogs and actions -> log (the EXE has no console)
        self.root.report_callback_exception = lambda et, ev, tb: log.error(
            t("log.ui_error"), exc_info=(et, ev, tb))
        self.root.title(APP_NAME)

        self.icon = pystray.Icon(
            "screenshot_minutes", make_icon(False, False), APP_NAME, menu=self._build_menu()
        )

    # -------------------------------------------------- state / pause
    def is_paused(self) -> bool:
        with self.lock:
            if self.paused and self.pause_until and datetime.now() >= self.pause_until:
                self.paused, self.pause_until = False, None
                self.ui_queue.put(("refresh", None))
                log.info(t("log.pause_timed_end"))
            return self.paused

    def pause(self, minutes: int | None) -> None:
        with self.lock:
            self.paused = True
            self.pause_until = datetime.now() + timedelta(minutes=minutes) if minutes else None
        log.info(t("log.paused_for", minutes=minutes) if minutes else t("log.paused"))
        self.refresh()

    def resume(self) -> None:
        with self.lock:
            self.paused, self.pause_until = False, None
        log.info(t("log.resumed"))
        self.refresh()

    def toggle_pause(self) -> None:
        self.resume() if self.paused else self.pause(None)

    # -------------------------------------------------- sessions
    def start_main(self) -> None:
        m = self.cfg.main
        if not m.enabled:
            log.info(t("log.main_disabled"))
            return
        spec = SessionSpec(
            name="main",
            root=Path(m.root),
            capture_mode=m.capture,
            interval=m.interval_seconds,
            folder_pattern=m.folder_pattern,
            file_pattern=m.file_pattern,
            image_hq=m.hq,
            image_lq=m.lq if m.hq_every > 1 else None,
            hq_every=m.hq_every,
            skip_when_locked=self.cfg.general.skip_when_locked,
        )
        self.main_session = CaptureSession(spec, self.is_paused, self.saved_hooks)
        self.main_session.start()

    def stop_main(self) -> None:
        if self.main_session:
            self.main_session.stop()
            self.main_session.join(timeout=10)
            self.main_session = None

    def start_custom(self, interval: float, duration_min: float, description: str,
                     capture_mode: str | None = None) -> None:
        c = self.cfg.custom
        capture_mode = capture_mode or c.capture
        self._custom_seq += 1
        spec = SessionSpec(
            name=f"custom-{self._custom_seq}",
            root=Path(c.root),
            capture_mode=capture_mode,
            interval=interval,
            folder_pattern=c.folder_pattern,
            file_pattern=c.file_pattern,
            image_hq=c.image,
            duration=duration_min * 60,
            description=description,
            skip_when_locked=self.cfg.general.skip_when_locked,
        )
        s = CaptureSession(spec, self.is_paused, self.saved_hooks, on_finished=self._custom_finished)
        with self.lock:
            self.custom_sessions.append(s)
        self._session_log(
            spec, t("session_log.start", interval=f"{interval:g}", count=s.planned_count,
                    duration=f"{duration_min:g}", scope=capture_label(capture_mode))
                  + (f" - {description}" if description else "")
        )
        s.start()
        self.notify(t("notify.custom_started", interval=f"{interval:g}", duration=f"{duration_min:g}",
                      scope=capture_label(capture_mode))
                    + (f"\n{description}" if description else ""))
        self.refresh()

    def _custom_finished(self, s: CaptureSession) -> None:
        with self.lock:
            if s in self.custom_sessions:
                self.custom_sessions.remove(s)
        how = "stopped" if s.stopped_by_user else "finished"
        self._session_log(s.spec, t(f"session_log.{how}", count=s.count))
        self.notify(t(f"notify.custom_{how}", count=s.count)
                    + (f" ({s.spec.description})" if s.spec.description else ""))
        self.ui_queue.put(("refresh", None))

    def _session_log(self, spec: SessionSpec, text: str) -> None:
        if not self.cfg.custom.session_log:
            return
        try:
            spec.root.mkdir(parents=True, exist_ok=True)
            # 'mbcs' = the system ANSI code page (compatible with logs written by Windows scripts)
            with open(spec.root / self.cfg.custom.session_log, "a", encoding="mbcs", errors="replace") as f:
                f.write(f"{datetime.now():%Y%m%d_%H%M%S} {text}\n")
        except OSError:
            log.exception(t("log.session_log_failed"))

    def stop_custom(self, s: CaptureSession) -> None:
        s.stop(by_user=True)

    # -------------------------------------------------- menu
    def _status_text(self) -> str:
        with self.lock:
            if self.paused:
                if self.pause_until:
                    return t("status.paused_until", time=f"{self.pause_until:%H:%M}")
                return t("status.paused")
            if not self.main_session:
                return t("status.main_disabled")
            return t("status.active", interval=fmt_interval(self.cfg.main.interval_seconds))

    def _build_menu(self) -> pystray.Menu:
        def action(fn, *args):
            # calls from the tray icon thread are handed over to the UI thread
            return lambda icon, item: self.ui_queue.put(("call", (fn, args)))

        items = [
            pystray.MenuItem(f"{APP_NAME} {__version__}", None, enabled=False),
            pystray.MenuItem(self._status_text(), None, enabled=False),
            pystray.Menu.SEPARATOR,
        ]
        if self.paused:
            items.append(pystray.MenuItem(t("menu.resume"), action(self.resume), default=True))
        else:
            items.append(pystray.MenuItem(t("menu.pause"), action(self.pause, None), default=True))
            items.append(pystray.MenuItem(t("menu.pause_for"), pystray.Menu(
                pystray.MenuItem(t("menu.pause_15m"), action(self.pause, 15)),
                pystray.MenuItem(t("menu.pause_30m"), action(self.pause, 30)),
                pystray.MenuItem(t("menu.pause_1h"), action(self.pause, 60)),
                pystray.MenuItem(t("menu.pause_2h"), action(self.pause, 120)),
            )))
        items.append(pystray.Menu.SEPARATOR)
        items.append(pystray.MenuItem(t("menu.new_custom"), action(self.show_custom_dialog)))
        with self.lock:
            sessions = list(self.custom_sessions)
        for s in sessions:
            label = t("menu.stop_custom", scope=capture_label(s.spec.capture_mode),
                      interval=f"{s.spec.interval:g}", end=f"{s.ends_at:%H:%M}")
            if s.spec.description:
                label += f" – {s.spec.description}"
            items.append(pystray.MenuItem(label, action(self.stop_custom, s)))
        items += [
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("menu.open_main_folder"), action(self.open_folder, Path(self.cfg.main.root))),
            pystray.MenuItem(t("menu.open_custom_folder"), action(self.open_folder, Path(self.cfg.custom.root))),
            pystray.MenuItem(t("menu.edit_config"), action(self.open_path, self.cfg.path)),
            pystray.MenuItem(t("menu.reload_config"), action(self.reload_config)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("menu.quit"), action(self.quit)),
        ]
        return pystray.Menu(*items)

    def refresh(self) -> None:
        """Refreshes the icon, tooltip and menu (call from the UI thread)."""
        with self.lock:
            paused, custom = self.paused, bool(self.custom_sessions)
        self.icon.icon = make_icon(paused, custom)
        tip = f"{APP_NAME} – {self._status_text()}"
        if custom:
            tip += "\n" + t("status.custom_count", count=len(self.custom_sessions))
        self.icon.title = tip[:127]
        self.icon.menu = self._build_menu()
        self.icon.update_menu()

    def notify(self, text: str) -> None:
        if self.cfg.general.notifications:
            try:
                self.icon.notify(text, APP_NAME)
            except Exception:
                log.debug(t("log.notify_failed"), exc_info=True)

    # -------------------------------------------------- actions
    def open_folder(self, path: Path) -> None:
        """Opens a folder with Explorer or the program from [general] folder_opener."""
        try:
            path.mkdir(parents=True, exist_ok=True)
            cmd = self.cfg.general.folder_opener.strip()
            if not cmd:
                os.startfile(path)
                return
            folder = str(path).rstrip("\\")
            cmd = cmd.replace("{path}", folder) if "{path}" in cmd else f'{cmd} "{folder}"'
            log.info(t("log.open_folder_cmd", cmd=cmd))
            subprocess.Popen(cmd, close_fds=True)  # Windows: CreateProcess with the whole command line
        except OSError as e:
            log.error(t("log.open_failed", path=path, error=e))
            messagebox.showerror(APP_NAME, t("message.cannot_open", path=path, error=e) + "\n\n"
                                 + t("message.check_folder_opener"))

    def open_path(self, path: Path) -> None:
        try:
            try:
                os.startfile(path)
            except OSError:  # no file association for .toml
                subprocess.Popen(["notepad.exe", str(path)])
        except OSError as e:
            log.error(t("log.open_failed", path=path, error=e))
            messagebox.showerror(APP_NAME, t("message.cannot_open", path=path, error=e))

    def reload_config(self) -> None:
        try:
            new_cfg = load_config(self.cfg.path)
        except ConfigError as e:
            log.error(t("log.config_not_loaded", error=e))
            messagebox.showerror(APP_NAME, t("message.config_not_loaded", error=e))
            return
        self.cfg = new_cfg
        i18n.init(new_cfg.general.language)
        setup_logging(new_cfg)
        self.stop_main()
        self.start_main()
        log.info(t("log.config_reloaded"))
        self.notify(t("notify.config_reloaded"))
        self.refresh()

    def show_custom_dialog(self) -> None:
        CustomSessionDialog(self)

    def quit(self) -> None:
        with self.lock:
            sessions = list(self.custom_sessions)
        if sessions and not messagebox.askyesno(
            APP_NAME, t("message.quit_confirm", count=len(sessions))
        ):
            return
        for s in sessions:
            s.stop(by_user=True)
        self.stop_main()
        for s in sessions:
            s.join(timeout=5)
        self.icon.stop()
        self.root.quit()

    # -------------------------------------------------- loop
    def _poll(self) -> None:
        try:
            while True:
                kind, payload = self.ui_queue.get_nowait()
                if kind == "call":
                    fn, args = payload
                    try:
                        fn(*args)
                    except Exception:
                        log.exception(t("log.menu_action_error"))
                elif kind == "refresh":
                    self.refresh()
        except queue.Empty:
            pass
        self.is_paused()  # checks whether a timed pause has ended
        self.root.after(250, self._poll)

    def run(self) -> None:
        threading.Thread(target=self.icon.run, name="tray", daemon=True).start()
        self.start_main()
        self.root.after(500, self.refresh)
        self.root.after(250, self._poll)
        log.info(t("log.started", app=APP_NAME, version=__version__, path=self.cfg.path, language=i18n.current))
        self.root.mainloop()


# ------------------------------------------------- additional session dialog
class InputError(ValueError):
    """Invalid value in the dialog, with a message ready to show."""


class CustomSessionDialog:
    def __init__(self, app: App):
        self.app = app
        c = app.cfg.custom
        top = self.top = tk.Toplevel(app.root)
        top.title(t("dialog.title"))
        top.resizable(False, False)
        top.attributes("-topmost", True)

        frm = ttk.Frame(top, padding=14)
        frm.grid()
        self.v_int = tk.StringVar(value=f"{c.default_interval_seconds:g}")
        self.v_dur = tk.StringVar(value=f"{c.default_duration_minutes:g}")
        self.v_desc = tk.StringVar()
        self.v_info = tk.StringVar()
        self.v_mode = tk.StringVar(value=c.capture)

        ttk.Label(frm, text=t("dialog.interval")).grid(row=0, column=0, sticky="w", pady=3)
        e1 = ttk.Entry(frm, textvariable=self.v_int, width=10)
        e1.grid(row=0, column=1, sticky="w")
        ttk.Label(frm, text=t("dialog.duration")).grid(row=1, column=0, sticky="w", pady=3)
        ttk.Entry(frm, textvariable=self.v_dur, width=10).grid(row=1, column=1, sticky="w")
        ttk.Label(frm, text=t("dialog.description")).grid(row=2, column=0, sticky="w", pady=3)
        ttk.Entry(frm, textvariable=self.v_desc, width=32).grid(row=2, column=1, sticky="w")
        ttk.Label(frm, text=t("dialog.scope")).grid(row=3, column=0, sticky="nw", pady=3)
        modes = ttk.Frame(frm)
        modes.grid(row=3, column=1, sticky="w", pady=3)
        for i, mode in enumerate(("all_screens", "active_monitor", "active_window")):
            ttk.Radiobutton(modes, text=capture_label(mode), value=mode, variable=self.v_mode).grid(
                row=i, column=0, sticky="w")
        ttk.Label(frm, textvariable=self.v_info, foreground="#555").grid(
            row=4, column=0, columnspan=2, sticky="w", pady=(8, 4))
        ttk.Label(frm, text=t("dialog.save_to", path=c.root), foreground="#555").grid(
            row=5, column=0, columnspan=2, sticky="w")

        btns = ttk.Frame(frm)
        btns.grid(row=6, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(btns, text=t("dialog.start"), command=self.ok).grid(row=0, column=0, padx=4)
        ttk.Button(btns, text=t("dialog.cancel"), command=top.destroy).grid(row=0, column=1)

        for v in (self.v_int, self.v_dur, self.v_desc):
            v.trace_add("write", lambda *_: self._update_info())
        self._update_info()
        top.bind("<Return>", lambda e: self.ok())
        top.bind("<Escape>", lambda e: top.destroy())
        top.update_idletasks()
        w, h = top.winfo_width(), top.winfo_height()
        top.geometry(f"+{(top.winfo_screenwidth() - w) // 2}+{(top.winfo_screenheight() - h) // 3}")
        top.focus_force()
        e1.focus_set()
        e1.select_range(0, "end")

    def _values(self):
        interval = float(self.v_int.get().replace(",", "."))
        duration = float(self.v_dur.get().replace(",", "."))
        if interval < 0.5:
            raise InputError(t("dialog.interval_too_short"))
        if duration <= 0:
            raise InputError(t("dialog.duration_not_positive"))
        return interval, duration, sanitize(self.v_desc.get())

    def _update_info(self):
        try:
            interval, duration, _ = self._values()
            end = datetime.now() + timedelta(minutes=duration)
            self.v_info.set(t("dialog.info", count=int(duration * 60 // interval), end=f"{end:%H:%M}"))
        except ValueError:
            self.v_info.set(t("dialog.invalid_numbers"))

    def ok(self):
        try:
            interval, duration, desc = self._values()
        except ValueError as e:
            msg = str(e) if isinstance(e, InputError) else t("dialog.invalid_numbers")
            messagebox.showerror(t("dialog.title"), msg, parent=self.top)
            return
        self.top.destroy()
        self.app.start_custom(interval, duration, desc, self.v_mode.get())


# ----------------------------------------------------------- start
_handlers: list[logging.Handler] = []
LOG_FORMAT = "%(asctime)s %(levelname)s %(threadName)s: %(message)s"


def _resolve(name: str) -> Path:
    path = Path(name)
    return path if path.is_absolute() else app_dir() / path


def _file_handler(path: Path, level: int, delay: bool) -> tuple[logging.Handler | None, str | None]:
    """Log file at the given location (the app folder by default). No fallback folders."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if delay:  # check write access without creating the file
            probe = path.with_name(path.name + ".probe")
            probe.touch(); probe.unlink()
        h = RotatingFileHandler(path, maxBytes=1_000_000, backupCount=3, encoding="utf-8", delay=delay)
        h.setLevel(level)
        h.setFormatter(logging.Formatter(LOG_FORMAT))
        return h, None
    except OSError as e:
        return None, t("message.log_unwritable", path=path, error=e)


def setup_logging(cfg: Config | None = None) -> list[str]:
    """General log (INFO+) and a separate error.log (WARNING+, created on the first error)."""
    general = cfg.general if cfg else GeneralSettings()
    root = logging.getLogger()
    for h in _handlers:
        root.removeHandler(h)
        h.close()
    _handlers.clear()
    problems = []
    for name, level, delay in ((general.log_file, logging.INFO, False),
                               (general.error_log, logging.WARNING, True)):
        if not name:
            continue
        h, problem = _file_handler(_resolve(name), level, delay)
        if problem:
            problems.append(problem)
        if h:
            _handlers.append(h)
    if not _handlers and sys.stderr:
        _handlers.append(logging.StreamHandler())
    for h in _handlers:
        root.addHandler(h)
    root.setLevel(logging.INFO)
    logging.captureWarnings(True)
    for p in problems:
        log.warning(p)  # goes to the other log if that one works
    return problems


def _install_excepthooks() -> None:
    """Unhandled exceptions (main thread and other threads) -> log."""
    def hook(et, ev, tb):
        log.critical(t("log.unhandled"), exc_info=(et, ev, tb))
    sys.excepthook = hook
    threading.excepthook = lambda a: log.critical(
        t("log.unhandled_thread", thread=a.thread.name if a.thread else "?"),
        exc_info=(a.exc_type, a.exc_value, a.exc_traceback))


def single_instance() -> object | None:
    """Named mutex - prevents running two instances."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    handle = k32.CreateMutexW(None, False, "Local\\ScreenshotMinutes_SingleInstance")
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        return None
    return handle


def main() -> None:
    capture.set_dpi_awareness()
    cfg_path = None
    if "--config" in sys.argv[1:-1]:
        cfg_path = Path(sys.argv[sys.argv.index("--config") + 1]).resolve()
    # language before the configuration is validated, so that its errors are shown in that language
    i18n.init(peek_language(cfg_path or app_dir() / "config.toml"))
    mutex = single_instance()
    if mutex is None:
        r = tk.Tk(); r.withdraw()
        messagebox.showinfo(APP_NAME, t("message.already_running", app=APP_NAME))
        return
    _install_excepthooks()
    try:
        cfg = load_config(cfg_path)
    except ConfigError as e:
        setup_logging(None)  # default log paths, because the configuration cannot be read
        log.error(t("log.config_error_startup", error=e))
        r = tk.Tk(); r.withdraw()
        messagebox.showerror(APP_NAME, t("message.config_error", error=e))
        return
    i18n.init(cfg.general.language)
    problems = setup_logging(cfg)
    if problems:
        r = tk.Tk(); r.withdraw()
        messagebox.showwarning(APP_NAME, "\n\n".join(problems) + "\n\n" + t("message.continue_without_log"))
        r.destroy()
    try:
        App(cfg).run()
    except Exception:
        log.exception(t("log.critical"))
        raise
