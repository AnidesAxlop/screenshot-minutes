# Changelog

All notable changes to this project. The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and the project follows [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- GitHub Actions workflow: pushing a `vX.Y.Z` tag builds the EXE and attaches it to the GitHub release.
- README: Download section with a link to the latest release.
- `build.py`: builds the EXE only when the code has changed (used by `build_exe.bat` and the release workflow).

### Removed
- `deploy.py` and `deploy.toml.example` are no longer in the repository: deploying to a local production
  folder is a personal workflow, not needed by anyone who downloads the app.

## [0.5.0] - 2026-12-20

### Added
- Interface language: `language` in `[general]` (`'en'`, `'pl'`, empty = the Windows display language).
  All interface texts (menu, dialogs, notifications, messages, configuration errors, log entries) come from
  the dictionaries `locales\en.toml` and `locales\pl.toml`; the code refers to them by key.
- `deploy.py` in the root folder: builds the EXE only when the code has changed and copies it to the production
  folder from `deploy.toml`. Works even while the app is running.
  `app\build_exe.bat` now runs `deploy.py --build-only`.
- `deploy.py` adds missing new settings with default values to the production `config.toml`
  without changing existing ones (`config.toml.bak` backup, rollback if the result is invalid).
- `deploy.py` logs every run to `deploy.log` and waits for Enter at the end (`--no-pause` turns it off).

### Fixed
- `deploy.py` inserted new settings after the comment block that belongs to the next section
  (e.g. below the "Main session" banner instead of at the end of `[general]`). The file stayed valid;
  only the placement was wrong.

### Changed
- README, CHANGELOG and all code and configuration comments are now in English.
- Internal session names in the log are `main` and `custom-N` (were Polish).

## [0.4.1] - 2026-12-20

### Changed
- Default screenshot folders in the `config.toml` template: `%USERPROFILE%\Pictures\Screenshot Minutes` and its
  `Custom` subfolder. Environment variables in `root` paths are expanded. Existing configurations keep working.

## [0.4.0] - 2026-12-20

### Added
- `folder_opener` setting in `[general]`: the program the menu uses to open the screenshot folder and the
  additional sessions folder (e.g. Total Commander). Empty = Windows Explorer. `{path}` is replaced with the folder path.

## [0.3.2] - 2026-12-20

### Fixed
- Screenshots were taken of the lock screen (after Win+L and after startup). On Windows 10/11 the lock screen
  is drawn on the normal desktop, so the previous check did not detect it. A screenshot is now skipped
  when the session is locked (Windows session flag), `logonui.exe` is running, another desktop is active
  (UAC/sign-in) or the screen saver is running.
- The log gets an entry when captures are paused because of a lock (with the reason) and when they resume.

## [0.3.1] - 2026-12-20

### Changed
- Logs are written only to the app folder (next to the EXE). The `%LOCALAPPDATA%` fallback folder was removed.
  If the folder is not writable, the app shows a warning at startup and keeps running without that log.

## [0.3.0] - 2026-12-20

### Added
- A separate `error.log` next to the app with errors and warnings only (with full details). The file is created
  only on the first error. Path: `error_log` in the `[general]` section. Errors still go to the general log too.

### Fixed
- The logs now also include: `config.toml` errors (at startup and on reload), errors in the app's dialogs
  and unhandled errors in any thread.
- If the log file cannot be written, logs go to `%LOCALAPPDATA%\Screenshot Minutes` (with a warning)
  instead of being turned off.

## [0.2.0] - 2026-12-20

### Added
- Capture scope choice in the new additional session dialog: all screens (default), active monitor, active window.
  The default choice is set by `capture` in the `[custom]` section. The scope is shown in the "Stop: …" menu item
  and in `_screenshot.log`.

## [0.1.1] - 2026-12-20

### Changed
- The main session captures the whole monitor with the active window instead of just the window. The new mode
  `capture = 'active_monitor'` is the default; `active_window` remains an option.

## [0.1.0] - 2026-12-20

First release.

### Added
- System tray app (the icon changes: running / paused / additional session in progress).
- Main session: active window screenshot every 60 s to `YYYYMM\YYYYMMDD\YYYYMMDD_HHMM_SS.png`
  in the configured folder. Optional "lq" screenshots (80%, 16 colours, ` lq` suffix) via `hq_every`.
- Additional sessions started from the menu (interval in seconds, duration in minutes, description): screenshots
  of all screens to `YYYYMM\YYYYMMDD description\YYYYMMDD_HHMMSS.png` in a separate folder, plus a `_screenshot.log`.
  Several can run at once and each can be stopped from the menu.
- Pausing all captures: until resumed or for 15 min / 30 min / 1 h / 2 h. Clicking the icon toggles pause.
- No screenshots on the locked screen, the sign-in/UAC screen or while the screen saver is running.
- Configuration in `config.toml` (paths, intervals, name patterns, PNG/JPG format, scale, number of colours,
  compression), reloadable from the menu without a restart.
- Screenshots taken inside the app process (GDI via Pillow), without external programs or launching processes,
  so the cursor does not change; the capture thread runs at a lower priority. Files are written atomically.
- Protection against starting a second instance, app log `screenshot_minutes.log`.
- `build_exe.bat` script building `ScreenshotMinutes.exe` (PyInstaller).
