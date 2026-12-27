# Changelog

## v3.0.0 — 2026-12-27

### Features (Phase 4: case management, directory, action queue)
- **5 new synced tables** (`support_cases`, `case_logs`, `contacts_journalists`, `contacts_partners`, `tasks`) in SQLite + `supabase_schema.sql` (TEXT pk, `updated_at`, `deleted_at` tombstones, RLS authenticated-only, triggers, grants, realtime). All deletes are soft; UI queries filter `deleted_at IS NULL`; CSV/JSON exports still incidents-only.
- **Cases tab** — cards sorted by risk then overdue check-in, with risk pill, live incident count/latest (matched by name), red overdue last-contact, support roll-up, and a `Cases (n)` badge on the nav for overdue Critical/High. Case modal: risk/check-in/summary/notes, 7-category support checklist (status + note), linked partners, clickable Recent Incidents (opens the incident editor, list refreshes on save), Check-in Log quick-add (auto-bumps `last_contacted_at`), Generate Brief → clipboard.
- **Directory tab** — Journalists | Partners & Stakeholders toggle, search, CRUD, quick buttons Open Case / View Dossier.
- **Actions tab** — quick-add task bar, filter pills (Overdue / Today-Week / Urgent / All Open / Done), one-tap Open↔Done checkbox.
- **Top navbar** — right-side controls (flag, Dark mode, EN/ES, Sync, ⚙) are packed before the center tabs so they can never clip at 1280–1440px; pills/search/flag slimmed down.
- **Mobile PWA parity** (`mexico-press-tracker-mobile`): 5-tab bottom nav (Records | Cases | Directory | Actions | Overview), logout in header, Cases/Directory/Actions views with identical soft-delete + `updated_at` sync semantics.

### Fixes
- **Sync watermark bug:** `last_sync_at` now only advances when ALL tables sync cleanly — a skipped table (e.g. 404 before its SQL ran) no longer permanently hides rows from incremental sync. Sync popup lists skipped tables.
- **Naive vs tz-aware timestamp comparison** in LWW merge fixed (legacy local timestamps treated as UTC).
- NumPy DLL bundling hardening from v2.2.1 kept (`--collect-all numpy`, arm64 purge).
- Selftest: 98/98 PASS (13 Phase 4 checks: new-table sync cols, case CRUD/tombstone, LWW push+pull on all 5 new tables).


## v2.2.2 — 2026-12-24

### Fixes (Overview charts)
- **Bar chart:** long/many category labels now render as a horizontal `barh` chart with wrapped labels (`textwrap.fill(..., 24)`); short-label mode keeps vertical bars but wraps labels (`fill(..., 18)`), rotates 35° with `ha="right"`, and gets `bottom=0.28` margin — no more bottom clipping.
- **Pie / donut:** tiny slices (<4%) no longer draw inner `autopct` text and no slice draws direct outer labels; every category (even 1-case slices) is listed in a clean side legend (`name (count, pct%)`) with `right=0.60` margin — zero overlap.
- **Escalation:** dot labels are shortened to `MM-DD · Type`, staggered alternating above/below each row, with extra top/bottom y-limits (`set_ylim(len-0.35, -0.85)`) and more headroom for 1–2 row charts — no more colliding labels or title collisions.


## v2.2.1 — 2026-12-24

### Fixes
- **NumPy DLL bundling hardening:** `build_exe.bat` now passes `--collect-all numpy` (guarantees OpenBLAS `numpy.libs` DLLs + `_multiarray_umath` are bundled) and purges stray foreign-arch binaries (`*-win_arm64.pyd/.dll`) from `dist` before flattening, so the shipped `_internal` contains only the x64 cp313 binaries. This prevents `ImportError: DLL load failed while importing _multiarray_umath` on end-user machines. Verified: frozen exe selftest 85/85 incl. matplotlib PNG render, run from a bare folder copy (exe + `_internal` only).


## v2.2.0 — 2026-12-24

