# Mexico Press Attacks Tracker — Desktop App

Native Windows desktop app: Python + CustomTkinter (GUI) + SQLite (`incidents.db`).
Same fields, dropdown options, and dashboard metrics as the web version (`../index.html`).

## Layout

```
C:\Tools\MexicoPressTracker\
├── MexicoPressTracker.exe      <- double-click this (onedir bundle, instant launch)
├── _internal\                  <- bundled libraries/assets (PyInstaller)
├── incidents.db                <- your records live right beside the .exe
├── photos\                     <- journalist portraits
├── ui_settings.json            <- theme preference (dark/light)
├── flag_header_cache.png       <- cached header flag render
└── src\                        <- development sources + git history
    ├── app.py  gen_assets.py  build_exe.bat  requirements.txt
    ├── app_icon.ico  mexico_states.geojson  flag_header.png  theme_burgundy.json
    └── .git\
```

A desktop shortcut ("Mexico Press Attacks Tracker.lnk") points at the .exe.

## Run it

Double-click `C:\Tools\MexicoPressTracker\MexicoPressTracker.exe` (or the desktop shortcut).

Your records are stored in `incidents.db` **in the same folder as the .exe** —
the database is not bundled inside the exe, so it persists across runs and
updates. Keep that folder (or at least `incidents.db`) backed up; use the
Export JSON / Export CSV buttons inside the app for extra copies.

## Rebuild the exe after editing `src\app.py`

Run `src\build_exe.bat`. It installs `requirements.txt`, compiles `app.py`
with PyInstaller `--onedir` **directly into `C:\Tools\MexicoPressTracker\`**
(`--distpath`), overwriting `MexicoPressTracker.exe` in place, and cleans up
the temporary `build/` folder.

## Dev / test commands (from `src\`)

```
python app.py                  # run from source
python app.py --selftest       # headless CRUD/metrics/export tests
python app.py --print-db-path  # shows where incidents.db will live
MexicoPressTracker.exe --selftest    # same tests for the compiled exe
                                     # (windowed exe: writes selftest_result.txt next to the exe)
```

Set env var `MPT_DB_PATH` to use a different database file.
