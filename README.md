# Mexico Press Attacks Tracker
## Rastreador de Ataques a la Prensa en México

A local, private desktop app for documenting attacks against journalists and news outlets in Mexico. All data stays on your device in a local SQLite database — nothing is ever sent anywhere.

Aplicación de escritorio local y privada para documentar ataques contra periodistas y medios de comunicación en México. Todos los datos permanecen en tu dispositivo en una base SQLite local — no se envía nada a ningún servidor.

---

## Features / Características

- **Incident records** — date, state/municipality, journalist or news outlet target, attack type, alleged perpetrator, verification status, source URL, notes; target type (Journalist / News Outlet), gender, conditional gender-based-violence tracking, vulnerable-group tagging.
- **Case File dossiers** — per-subject police-file style window: portrait, profile, CPJ/CARTA documentation, chronological incident log, linked articles, and one-click PDF export (with © attribution footer).
- **Overview dashboard** — 9 interactive Matplotlib charts (bar, pie, Mexico choropleth map with hotspots, timeline, heatmap, escalation, gaps & roles, line graph, bubble chart), all filterable and exportable as 300-DPI PNG.
- **Dark / Light mode** — instant in-place theme toggle, persisted in `ui_settings.json`.
- **Bilingual EN | ES** — full UI/structured-field translation plus **offline neural translation** of narrative text (notes, bios, perpetrator details, article titles) via bundled Argos Translate models; originals are never overwritten (cached translations in SQLite, background translation, "(Translated)" badge).
- **Privacy-first** — 100% offline, no accounts, no telemetry. Data lives next to the app (per-user folder when installed).

---

## Installation / Instalación

Download the latest installer from **GitHub Releases**:

👉 `MexicoPressTracker_Setup_v1.0.0.exe`

Run it and follow the prompts. It installs per-user (no admin rights needed) and creates a Start Menu / optional Desktop shortcut. Your data (`incidents.db`, `photos/`) is stored in `%LOCALAPPDATA%\MexicoPressTracker`.

Ejecuta el instalador y sigue las instrucciones. Se instala por usuario (sin derechos de administrador). Tus datos se guardan en `%LOCALAPPDATA%\MexicoPressTracker`.

### Build from source / Compilar desde el código fuente

```bat
:: 1. x64 Python 3.13 venv (ctranslate2 has no ARM64 wheels)
python -m venv C:\mptvenv
C:\mptvenv\Scripts\python.exe -m pip install -r requirements.txt

:: 2. offline translation models (one-time, needs network)
set ARGOS_PACKAGES_DIR=C:\Tools\MexicoPressTracker\argos_models
C:\mptvenv\Scripts\argospm.exe update
C:\mptvenv\Scripts\argospm.exe install translate-en_es
C:\mptvenv\Scripts\argospm.exe install translate-es_en
:: MiniSBD sentence-splitter models -> argos_data\argos-translate\minisbd\{en,es}.onnx

:: 3. build the exe (onedir, flattened into C:\Tools\MexicoPressTracker\)
build_exe.bat

:: 4. self-test / auto-prueba
C:\Tools\MexicoPressTracker\MexicoPressTracker.exe --selftest
```

Optional installer: compile `installer.iss` with Inno Setup 6 (`ISCC.exe installer.iss`).

---

## Tech stack

Python 3.13 · CustomTkinter · Matplotlib · ReportLab · Pillow · BeautifulSoup4 · SQLite (WAL) · Argos Translate (offline en↔es NMT, ctranslate2) · PyInstaller · Inno Setup.

## License

MIT License — see [LICENSE](LICENSE). © 2026 Jan-Albert Hootsen. All rights reserved for the underlying research data and case documentation.