### Features
- **Phase 3: two-way Supabase sync.** New stdlib-only `sync_engine.py` (urllib, zero new bundled deps) authenticates via Supabase Auth email/password (JWT, required by strict RLS) and syncs all four tables (`journalists`, `incidents`, `journalist_articles`, `translation_cache`) last-write-wins on `updated_at`, with a `last_sync_at` watermark in a local `sync_meta` table. Soft-delete tombstones (`deleted_at`) propagate both ways; local hard deletes are gone — the UI filters `deleted_at IS NULL` everywhere and every write bumps `updated_at`.
- **Sync UI:** Sync button + ⚙ settings gear in the top toolbar (cleaned-up, no more status-label overlap), hover tooltip with the last sync time, and a `SyncSettingsDialog` (credentials stored in gitignored `sync_config.json` next to the DB, chmod 600, test-connection button, short local-time last-sync readout, "Auto-sync on startup" checkbox). Manual sync runs on a background thread with a `Pushed X, pulled Y` summary.
- **Silent startup auto-sync:** ~2s after launch, if credentials exist and the checkbox is on, a background sync runs with no popups — offline failures are silent. Selftest grew to 85 checks (soft delete, tombstones, LWW push/pull/conflict, mocked REST).
- `supabase_schema.sql`: `set_updated_at()` trigger now respects an explicitly provided `updated_at` so desktop LWW timestamps survive merge-duplicates upserts (re-run in Supabase).


## v2.1.2 — 2026-12-22

### Features
- Lightweight, non-blocking **update checker**: ~2s after launch a daemon thread queries the GitHub Releases API (`urllib.request`, 5s timeout, stdlib only). If a newer tag exists, a dismissible editorial-style banner offers **Download Update** (downloads the Setup.exe asset to Downloads, launches it, closes the app so Inno Setup can overwrite the exe) or **Dismiss**. **Check for Updates** button added to About / Credits for manual checks. Fails silently when offline; never touches incidents.db, db_path.txt, or ui_settings.json.
- Fixes: Overview canvas reliably draws when the tab is opened while matplotlib is still loading; chart-render errors are shown on the page instead of a silent blank frame; new selftest check renders a matplotlib PNG.


## v2.1.1 — 2026-12-18

Startup stability and Journalists-directory workflow release.

### Stability
- Fixed a startup freeze in the frozen exe: the Tk main thread no longer blocks on the matplotlib import lock (background preload now reports "loading" and the UI reschedules instead of waiting); removed the `withdraw()`/`update_idletasks()` pattern that could segfault inside `ctk_canvas.coords`.
- Overview charts render lazily on first tab visit (no synchronous 10-chart draw at startup); card-feed `<Configure>` wrap handler guarded against resize loops; `sqlite3.connect(timeout=5)`.
- PerMonitorV2 DPI manifest embedded in the exe (no splash jump on high-DPI).

### Features
- Journalists (Periodistas) directory: single-row selection (same highlight as Records Table View, double-click still opens the dossier) plus an action bar with **Open Dossier** / **Delete Dossier** (Abrir/Eliminar expediente). Deletion counts linked incidents, warns explicitly, and removes incidents + linked articles + the dossier in one transaction, then refreshes all views and KPI counters.


## v2.1.0 — 2026-12-06

Editorial typography overhaul, full-width layouts, modal workflows, and Overview chart fixes.

### UI / UX
- **Editorial typography (mexicopressmonitor.org style):** crisp `Georgia` serif headings (app title, card-feed names, dossier banner, KPI numbers, chart section headers) paired with high-legibility `Segoe UI` body text across the Card Feed, Table View, Journalists directory, Case File dossiers, and all modal dialogs — scaled for 4K/high-DPI legibility with dynamic `wraplength` so long lines never clip at the right edge.
- **Full-width layouts:** removed the redundant right-hand sidebars (Quick Dossiers, incident form) — Records Card Feed / Table View and the Journalists directory now span the full window width; KPI strip redesigned as a compact stacked number-over-label bar with hairline dividers.
- **Modal workflows:** "Add incident" / "Edit selected" now open a centered `IncidentFormDialog`; "Edit Profile" in the dossier opens a centered 760x620 `ProfileEditDialog` with a two-column form grid.
- **Bilingual polish:** Card Feed narratives now use the same offline EN/ES translation helper + SQLite cache as the Case File (with Translated/Traducido badge); fixed the Spanish-mode top-bar squeeze (fixed-size EN|ES switcher, tightened header padding, localized "Agregar incidente").
- **Startup:** PerMonitorV2 DPI manifest embedded in the exe (no splash jump on high-DPI), `withdraw()` → build → `deiconify()` so there is zero blank white flash between the native splash and the fully painted window.

