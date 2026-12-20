# Screenshot Minutes

A Windows system tray app that takes a screenshot of the monitor with the active window every minute and, on
demand, runs additional, more frequent capture sessions of all screens. It works on its own, without any
external screenshot tools.

Version: see [CHANGELOG.md](CHANGELOG.md) (SemVer).

## Download

The ready-to-run **ScreenshotMinutes.exe** is on the [Releases page](https://github.com/AnidesAxlop/screenshot-minutes/releases/latest).
No installation is needed: put the EXE in any folder and run it. On first start it creates `config.toml`
next to itself with default settings (screenshots go to `%USERPROFILE%\Pictures\Screenshot Minutes`).

## Structure

```
README.md, CHANGELOG.md
deploy.py                  build and deploy to the production folder
deploy.toml.example        template for the local deploy.toml (deploy.toml itself is not in the repository)
.github\workflows\release.yml  builds the EXE and attaches it to the GitHub release when a vX.Y.Z tag is pushed
app\
  ScreenshotMinutes.pyw    app entry point (Python)
  config.toml              configuration
  screenshot_minutes\      code: config.py, capture.py, session.py, app.py, i18n.py
    locales\               interface texts: en.toml, pl.toml
  requirements.txt
  build_exe.bat            build the EXE only (runs deploy.py --build-only)
  icon.ico
```

## Running as .pyw

Requires Python 3.11+ (uses `tomllib`).

```powershell
cd app
python -m pip install -r requirements.txt
pythonw ScreenshotMinutes.pyw
```

To start it with Windows, create a shortcut to `ScreenshotMinutes.pyw` (or the EXE) in the `shell:startup` folder.

## Building and deploying the EXE

Set the production folder once: copy `deploy.toml.example` to `deploy.toml` and fill in `target = '...'`
(`deploy.toml` is local and kept out of the repository). Then:

```powershell
python deploy.py
```

The script:
- builds `app\dist\ScreenshotMinutes.exe` only when the code has changed (it compares a hash of the source files
  with `app\dist\build_stamp.json`); `--force-build` forces a build, `--build-only` skips deployment,
- copies the EXE to the production folder; if the app is running, the old EXE is renamed to `*-N.old.exe`
  (removed on the next deployment) and the new version starts when the app is restarted,
- copies `config.toml` only if it is missing there. An existing one is never overwritten: only new settings
  are added to it (into the right section, with the default value, a comment and the marker
  `# added by deploy.py`). Your lines stay unchanged. A `config.toml.bak` is made first, and if the result
  were invalid, the original is restored,
- logs every run to `deploy.log` in the project folder,
- waits for Enter at the end so the output does not disappear when started by double-click (`--no-pause` turns it off),
- deploys to a different folder once with: `python deploy.py --target "D:\Other folder"`.

The EXE reads `config.toml` from its own folder; if the file is missing, it creates one from the default template.
A different file: `ScreenshotMinutes.exe --config path.toml`.

## Tray menu

| Item | What it does |
|---|---|
| Pause / Resume | pauses all captures (including additional sessions); clicking the icon does the same |
| Pause for… | pause that resumes automatically after 15 min, 30 min, 1 h or 2 h |
| New additional session… | dialog: interval (s), duration (min), description, scope (all screens / active monitor / active window); saved to the `[custom] root` folder |
| Stop: … | stops a specific additional session (one item per session) |
| Open … folder / Edit configuration | opens the screenshot folder (with Explorer or the program set in `folder_opener`, e.g. Total Commander) or `config.toml` |
| Reload configuration | applies changes from `config.toml` without a restart |
| Quit | closes the app |

Icon: green = running, grey with a pause symbol = paused, red dot = an additional session is running.

## Default behaviour

The default folders are `%USERPROFILE%\Pictures\Screenshot Minutes` and its `Custom` subfolder
(change them in `config.toml`; environment variables are expanded).

- Main session: the monitor with the active window (`capture = 'active_monitor'`; optionally just the window with `active_window`), every 60 s, `YYYYMM\YYYYMMDD\YYYYMMDD_HHMM_SS.png`, PNG without processing.
  The `hq_every` setting enables alternating full and "lq" screenshots (80% size, 16 colours, ` lq` suffix).
- Additional session: all screens by default (scope chosen when the session starts), `YYYYMM\YYYYMMDD description\YYYYMMDD_HHMMSS.png`
  in the additional sessions folder, with start/end entries in `_screenshot.log`. A session is stopped from the menu.
- No screenshots while the screen is locked (including the sign-in/UAC screen) or while the screen saver is running.

## Why the cursor does not change

Launching an external screenshot program every minute makes Windows briefly show the "working in background"
cursor. This app captures the screen inside its own process (GDI via Pillow), on a lower-priority thread,
so nothing is launched and nothing is visible.

## Language

The interface (tray menu, dialogs, notifications, messages and log entries) is available in English and Polish.
Choose it with `language` in `[general]`: `'en'`, `'pl'`, or empty for the Windows display language
(English when there is no dictionary for it). A change takes effect after "Reload configuration".

The texts are in `app\screenshot_minutes\locales\<language>.toml`, one key per text; the code uses only the keys.
A key missing from a dictionary falls back to English. To add a language, copy `en.toml` under a new
language code, translate the values (keep placeholders such as `{count}` unchanged) and rebuild the EXE.

## Logs

- `screenshot_minutes.log` – what the app does: starts, pauses, sessions, errors.
- `error.log` – errors and warnings only, with full details. It is created only on the first error,
  so its mere presence means something went wrong.

Both are in the app folder, next to the EXE (`log_file` and `error_log` in `[general]`). If the folder is not
writable, the app shows a warning at startup and keeps running without the log. The additional sessions log
`_screenshot.log` is in the additional sessions folder.

## Roadmap: OCR (planned)

After saving a file, every session calls the hooks in `App.saved_hooks` (`hook(path, session)`). Tesseract
processing will plug in there, in a separate queue, with settings in the `[ocr]` section of `config.toml`.
Files are written atomically (first as `.part`), so OCR never picks up an unfinished file.
