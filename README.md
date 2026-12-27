# Mexico Press Attacks Tracker
## Rastreador de Ataques a la Prensa en México

A local, private desktop app for documenting attacks against journalists and news outlets in Mexico. All data stays on your device in a local SQLite database — nothing is ever sent anywhere.

Aplicación de escritorio local y privada para documentar ataques contra periodistas y medios de comunicación en México. Todos los datos permanecen en tu dispositivo en una base SQLite local — no se envía nada a ningún servidor.

---

## What's new in v3.0.0 — Phase 4: case management, directory & action queue

- **Cases tab** — supported-journalist case cards sorted by risk/overdue with risk pill, live incident context, red overdue check-ins, support checklist, linked partners, check-in log, and one-click **Generate Brief**.
- **Directory tab** — Journalists | Partners & Stakeholders with search + CRUD and quick Open Case / View Dossier buttons.
- **Actions tab** — tailored to-do & urgent queue with filter pills and one-tap Open/Done.
- **Two-way Supabase sync now covers all 9 tables** (LWW on `updated_at`, soft-delete tombstones, RLS via email/password Auth); fixed the watermark-skip bug so no row is ever left behind.
- Mobile PWA parity: same Cases / Directory / Actions views in the companion app.

---

## What's new in v2.2.0

- **Two-way Supabase cloud sync (Phase 3)** — a **Sync** button + ⚙ settings dialog in the top bar mirror the local SQLite DB with a private Supabase project (last-write-wins on `updated_at`, soft-delete tombstones so deletions sync too, email/password Auth satisfying strict RLS). Credentials live in a gitignored `sync_config.json` next to the database — never committed. Silent background auto-sync ~2s after startup (toggleable, offline-safe), hover tooltip with the last sync time.
- All deletes are now tombstones (`deleted_at`) and every UI query filters them out, so desktop and the mobile PWA stay consistent in both directions.

---

## What's new in v2.1.2

- **Modern LinkedIn-inspired card-and-rail UI** — slim 56px top navigation bar, three-column Records view with a **Card Feed** (LinkedIn-style incident cards) and dense **Table View**, right-rail Dashboard Metrics + Quick Dossiers, hairline `1px` card system in both Light and Dark modes.
- **Instant startup** — native PyInstaller splash screen with live progress text, zero-freeze asynchronous startup (background matplotlib preload, idle warm-up, dirty-flag tab caching).
- **Persistent-tab architecture** — tabs never rebuild on switch; scroll positions are clamped (no overscroll whitespace) and every scrollbar is a unified sleek `CTkScrollbar`.
- **New Journalists (Periodistas) directory tab** — alphabetical, searchable, sortable dossier table with incident counts and CPJ/CARTA status; one click opens the Case File. Includes duplicate-dossier merge protection (startup migration with timestamped backups) and entity linking by `journalist_id`, so same-name journalists never merge accidentally.
- **Expanded 10-chart Overview (Vista general)** — bar, pie/donut, Mexico choropleth map, timeline, heatmap, escalation, gaps & roles, line graph, bubble chart, and a fully customizable **2D Packed Bubble chart** (circle packing with area ∝ count, adjustable spacing, palettes, top-N/min-count filters, in-bubble fitted labels, scrollable legend, hover tooltips), all theme-aware, bilingual, filterable, and exportable at 300 DPI.
- **Case File dossiers** — chronological (most-recent-first) incident log, source links inside every card and in PDF exports, read-only subject summary card, no horizontal clipping at any DPI.

## Features / Características

- **Incident records** — date, state/municipality, journalist or news outlet target, attack type, alleged perpetrator, verification status, source URL, notes; target type (Journalist / News Outlet), gender, conditional gender-based-violence tracking, vulnerable-group tagging.
- **Case File dossiers** — per-subject police-file style window: portrait, profile, CPJ/CARTA documentation, chronological incident log, linked articles, and one-click PDF export (with © attribution footer).
- **Overview dashboard** — 10 interactive Matplotlib charts (bar, pie/donut, Mexico choropleth map with hotspots, timeline, heatmap, escalation, gaps & roles, line graph, bubble chart, packed bubble chart), all filterable and exportable as 300-DPI PNG.
- **Journalists directory** — alphabetical Periodistas tab with search, sorting, incident counts, and one-click dossier opening.
- **Dark / Light mode** — instant in-place theme toggle, persisted in `ui_settings.json`.
- **Bilingual EN | ES** — full UI/structured-field translation plus **offline neural translation** of narrative text (notes, bios, perpetrator details, article titles) via bundled Argos Translate models; originals are never overwritten (cached translations in SQLite, background translation, "(Translated)" badge).
- **Privacy-first** — 100% offline, no accounts, no telemetry. Data lives next to the app (per-user folder when installed).

---

## Installation / Instalación

Download the latest installer from **GitHub Releases**:

👉 `MexicoPressTracker_Setup_v3.0.0.exe`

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