### Overview analytics fixes
- Restored chart-type pill switching (Bar, Pie/Donut, Mexico Map, Timeline, Heatmap, Escalation, Gaps & Roles, Line, Bubble, Packed Bubbles) — the render cache key now includes the active filters and Group-by selection, and every pill click re-renders.
- Mexico map and heatmap colorbar tick labels + "Cases" label now follow the active theme (legible in Dark Mode).


## v2.0.0 — 2026-12-05

Major UI/UX overhaul and performance release.

### UI / UX
- Modern LinkedIn-inspired card-and-rail interface: slim 56px top navigation bar (emblem, auto-sizing nav pills with active indicator, global search, EN|ES + Dark/Light pills, flag chip), Light (`#F4F2EE`/`#FFFFFF`) and Dark (`#0D1117`/`#1B1F23`) palettes with hairline `1px` card borders.
- Records view: new **Card Feed** (default) with LinkedIn-style incident cards (avatar, clickable name, attack pill, narrative, source link) plus the dense **Table View** one click away; three-column layout with right-rail **Dashboard Metrics** and **Quick Dossiers** cards.
- New **Journalists (Periodistas)** directory tab: alphabetical, searchable, sortable; columns for name, state, city, outlet, role, gender, vulnerable group, incident count, CPJ/CARTA; click opens the dossier.
- Case File dossiers: two-column police-file layout, read-only subject summary card, chronological (most-recent-first) incident log, clickable source links inside cards and in PDF exports, zero horizontal clipping.

### Performance
- Native PyInstaller splash screen (`assets/splash.png`) with `pyi_splash` progress text; `iconbitmap` re-applied after splash close.
- Zero-freeze startup: background matplotlib/numpy preload, idle tab warm-up, lazy Overview chart build.
- Persistent tab containers (no widget rebuilds on tab switch), per-tab dirty flags, chart cache keyed by (db mutation, theme, language) with Agg raster snapshots and `path.simplify`.
- Debounced (120 ms) search inputs, debounced dossier resize, coalesced mouse-wheel, clamped scroll bounds (no overscroll), unified `CTkScrollbar` everywhere.

### Analytics
- Overview expanded to **10 charts**, including the customizable **Packed Bubble chart** (deterministic 2D circle packing, area ∝ count, adjustable spacing, 4 palettes, count/unique-journalist metrics, top-N & min-count filters, custom title, fitted in-bubble labels, scrollable legend, hover/click tooltips, 300-DPI PNG export).

### Data integrity
- Non-destructive SQLite migrations; startup **duplicate-dossier merge** with timestamped `backups\` snapshot (merges same name+outlet / empty shells, repoints `incidents.journalist_id`, never touches incident records).
- Entity linking by `journalist_id` with disambiguated autocomplete, linked-profile pill, and same-name collision dialog.
- WAL mode + busy timeout, SSRF-safe URL opening, XML-escaped PDF export, validated JSON import.

### Offline i18n
- Bilingual EN|ES UI plus offline Argos Translate neural translation of narrative fields with a non-destructive SQLite translation cache and "(Translated)" badges; edit mode always shows originals.

## v1.0.0 — initial public release
- Bilingual README, MIT LICENSE, per-user installer, incident records, case-file dossiers, 9-chart Overview, Dark/Light mode, offline EN↔ES narrative translation.
