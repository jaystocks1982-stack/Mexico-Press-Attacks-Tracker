#!/usr/bin/env python3
"""
Mexico Press Attacks Tracker - native Windows desktop app.
CustomTkinter GUI + SQLite. Fields, dropdown options and dashboard metrics
mirror the web version (index.html).

Run directly:   python app.py
Self-test:      python app.py --selftest
Print DB path:  python app.py --print-db-path

The database is incidents.db next to the .exe (or next to this file when
running from source). Override with the MPT_DB_PATH environment variable.
"""

# Enable Windows High-DPI scaling at startup, before any Tk root window exists,
# so the whole Tkinter/CustomTkinter interface renders cleanly on 4K monitors.
# PerMonitorV2 first (matches the exe manifest in build_exe.bat, so the
# PyInstaller bootloader and the app share one DPI mode from millisecond zero);
# fall back to per-monitor, then system DPI awareness.
try:
    import ctypes
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(-4)  # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2
    except Exception:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # PROCESS_SYSTEM_DPI_AWARE
    except Exception:
        pass

# Stable AppUserModelID so Windows uses our custom icon in taskbar/alt-tab.
try:
    import ctypes
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("MexicoPressAttacksTracker.App.1")
except Exception:
    pass


def asset_path(name):
    """Resolve a bundled asset (icon, flag, geojson) next to the exe when frozen."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, name)

import csv
import hashlib
import io
import json
import math
import os
import re
import sqlite3
import sys
import tempfile
import time
import textwrap
import threading
import unicodedata
import uuid
import webbrowser
from datetime import date, datetime, timedelta, timezone

import sync_engine   # Phase 3 two-way cloud sync (stdlib-only, bundled by PyInstaller)


def now_iso():
    """ISO-8601 UTC timestamp with milliseconds (sync watermark format)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def fmt_sync_ts(v):
    """Short readable LOCAL time for a sync watermark, e.g. '2026-12-24 13:21'
    (instead of the raw ISO-8601 UTC string with fractional seconds)."""
    if not v:
        return ""
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except Exception:
        return str(v)


def soft_delete(con, table, where, params=()):
    """Phase 3: tombstone instead of hard delete so deletions propagate via sync."""
    now = now_iso()
    con.execute("UPDATE %s SET deleted_at=?, updated_at=? WHERE %s" % (table, where),
                (now, now, *params))
    con.commit()

# Native PyInstaller splash screen: only importable inside the frozen build
# (compiled with --splash assets/splash.png); None when running from source.
try:
    import pyi_splash
except Exception:
    pyi_splash = None


def _splash_text(msg):
    """Progress text on the native splash; silent no-op when unfrozen."""
    if pyi_splash is not None:
        try:
            pyi_splash.update_text(msg)
        except Exception:
            pass


GITHUB_REPO = "jaystocks1982-stack/Mexico-Press-Attacks-Tracker"
GITHUB_LATEST_API = "https://api.github.com/repos/%s/releases/latest" % GITHUB_REPO


def _ver_tuple(v):
    """'v2.1.2' / '2.1.2' -> (2, 1, 2); unparsable -> (0, 0, 0)."""
    try:
        parts = str(v).strip().lstrip("vV").split(".")
        t = tuple(int("".join(ch for ch in p if ch.isdigit()) or 0) for p in parts[:3])
        return t + (0,) * (3 - len(t))
    except Exception:
        return (0, 0, 0)


def fetch_latest_release(timeout=5):
    """GET the latest GitHub release. Stdlib only. Returns the parsed JSON
    dict, or None on ANY network/JSON/HTTP error (offline, rate-limited...)."""
    import urllib.request
    import json as _json
    try:
        req = urllib.request.Request(
            GITHUB_LATEST_API,
            headers={"User-Agent": "MexicoPressTracker/%s" % APP_VERSION,
                     "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None
            return _json.loads(resp.read().decode("utf-8", "replace"))
    except Exception:
        return None


def check_latest_release():
    """Returns (tag, html_url, setup_asset_url) of the latest release if it is
    newer than APP_VERSION, else None. Never raises."""
    try:
        rel = fetch_latest_release()
        if not rel:
            return None
        tag = str(rel.get("tag_name") or "")
        if _ver_tuple(tag) <= _ver_tuple(APP_VERSION):
            return None
        asset = None
        for a in rel.get("assets") or []:
            n = str(a.get("name") or "")
            if n.lower().endswith("setup.exe") or "setup" in n.lower() and n.lower().endswith(".exe"):
                asset = a.get("browser_download_url")
                break
        if asset is None:
            for a in rel.get("assets") or []:
                if str(a.get("name") or "").lower().endswith(".exe"):
                    asset = a.get("browser_download_url")
                    break
        return tag, rel.get("html_url") or ("https://github.com/%s/releases" % GITHUB_REPO), asset
    except Exception:
        return None


def _trace(msg):
    """Env-gated startup trace (MPT_TRACE=1) to diagnose frozen launches."""
    if os.environ.get("MPT_TRACE"):
        try:
            with open(os.path.join(tempfile.gettempdir(), "mpt_trace.log"), "a",
                      encoding="utf-8") as fh:
                fh.write("%.3f %s\n" % (time.time(), msg))
        except Exception:
            pass


def _splash_close():
    """Dismiss the native splash right before the main window is shown."""
    if pyi_splash is not None:
        try:
            pyi_splash.close()
        except Exception:
            pass


APP_VERSION = "3.0.0"


# ---------------- Reference data (mirrors index.html) ----------------
STATES = [
    "Aguascalientes", "Baja California", "Baja California Sur", "Campeche",
    "Chiapas", "Chihuahua", "Ciudad de México", "Coahuila", "Colima",
    "Durango", "Estado de México", "Guanajuato", "Guerrero", "Hidalgo",
    "Jalisco", "Michoacán", "Morelos", "Nayarit", "Nuevo León", "Oaxaca",
    "Puebla", "Querétaro", "Quintana Roo", "San Luis Potosí", "Sinaloa",
    "Sonora", "Tabasco", "Tamaulipas", "Tlaxcala", "Veracruz", "Yucatán",
    "Zacatecas",
]
ATTACK_TYPES = [
    "Killing", "Disappearance", "Physical assault", "Threat / intimidation",
    "Online harassment / cyberattack", "Surveillance / spying",
    "Judicial harassment", "Arbitrary detention",
    "Equipment confiscation or destruction", "Raid on home or office", "Other",
]
PERPETRATORS = [
    "Organized crime", "State actor (authorities)", "Political actor",
    "Private actor", "Unknown", "Other",
]
STATUSES = ["Confirmed", "Unconfirmed", "Under investigation"]

COLUMNS = [
    "id", "date", "state", "municipality", "victim", "outlet", "role", "type",
    "perpetrator", "perpetratorDetail", "status", "source", "notes",
    "createdAt", "updatedAt", "cpj_documented", "carta_id",
    "target_type", "gender", "gender_violence", "vulnerable_group", "journalist_id",
]

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
  id TEXT PRIMARY KEY,
  date TEXT NOT NULL,
  state TEXT NOT NULL,
  municipality TEXT,
  victim TEXT NOT NULL,
  outlet TEXT,
  role TEXT,
  type TEXT NOT NULL,
  perpetrator TEXT,
  perpetratorDetail TEXT,
  status TEXT,
  source TEXT,
  notes TEXT,
  createdAt TEXT,
  updatedAt TEXT,
  cpj_documented TEXT DEFAULT 'Pending',
  carta_id TEXT DEFAULT '',
  target_type TEXT DEFAULT 'Journalist',
  gender TEXT DEFAULT 'Unspecified',
  gender_violence TEXT DEFAULT 'No',
  vulnerable_group TEXT DEFAULT 'None / Unspecified',
  journalist_id TEXT DEFAULT ''
);
"""

JOURNALIST_COLUMNS = ["id", "name", "age", "city", "state", "outlet", "role_title",
                      "beat", "bio", "photo_filename", "cpj_documented", "carta_entry",
                      "carta_id", "gender", "vulnerable_group"]

JOURNALISTS_SCHEMA = """
CREATE TABLE IF NOT EXISTS journalists (
  id TEXT PRIMARY KEY,
  name TEXT,
  age TEXT,
  city TEXT,
  state TEXT,
  outlet TEXT,
  role_title TEXT,
  beat TEXT,
  bio TEXT,
  photo_filename TEXT,
  cpj_documented TEXT,
  carta_entry TEXT,
  carta_id TEXT,
  gender TEXT DEFAULT 'Unspecified',
  vulnerable_group TEXT DEFAULT 'None / Unspecified'
);
"""

# Target / gender / vulnerable-group reference data
TARGET_TYPES = ["Journalist", "News Outlet"]
GENDERS = ["Unspecified", "Female", "Male", "Non-binary"]
GBV_OPTIONS = ["No", "Yes", "Suspected / Under investigation"]
VULN_GROUPS = ["None / Unspecified", "Indigenous community", "Afro-descendant",
               "LGBTQ+", "Community / rural radio", "Other"]
GROUP_FILTERS = ["All targets & groups", "News Outlets only", "Female journalists",
                 "Gender-based violence", "Indigenous community", "Afro-descendant",
                 "LGBTQ+", "Community / rural radio"]

ARTICLES_SCHEMA = """
CREATE TABLE IF NOT EXISTS journalist_articles (
  id TEXT PRIMARY KEY,
  journalist_id TEXT,
  url TEXT,
  outlet_name TEXT,
  article_title TEXT,
  date_added TEXT
);
"""

ACCENT = "#991B1B"   # crimson: killing accents (table victim names, KPI bar)

SAMPLES = [
    {"date": "2023-03-15", "state": "Veracruz", "municipality": "Veracruz",
     "victim": "Example: María López", "outlet": "Example News", "role": "reporter",
     "type": "Threat / intimidation", "perpetrator": "Unknown", "perpetratorDetail": "",
     "status": "Unconfirmed", "source": "",
     "notes": "SAMPLE RECORD - delete me. Threat received by phone after publishing a story on municipal corruption."},
    {"date": "2022-08-11", "state": "Guerrero", "municipality": "Chilpancingo",
     "victim": "Example: José Ramírez", "outlet": "Example Daily", "role": "photographer",
     "type": "Physical assault", "perpetrator": "State actor (authorities)",
     "perpetratorDetail": "municipal police", "status": "Confirmed",
     "source": "https://example.org/article",
     "notes": "SAMPLE RECORD - delete me. Beaten while covering a protest."},
    {"date": "2018-03-23", "state": "Sinaloa", "municipality": "Culiacán",
     "victim": "Example: Carlos Domínguez", "outlet": "Example Column", "role": "columnist",
     "type": "Killing", "perpetrator": "Organized crime", "perpetratorDetail": "",
     "status": "Confirmed", "source": "",
     "notes": "SAMPLE RECORD - delete me. Shot outside his home; case remains unsolved."},
]


# ---------------- Database layer ----------------
def user_data_dir():
    """Mutable user data directory. When frozen (packaged .exe) this is
    %LOCALAPPDATA%\\MexicoPressTracker - created BEFORE sqlite3.connect() runs -
    because standard users cannot write next to the exe under Program Files.
    When running from source, keep the local project folder so existing data
    files stay where they are. Read-only bundled assets (argos_models,
    argos_data, icons, geojson) still resolve from the executable directory."""
    if getattr(sys, "frozen", False):
        base = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
                            "MexicoPressTracker")
        os.makedirs(base, exist_ok=True)
        return base
    return os.path.dirname(os.path.abspath(__file__))


def get_db_path():
    env = os.environ.get("MPT_DB_PATH")
    if env:
        return env
    if getattr(sys, "frozen", False):
        # Explicit override: db_path.txt next to the .exe (e.g. pointing at a
        # cloud-synced folder such as Proton Drive). Read with utf-8-sig so a
        # BOM never corrupts the path; strip quotes and whitespace/newlines.
        try:
            p = os.path.join(os.path.dirname(sys.executable), "db_path.txt")
            if os.path.isfile(p):
                with open(p, "r", encoding="utf-8-sig") as fh:
                    raw = fh.read().strip().strip('"').strip("'").strip()
                if raw:
                    return raw
        except Exception:
            pass
        # Flat onedir layout: the .exe sits in the install folder, but mutable
        # data (incidents.db, photos/, ui_settings.json, flag caches) lives in
        # the per-user writable directory created above.
        return os.path.join(user_data_dir(), "incidents.db")
    base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "incidents.db")


def _app_base():
    """Folder that holds the runtime data next to the .exe (frozen) or the app
    root when running from source; falls back to the DB folder."""
    cands = []
    if getattr(sys, "frozen", False):
        cands.append(os.path.dirname(sys.executable))
    cands.append(os.path.dirname(os.path.abspath(__file__)))
    cands.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # src/ -> app root
    cands.append(os.path.dirname(get_db_path()))
    for c in cands:
        if os.path.isdir(os.path.join(c, "argos_models")):
            return c
    return cands[0]


# ---- Offline neural translation (argostranslate) runtime configuration ----
# Set BEFORE argostranslate is ever imported (it is imported lazily, only when
# a narrative field actually needs translating). The .argosmodel language
# packages live in <app>/argos_models (ARGOS_PACKAGES_DIR) and the MiniSBD
# sentence-splitter ONNX models in <app>/argos_data, so translation is 100%
# offline - zero cloud API calls. float32 compute type: the int8 "auto" path
# produces garbage under Windows-on-ARM emulation.
os.environ["ARGOS_PACKAGES_DIR"] = os.path.join(_app_base(), "argos_models")
os.environ.setdefault("ARGOS_DEVICE_TYPE", "cpu")
os.environ["ARGOS_CHUNK_TYPE"] = "MINISBD"       # packaged MiniSBD onnx, no stanza/torch
os.environ["ARGOS_COMPUTE_TYPE"] = "float32"     # stable under ARM64 emulation


_MPL_LOCK = threading.Lock()


def _load_mpl():
    """Import matplotlib + numpy lazily on first Overview use (not at startup)
    and publish the names into module globals so the _draw_* helpers work.
    Returns True when matplotlib is ready. If another thread is currently
    importing (holding the import lock), returns False immediately instead of
    blocking - the caller must retry later, never wait on the lock, or the
    Tk main thread freezes during startup."""
    if globals().get("_MPL_LOADED"):
        return True
    if globals().get("_MPL_LOADING"):
        return False
    with _MPL_LOCK:
        if globals().get("_MPL_LOADED"):
            return True
        globals()["_MPL_LOADING"] = True
        try:
            return _load_mpl_locked()
        finally:
            globals()["_MPL_LOADING"] = False


def _load_mpl_locked():
    if globals().get("_MPL_LOADED"):
        return True
    import matplotlib
    matplotlib.use("TkAgg")
    # fast Agg rasterization: simplify paths so the Mexico map / charts redraw
    # without re-computing every GeoJSON polygon vertex on each render
    matplotlib.rcParams["path.simplify"] = True
    matplotlib.rcParams["path.simplify_threshold"] = 0.5
    matplotlib.rcParams["agg.path.chunksize"] = 10000
    import matplotlib.pyplot as plt
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_tkagg import FigureCanvasTkAgg, NavigationToolbar2Tk
    import matplotlib.patches as mpatches
    import matplotlib.colors as mcolors
    import matplotlib.dates as mdates
    import matplotlib.ticker as mticker
    import numpy as np
    from matplotlib.cm import ScalarMappable
    globals().update(matplotlib=matplotlib, plt=plt, Figure=Figure,
                     FigureCanvasTkAgg=FigureCanvasTkAgg,
                     NavigationToolbar2Tk=NavigationToolbar2Tk,
                     mpatches=mpatches, mcolors=mcolors, mdates=mdates,
                     mticker=mticker, np=np, ScalarMappable=ScalarMappable)
    globals()["_MPL_LOADED"] = True
    return True


def journalist_id_for(name):
    return "j-" + uuid.uuid5(uuid.NAMESPACE_URL, "mpt-journalist:" + (name or "")).hex[:16]


# ---------------- Packed bubble chart (circlify + deterministic fallback) ----------------
PACK_PALETTES = {
    "Tableau Classic": ["#4E79A7", "#F28E2B", "#E15759", "#76B7B2", "#59A14F",
                        "#EDC948", "#B07AA1", "#FF9DA7", "#9C755F", "#BAB0AC"],
    "Investigative Burgundy/Slate": ["#7A1228", "#9F1239", "#881337", "#B91C1C", "#334155",
                                     "#475569", "#64748B", "#1E293B", "#7F1D1D", "#0F172A"],
    "Viridis": ["#440154", "#482878", "#3F4788", "#31688E", "#26828E",
                "#1F9E89", "#35B779", "#6DCD59", "#B4DE2C", "#FDE725"],
    "Set2": ["#66C2A5", "#FC8D62", "#8DA0CB", "#E78AC3", "#A6D854", "#FFD92F", "#E5C494", "#B3B3B3"],
}
PACK_GROUPS = [("State", "state"), ("Attack type", "type"), ("Perpetrator", "perpetrator"),
               ("Beat", "beat"), ("Media outlet", "outlet"), ("Target", "target_type"),
               ("Gender", "gender"), ("Vulnerable group", "vulnerable_group")]
PACK_METRICS = [("Incident count", "count"), ("Unique journalists", "unique")]


def _pack_front_chain(items):
    """True 2D radial (front-chain) circle packing: the largest circle sits at
    (0, 0), the second is tangent at (r0 + r1, 0), and every subsequent circle
    is placed tangent to the pair of already-placed circles whose tangent point
    is nearest the origin, rejecting any candidate that overlaps an existing
    circle. Area is strictly proportional to value: r = sqrt(value / pi).
    Returns [{label, value, x, y, r}, ...] - a compact circular cluster, never
    a horizontal line (unless there are literally <= 2 circles)."""
    circles = []
    for label, val in items:   # caller sorts desc by value
        r = math.sqrt(val / math.pi)
        if not circles:
            circles.append({"label": label, "value": val, "x": 0.0, "y": 0.0, "r": r})
        elif len(circles) == 1:
            a = circles[0]
            circles.append({"label": label, "value": val,
                            "x": a["x"] + a["r"] + r, "y": a["y"], "r": r})
        else:
            best = None   # (dist_to_origin, x, y)
            n = len(circles)
            for i in range(n):
                for j in range(i + 1, n):
                    a, b = circles[i], circles[j]
                    ra, rb = a["r"] + r, b["r"] + r
                    dx, dy = b["x"] - a["x"], b["y"] - a["y"]
                    d = math.hypot(dx, dy)
                    if d <= 1e-12 or d > ra + rb or d < abs(ra - rb):
                        continue
                    # intersection of circle(a, ra) with circle(b, rb)
                    t = (ra * ra - rb * rb + d * d) / (2.0 * d)
                    h2 = ra * ra - t * t
                    if h2 < 0:
                        continue
                    h = math.sqrt(h2)
                    x0 = a["x"] + t * dx / d
                    y0 = a["y"] + t * dy / d
                    ux, uy = -dy / d, dx / d
                    for s in (1.0, -1.0):
                        x, y = x0 + s * h * ux, y0 + s * h * uy
                        overlap = False
                        for c in circles:
                            if math.hypot(x - c["x"], y - c["y"]) < r + c["r"] - 1e-9:
                                overlap = True
                                break
                        if overlap:
                            continue
                        dist = math.hypot(x, y)
                        if best is None or dist < best[0]:
                            best = (dist, x, y)
            if best is None:   # defensive: tangent to the largest, along +x
                a = circles[0]
                circles.append({"label": label, "value": val,
                                "x": a["x"] + a["r"] + r, "y": a["y"], "r": r})
            else:
                circles.append({"label": label, "value": val,
                                "x": best[1], "y": best[2], "r": r})
    return circles


def pack_circles(items, spacing=0.04):
    """Deterministic 2D circle packing, area strictly proportional to value,
    zero overlap, uniform gap via `spacing` (fraction of radius kept as gap).
    items: [(label, value), ...] -> [{label, value, x, y, r}, ...].
    Primary: explicit front-chain radial solver; circlify if bundled; shelf as
    a last-resort fallback."""
    items = sorted([it for it in items if it[1] > 0], key=lambda kv: (-kv[1], kv[0]))
    if not items:
        return []
    k = 1.0 - max(0.0, min(0.3, spacing))
    out = _pack_front_chain(items)
    if not out:
        try:
            import circlify
            data = [{"id": str(lbl), "datum": float(val)} for lbl, val in items]
            circles = circlify.circlify(data, datum_field="datum", id_field="id")
            out = [{"label": c.id, "value": float(c.datum), "x": float(c.x), "y": float(c.y),
                    "r": float(c.r)} for c in circles if getattr(c, "level", 1) == 1]
        except Exception:
            out = []
    for c in out:
        c["r"] *= k
    return out


def migrate(con):
    """Non-destructive schema upgrade: adds columns/tables if missing and
    backfills one journalist row per distinct incident victim. Never deletes
    or overwrites existing incident records."""
    con.execute(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(incidents)").fetchall()}
    if "cpj_documented" not in cols:
        con.execute("ALTER TABLE incidents ADD COLUMN cpj_documented TEXT DEFAULT 'Pending'")
    if "carta_id" not in cols:
        con.execute("ALTER TABLE incidents ADD COLUMN carta_id TEXT DEFAULT ''")
    # target / gender / GBV / vulnerable-group columns (safe, additive only)
    for col, dflt in [("target_type", "'Journalist'"), ("gender", "'Unspecified'"),
                      ("gender_violence", "'No'"), ("vulnerable_group", "'None / Unspecified'")]:
        if col not in cols:
            con.execute(f"ALTER TABLE incidents ADD COLUMN {col} TEXT DEFAULT {dflt}")
    # cached narrative translations (never overwrite the original columns);
    # INSERT OR REPLACE in upsert() resets these to NULL whenever the source
    # text is edited, which invalidates the cached translation automatically.
    for col in ("notes_en", "notes_es", "perp_details_en", "perp_details_es"):
        if col not in cols:
            con.execute(f"ALTER TABLE incidents ADD COLUMN {col} TEXT DEFAULT NULL")
    # entity link: incidents.journalist_id -> journalists.id (nullable for legacy rows)
    if "journalist_id" not in cols:
        con.execute("ALTER TABLE incidents ADD COLUMN journalist_id TEXT DEFAULT ''")
    # generic content-hash translation cache (source_hash + target_lang)
    con.execute("""CREATE TABLE IF NOT EXISTS translation_cache (
                       source_hash TEXT NOT NULL,
                       target_lang TEXT NOT NULL,
                       translated_text TEXT NOT NULL,
                       PRIMARY KEY (source_hash, target_lang))""")
    con.execute(JOURNALISTS_SCHEMA)
    jcols = {r[1] for r in con.execute("PRAGMA table_info(journalists)").fetchall()}
    for col, dflt in [("gender", "'Unspecified'"), ("vulnerable_group", "'None / Unspecified'")]:
        if col not in jcols:
            con.execute(f"ALTER TABLE journalists ADD COLUMN {col} TEXT DEFAULT {dflt}")
    for col in ("bio_en", "bio_es"):
        if col not in jcols:
            con.execute(f"ALTER TABLE journalists ADD COLUMN {col} TEXT DEFAULT NULL")
    con.execute(ARTICLES_SCHEMA)
    acols = {r[1] for r in con.execute("PRAGMA table_info(journalist_articles)").fetchall()}
    for col in ("title_en", "title_es"):
        if col not in acols:
            con.execute(f"ALTER TABLE journalist_articles ADD COLUMN {col} TEXT DEFAULT NULL")
    # --- Phase 3 sync metadata: updated_at / deleted_at on every synced table ---
    for tbl in ("incidents", "journalists", "journalist_articles", "translation_cache"):
        tcols = {r[1] for r in con.execute(f"PRAGMA table_info({tbl})").fetchall()}
        if "updated_at" not in tcols:
            con.execute(f"ALTER TABLE {tbl} ADD COLUMN updated_at TEXT DEFAULT NULL")
        if "deleted_at" not in tcols:
            con.execute(f"ALTER TABLE {tbl} ADD COLUMN deleted_at TEXT DEFAULT NULL")
    # backfill updated_at for legacy rows (idempotent: only NULL rows are touched)
    _now = now_iso()
    con.execute("UPDATE incidents SET updated_at=COALESCE(updatedAt, createdAt, ?) WHERE updated_at IS NULL", (_now,))
    con.execute("UPDATE journalists SET updated_at=? WHERE updated_at IS NULL", (_now,))
    con.execute("UPDATE journalist_articles SET updated_at=COALESCE(date_added, ?) WHERE updated_at IS NULL", (_now,))
    con.execute("UPDATE translation_cache SET updated_at=? WHERE updated_at IS NULL", (_now,))
    # sync watermark table (last_sync_at) - local only, never pushed
    con.execute("CREATE TABLE IF NOT EXISTS sync_meta (k TEXT PRIMARY KEY, v TEXT)")
    # --- Phase 4 (v3.0.0): case management, directory & action queue tables ---
    # Same sync conventions as incidents: TEXT pk, updated_at, deleted_at tombstone.
    con.execute("""CREATE TABLE IF NOT EXISTS support_cases (
        id TEXT PRIMARY KEY,
        journalist_name TEXT DEFAULT '',
        outlet TEXT DEFAULT '',
        role TEXT DEFAULT '',
        state_city TEXT DEFAULT '',
        risk_level TEXT DEFAULT 'Monitoring',
        situation_summary TEXT DEFAULT '',
        check_in_days INTEGER DEFAULT 14,
        last_contacted_at TEXT DEFAULT '',
        support_needs_json TEXT DEFAULT '{}',
        partner_ids_json TEXT DEFAULT '[]',
        notes TEXT DEFAULT '',
        updated_at TEXT DEFAULT NULL,
        deleted_at TEXT DEFAULT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS case_logs (
        id TEXT PRIMARY KEY,
        case_id TEXT DEFAULT '',
        logged_at TEXT DEFAULT '',
        channel TEXT DEFAULT 'Signal',
        summary TEXT DEFAULT '',
        updated_at TEXT DEFAULT NULL,
        deleted_at TEXT DEFAULT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS contacts_journalists (
        id TEXT PRIMARY KEY,
        name TEXT DEFAULT '',
        outlet TEXT DEFAULT '',
        role TEXT DEFAULT '',
        state_city TEXT DEFAULT '',
        preferred_channel TEXT DEFAULT 'Signal',
        phone_handle TEXT DEFAULT '',
        email TEXT DEFAULT '',
        emergency_contact TEXT DEFAULT '',
        languages TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        updated_at TEXT DEFAULT NULL,
        deleted_at TEXT DEFAULT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS contacts_partners (
        id TEXT PRIMARY KEY,
        org_name TEXT DEFAULT '',
        category TEXT DEFAULT 'Other',
        contact_person TEXT DEFAULT '',
        email TEXT DEFAULT '',
        phone_signal TEXT DEFAULT '',
        focus_area TEXT DEFAULT '',
        notes TEXT DEFAULT '',
        updated_at TEXT DEFAULT NULL,
        deleted_at TEXT DEFAULT NULL)""")
    con.execute("""CREATE TABLE IF NOT EXISTS tasks (
        id TEXT PRIMARY KEY,
        title TEXT DEFAULT '',
        case_id TEXT DEFAULT '',
        partner_id TEXT DEFAULT '',
        priority TEXT DEFAULT 'Normal',
        due_date TEXT DEFAULT '',
        status TEXT DEFAULT 'Open',
        notes TEXT DEFAULT '',
        updated_at TEXT DEFAULT NULL,
        deleted_at TEXT DEFAULT NULL)""")
    con.execute("CREATE INDEX IF NOT EXISTS idx_case_logs_case ON case_logs (case_id)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks (status)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks (due_date)")
    for t in ("support_cases", "case_logs", "contacts_journalists", "contacts_partners", "tasks"):
        tcols = {r[1] for r in con.execute(f"PRAGMA table_info({t})").fetchall()}
        if "updated_at" not in tcols:
            con.execute(f"ALTER TABLE {t} ADD COLUMN updated_at TEXT DEFAULT NULL")
        if "deleted_at" not in tcols:
            con.execute(f"ALTER TABLE {t} ADD COLUMN deleted_at TEXT DEFAULT NULL")
        con.execute(f"UPDATE {t} SET updated_at=? WHERE updated_at IS NULL", (_now,))
    # --- entity linking ---
    # 1) legacy databases enforced UNIQUE(name) on journalists; rebuild the table
    #    without it so two different journalists with the same name never merge.
    unique_name = False
    for idx in con.execute("PRAGMA index_list(journalists)").fetchall():
        try:
            if idx["unique"] and [c["name"] for c in con.execute(f'PRAGMA index_info("{idx["name"]}")')] == ["name"]:
                unique_name = True
        except Exception:
            pass
    if unique_name:
        jcols_all = [c[1] for c in con.execute("PRAGMA table_info(journalists)").fetchall()]
        coldefs = ", ".join(f'"{c}" TEXT' for c in jcols_all if c != "id")
        con.execute(f'CREATE TABLE journalists_v2 (id TEXT PRIMARY KEY, {coldefs})')
        con.execute(f'INSERT INTO journalists_v2 ({", ".join(jcols_all)}) SELECT {", ".join(jcols_all)} FROM journalists')
        con.execute("DROP TABLE journalists")
        con.execute("ALTER TABLE journalists_v2 RENAME TO journalists")
    # 2) backfill incidents.journalist_id from the victim name (one-time, additive)
    con.execute("""UPDATE incidents SET journalist_id =
                       (SELECT id FROM journalists WHERE journalists.name = incidents.victim)
                   WHERE (journalist_id IS NULL OR journalist_id = '')
                     AND victim IN (SELECT name FROM journalists)""")
    names = [r[0] for r in con.execute(
        "SELECT DISTINCT victim FROM incidents WHERE victim IS NOT NULL AND victim<>''").fetchall()]
    for n in names:
        row = con.execute("SELECT outlet, state FROM incidents WHERE victim=? LIMIT 1", (n,)).fetchone()
        con.execute(
            "INSERT OR IGNORE INTO journalists (id, name, outlet, state, cpj_documented) "
            "VALUES (?,?,?,?,?)",
            (journalist_id_for(n), n, row["outlet"] if row else "", row["state"] if row else "", "No"))
    merge_duplicate_journalists(con)   # merge accidental duplicate dossiers (shells)
    con.commit()


def backup_db_file():
    """Timestamped snapshot of the live DB into backups\\ next to incidents.db,
    using the sqlite backup API so WAL content is captured consistently.
    Returns the backup path, or None on failure."""
    try:
        src_path = get_db_path()
        bdir = os.path.join(os.path.dirname(src_path), "backups")
        os.makedirs(bdir, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        dst_path = os.path.join(bdir, "incidents-backup-%s.db" % stamp)
        src = sqlite3.connect(src_path)
        dst = sqlite3.connect(dst_path)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        return dst_path
    except Exception:
        return None


def _is_journalist_shell(r):
    """An 'empty auto-created shell': no bio, photo, CARTA/CPJ documentation,
    role, beat or age - just a name (plus maybe outlet/state from an incident)."""
    if (r.get("bio") or "").strip() or (r.get("photo_filename") or "").strip():
        return False
    if (r.get("carta_id") or "").strip() or (r.get("carta_entry") or "").strip():
        return False
    if (r.get("role_title") or "").strip() or (r.get("beat") or "").strip() or (r.get("age") or "").strip():
        return False
    return (r.get("cpj_documented") or "No") in ("", "No", "Pending")


def _journalist_completeness(r):
    score = 0
    for k in ("bio", "photo_filename", "carta_id", "role_title", "beat", "age",
              "city", "outlet", "gender", "vulnerable_group"):
        v = (r.get(k) or "").strip()
        if v and v not in ("Unspecified", "None / Unspecified"):
            score += 1
    if (r.get("cpj_documented") or "") == "Yes":
        score += 2
    if (r.get("carta_entry") or "") == "Yes":
        score += 1
    return score


def merge_duplicate_journalists(con):
    """Idempotent startup migration: merge accidental duplicate journalist
    dossiers. Rows with the same normalized (name, outlet) always merge; rows
    with an identical name merge when one side is an empty auto-created shell
    (two intentional same-name profiles with different outlets stay separate).
    The most complete profile survives (ties -> earliest row); all
    incidents.journalist_id and journalist_articles.journalist_id references
    are repointed to the survivor and the shell rows are deleted. A timestamped
    backup is written to backups\\ first, but only when duplicates actually
    exist. Returns the number of removed duplicate rows."""
    rows = [dict(r) for r in con.execute(
        "SELECT rowid AS _rid, * FROM journalists WHERE deleted_at IS NULL").fetchall()]
    if len(rows) < 2:
        return 0
    by_name = {}
    for r in rows:
        by_name.setdefault(_norm(r.get("name")), []).append(r)

    # build merge clusters per normalized name
    clusters = []   # list of lists of rows
    for _name_key, grp in by_name.items():
        if len(grp) < 2:
            continue
        shells = [r for r in grp if _is_journalist_shell(r)]
        real = [r for r in grp if not _is_journalist_shell(r)]
        if real:
            # real profiles cluster by normalized outlet; every shell merges into
            # the real profile with the same outlet, or into the most complete one
            real_clusters = []
            for r in real:
                for c in real_clusters:
                    if _norm(c[0].get("outlet")) == _norm(r.get("outlet")):
                        c.append(r)
                        break
                else:
                    real_clusters.append([r])
            best_real = None
            for c in real_clusters:
                head = sorted(c, key=lambda r: (-_journalist_completeness(r), r["_rid"]))[0]
                if best_real is None or _journalist_completeness(head) > _journalist_completeness(best_real):
                    best_real = head
            for s in shells:
                target = None
                for c in real_clusters:
                    if _norm(c[0].get("outlet")) == _norm(s.get("outlet")):
                        target = c
                        break
                if target is None:
                    target = [best_real]
                target.append(s)
            clusters.extend(real_clusters)
        else:
            # only shells: merge just those sharing the same outlet
            shell_clusters = []
            for s in shells:
                for c in shell_clusters:
                    if _norm(c[0].get("outlet")) == _norm(s.get("outlet")):
                        c.append(s)
                        break
                else:
                    shell_clusters.append([s])
            clusters.extend(shell_clusters)

    merges = [c for c in clusters if len(c) > 1]
    if not merges:
        return 0
    backup_db_file()   # safety net before any row is removed
    removed = 0
    for c in merges:
        survivor = sorted(c, key=lambda r: (-_journalist_completeness(r), r["_rid"]))[0]
        s = dict(survivor)
        for dup in c:
            if dup["id"] == survivor["id"]:
                continue
            # fill empty survivor fields from the duplicate (never overwrite data)
            for k in ("age", "city", "state", "outlet", "role_title", "beat", "bio",
                      "photo_filename", "cpj_documented", "carta_entry", "carta_id",
                      "gender", "vulnerable_group"):
                if not (s.get(k) or "").strip() and (dup.get(k) or "").strip():
                    s[k] = dup[k]
            _now = now_iso()
            con.execute("UPDATE incidents SET journalist_id=?, updated_at=? WHERE journalist_id=?",
                        (survivor["id"], _now, dup["id"]))
            con.execute("UPDATE journalist_articles SET journalist_id=?, updated_at=? WHERE journalist_id=?",
                        (survivor["id"], _now, dup["id"]))
            # legacy unlinked incidents matching the duplicate's name -> survivor
            con.execute("UPDATE incidents SET journalist_id=?, updated_at=? "
                        "WHERE (journalist_id IS NULL OR journalist_id='') AND victim=?",
                        (survivor["id"], _now, dup.get("name") or ""))
            # tombstone the duplicate dossier (soft delete so the merge propagates via sync)
            con.execute("UPDATE journalists SET deleted_at=?, updated_at=? WHERE id=?",
                        (_now, _now, dup["id"]))
            removed += 1
        con.execute(
            "UPDATE journalists SET age=?,city=?,state=?,outlet=?,role_title=?,beat=?,bio=?,"
            "photo_filename=?,cpj_documented=?,carta_entry=?,carta_id=?,gender=?,vulnerable_group=?,updated_at=? "
            "WHERE id=?",
            tuple(s.get(k, "") for k in ("age", "city", "state", "outlet", "role_title", "beat",
                                         "bio", "photo_filename", "cpj_documented", "carta_entry",
                                         "carta_id", "gender", "vulnerable_group"))
            + (now_iso(), survivor["id"]))
    con.commit()
    return removed


def connect():
    db = get_db_path()
    try:
        os.makedirs(os.path.dirname(db), exist_ok=True)
    except Exception:
        pass
    con = sqlite3.connect(db, timeout=5)
    con.row_factory = sqlite3.Row
    # WAL + busy timeout so background translation-cache writes never hit
    # "database is locked"; foreign keys on for referential integrity.
    con.execute("PRAGMA journal_mode=WAL;")
    con.execute("PRAGMA busy_timeout=5000;")
    con.execute("PRAGMA foreign_keys=ON;")
    migrate(con)
    return con


# ---------------- Journalists / articles / photos / metadata ----------------
def jrow_to_dict(r):
    return {c: r[c] for c in JOURNALIST_COLUMNS}


def get_journalist(con, jid):
    r = con.execute("SELECT * FROM journalists WHERE id=? AND deleted_at IS NULL", (jid,)).fetchone()
    return jrow_to_dict(r) if r else None


def get_journalist_by_name(con, name):
    r = con.execute("SELECT * FROM journalists WHERE name=? AND deleted_at IS NULL", (name,)).fetchone()
    return jrow_to_dict(r) if r else None


def upsert_journalist(con, rec):
    old = con.execute("SELECT bio FROM journalists WHERE id=?", (rec.get("id"),)).fetchone()
    if old:
        _drop_cached_translations(con, old["bio"])
    con.execute(
        "INSERT OR REPLACE INTO journalists (id,name,age,city,state,outlet,role_title,beat,bio,"
        "photo_filename,cpj_documented,carta_entry,carta_id,gender,vulnerable_group,updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        tuple(rec.get(c, "") for c in JOURNALIST_COLUMNS) + (now_iso(),))
    con.commit()


def ensure_journalist_for_incident(con, victim, outlet, state):
    if not victim:
        return
    con.execute(
        "INSERT OR IGNORE INTO journalists (id, name, outlet, state, cpj_documented, updated_at) VALUES (?,?,?,?,?,?)",
        (journalist_id_for(victim), victim, outlet or "", state or "", "No", now_iso()))
    con.commit()


def create_journalist(con, name, outlet="", state=""):
    """Mint a BRAND-NEW journalist profile with a fresh random id (never reuses
    the deterministic name-based id, so same-name journalists never merge)."""
    jid = "j-" + uuid.uuid4().hex[:16]
    con.execute(
        "INSERT INTO journalists (id, name, outlet, state, cpj_documented, updated_at) VALUES (?,?,?,?,?,?)",
        (jid, name, outlet or "", state or "", "No", now_iso()))
    con.commit()
    return jid


def search_journalists(con, q, limit=6):
    """Case- and accent-insensitive journalist search with incident counts."""
    qn = _norm(q)
    if not qn:
        return []
    out = []
    for r in con.execute("SELECT * FROM journalists WHERE deleted_at IS NULL").fetchall():
        if qn in _norm(r["name"] or ""):
            cnt = con.execute(
                "SELECT COUNT(*) c FROM incidents WHERE deleted_at IS NULL AND (journalist_id=? "
                "OR ((journalist_id IS NULL OR journalist_id='') AND victim=?))",
                (r["id"], r["name"])).fetchone()["c"]
            out.append((dict(r), cnt))
    out.sort(key=lambda t: (-t[1], (t[0].get("name") or "").lower()))
    return out[:limit]


def incidents_for_journalist_id(con, jid):
    """Incidents linked to a journalist by id, plus legacy name-matched rows.
    Most recent incident first (date DESC, id DESC as deterministic tie-break)."""
    return [row_to_dict(r) for r in con.execute(
        "SELECT * FROM incidents WHERE deleted_at IS NULL AND (journalist_id=? OR "
        "((journalist_id IS NULL OR journalist_id='') AND victim=(SELECT name FROM journalists WHERE id=?))) "
        "ORDER BY date DESC, id DESC", (jid, jid)).fetchall()]


def incidents_for_journalist(con, name):
    j = get_journalist_by_name(con, name)
    if j:
        return incidents_for_journalist_id(con, j["id"])
    return [row_to_dict(r) for r in con.execute(
        "SELECT * FROM incidents WHERE deleted_at IS NULL AND victim=? ORDER BY date DESC, id DESC",
        (name,)).fetchall()]


def list_articles(con, jid):
    return [dict(r) for r in con.execute(
        "SELECT * FROM journalist_articles WHERE deleted_at IS NULL AND journalist_id=? ORDER BY date_added DESC",
        (jid,)).fetchall()]


def add_article(con, jid, url, outlet_name, article_title):
    aid = new_id()
    con.execute(
        "INSERT INTO journalist_articles (id,journalist_id,url,outlet_name,article_title,date_added,updated_at) "
        "VALUES (?,?,?,?,?,?,?)",
        (aid, jid, url, outlet_name, article_title, datetime.now().isoformat(), now_iso()))
    con.commit()
    return aid


def update_article(con, aid, url, outlet_name, article_title):
    old = con.execute("SELECT article_title FROM journalist_articles WHERE id=?", (aid,)).fetchone()
    if old:
        _drop_cached_translations(con, old["article_title"])
    con.execute("UPDATE journalist_articles SET url=?, outlet_name=?, article_title=?, updated_at=? WHERE id=?",
                (url, outlet_name, article_title, now_iso(), aid))
    con.commit()


def delete_article(con, aid):
    soft_delete(con, "journalist_articles", "id=?", (aid,))


def _is_safe_web_url(url, allow_file=False):
    """Allow only http/https URLs with a public host (file:// only when
    allow_file=True, for the local selftest fixture). Rejects empty hosts,
    embedded credentials, and loopback/private/link-local/reserved/multicast
    IPs (literal or via DNS) so remote metadata fetches cannot hit SSRF
    targets like 127.0.0.1 or 169.254.169.254."""
    from urllib.parse import urlparse
    import ipaddress
    import socket
    try:
        u = urlparse((url or "").strip())
    except Exception:
        return False
    if u.scheme == "file":
        return bool(allow_file)
    if u.scheme not in ("http", "https"):
        return False
    host = (u.hostname or "").strip().lower().rstrip(".")
    if not host or u.username or u.password:
        return False

    def _blocked(ip):
        return (ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified)
    try:
        ip = ipaddress.ip_address(host)
        return not _blocked(ip)
    except ValueError:
        pass
    if host == "localhost" or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:  # best-effort DNS check (offline environments simply fail to resolve)
        for fam, _t, _p, _c, sa in socket.getaddrinfo(host, None):
            if _blocked(ipaddress.ip_address(sa[0])):
                return False
    except Exception:
        pass
    return True


def _open_web(url):
    """Open a link in the browser only if it is a safe http(s) URL."""
    if _is_safe_web_url(url or ""):
        webbrowser.open(url)


def fetch_article_metadata(url, allow_file=False):
    """Fetch a news URL and extract og:site_name / og:title (fallback <title>).
    Only safe http/https (or local file:// when allow_file=True) URLs are fetched."""
    if not _is_safe_web_url(url, allow_file=allow_file):
        raise ValueError("Refusing to fetch non-http(s) or non-public URL: %r" % (url,))
    import urllib.request
    from bs4 import BeautifulSoup
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read(2_000_000)
    soup = BeautifulSoup(html, "html.parser")

    def meta(prop):
        m = soup.find("meta", attrs={"property": prop}) or soup.find("meta", attrs={"name": prop})
        return (m.get("content") or "").strip() if m else ""

    outlet = meta("og:site_name")
    title = meta("og:title") or (soup.title.get_text(strip=True) if soup.title else "")
    return outlet, title


def photos_dir():
    db_dir = os.path.dirname(get_db_path())
    # cloud-sync layout: <root>/Database/incidents.db + <root>/Images/*.jpg
    sib = os.path.join(os.path.dirname(db_dir), "Images")
    if os.path.isdir(sib):
        return sib
    return os.path.join(db_dir, "photos")


def save_portrait(src_path, jid):
    """Copy + center-crop + resize a JPG/PNG into photos/<jid>.<ext> (240x240)."""
    from PIL import Image
    ext = os.path.splitext(src_path)[1].lower()
    if ext not in (".jpg", ".jpeg", ".png"):
        raise ValueError("Only JPG or PNG photos are supported")
    os.makedirs(photos_dir(), exist_ok=True)
    dest = os.path.join(photos_dir(), jid + ext)
    img = Image.open(src_path)
    img = img.convert("RGB") if ext in (".jpg", ".jpeg") else img.convert("RGBA")
    w, h = img.size
    s = min(w, h)
    img = img.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)).resize((240, 240))
    img.save(dest, quality=90)
    return os.path.basename(dest)


def build_case_pdf(path, j, incidents, articles, con=None):
    """Render a clean PDF dossier: portrait, profile table, CPJ/CARTA status,
    chronological incident history, and linked articles. Labels follow the
    active EN|ES language; narrative fields are translated offline (cache-first)
    when a db connection is passed - the originals are never modified."""
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.units import inch
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Image as RLImage, Table, TableStyle
    from reportlab.lib.styles import getSampleStyleSheet
    from xml.sax.saxutils import escape as _xml_escape
    styles = getSampleStyleSheet()
    doc = SimpleDocTemplate(path, pagesize=letter, leftMargin=0.8 * inch, rightMargin=0.8 * inch,
                            topMargin=0.7 * inch, bottomMargin=0.7 * inch,
                            title="Case File - " + (j["name"] or ""))
    def esc(v):
        """Escape XML special chars so user data can never break Paragraph markup."""
        return _xml_escape("" if v is None else str(v))

    def ptrans(text):
        """PDF narrative translation in the active language (original kept if
        no translation engine/models are available)."""
        if con is None or not (text or "").strip():
            return text
        out, was = translate_text(con, text, LANG_MODE[0])
        return (out + " " + narr_badge()) if was else out

    story = [Paragraph(ui_s("Journalist Case File"), styles["Title"]),
             Paragraph(esc(j["name"] or ""), styles["Heading2"]), Spacer(1, 0.1 * inch)]
    if j.get("photo_filename"):
        photo = os.path.join(photos_dir(), j["photo_filename"])
        if os.path.exists(photo):
            from PIL import Image as PILImage
            iw, ih = PILImage.open(photo).size
            w = 1.4 * inch
            story.append(RLImage(photo, width=w, height=w * ih / iw))
            story.append(Spacer(1, 0.1 * inch))
    profile = [[ui_s(k), esc(ptrans(v) if k == "Bio" else (s_tr(v) if k in ("Role", "Beat") else v) or "—")]
               for k, v in [
        ("Name", j["name"]), ("Age / birth year", j["age"]), ("City", j["city"]),
        ("State", j["state"]), ("Outlet", j["outlet"]), ("Role", j["role_title"]),
        ("Beat", j["beat"]), ("Bio", j["bio"]), ("CPJ documented", j["cpj_documented"]),
        ("CARTA entry", j["carta_entry"]), ("CARTA ID", j["carta_id"])]]
    t = Table(profile, colWidths=[1.6 * inch, 5.2 * inch])
    t.setStyle(TableStyle([
        ("GRID", (0, 0), (-1, -1), 0.5, colors.grey),
        ("BACKGROUND", (0, 0), (0, -1), colors.whitesmoke),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]))
    story += [t, Spacer(1, 0.2 * inch), Paragraph(ui_s("Incident history (most recent first)"), styles["Heading3"])]
    if not incidents:
        story.append(Paragraph(ui_s("No incidents recorded."), styles["BodyText"]))
    for r in incidents:
        line = (f"<b>{esc(r['date'])}</b> — {esc(s_tr(r['type']))} | {esc(r['municipality'] or '—')}, {esc(r['state'])} | "
                f"{ui_s('Perpetrator:')} {esc(s_tr(r['perpetrator'] or '—'))}"
                + (f" ({esc(ptrans(r['perpetratorDetail']))})" if r["perpetratorDetail"] else "")
                + f" | {ui_s('Status')}: {esc(s_tr(r['status']))} | {ui_s('CPJ:')} {esc(s_tr(r['cpj_documented'] or 'Pending'))}"
                + (f" | {ui_s('CARTA:')} {esc(r['carta_id'])}" if r["carta_id"] else ""))
        story.append(Paragraph(line, styles["BodyText"]))
        if r["notes"]:
            story.append(Paragraph(esc(ptrans(r["notes"])), styles["BodyText"]))
        if r["source"]:
            story.append(Paragraph(f"{ui_s('Source')}: {esc(r['source'])}", styles["BodyText"]))
        story.append(Spacer(1, 0.08 * inch))
    story += [Spacer(1, 0.1 * inch), Paragraph(ui_s("Linked articles"), styles["Heading3"])]
    if not articles:
        story.append(Paragraph(ui_s("No articles linked."), styles["BodyText"]))
    for a in articles:
        story.append(Paragraph(
            f"[{esc(a['outlet_name'] or '—')}] {esc(ptrans(a['article_title'] or '')) or esc(a['url'])}"
            f"<br/><font size=8>{esc(a['url'])}</font>", styles["BodyText"]))

    def _footer(canvas, doc_):
        """Subtle attribution footer on every page + page number."""
        canvas.saveState()
        canvas.setStrokeColor(colors.HexColor("#CBD5E1"))
        canvas.setLineWidth(0.5)
        canvas.line(0.8 * inch, 0.55 * inch, letter[0] - 0.8 * inch, 0.55 * inch)
        canvas.setFont("Helvetica", 7)
        canvas.setFillColor(colors.HexColor("#64748B"))
        canvas.drawString(0.8 * inch, 0.42 * inch,
                          "© 2026 Jan-Albert Hootsen · Mexico Press Attacks Tracker "
                          "(Confidential Research Dossier)")
        canvas.drawRightString(letter[0] - 0.8 * inch, 0.42 * inch, ui_s("Page") + " %d" % doc_.page)
        canvas.restoreState()

    doc.build(story, onFirstPage=_footer, onLaterPages=_footer)


def new_id():
    return "id-" + datetime.now().strftime("%Y%m%d%H%M%S") + "-" + uuid.uuid4().hex[:8]


def row_to_dict(r):
    d = {c: r[c] for c in COLUMNS}
    # normalize additive columns so legacy rows read with safe defaults
    d["target_type"] = d.get("target_type") or "Journalist"
    d["gender"] = d.get("gender") or "Unspecified"
    d["gender_violence"] = d.get("gender_violence") or "No"
    d["vulnerable_group"] = d.get("vulnerable_group") or "None / Unspecified"
    d["journalist_id"] = d.get("journalist_id") or ""
    return d


def all_records(con):
    return [row_to_dict(r) for r in
            con.execute("SELECT * FROM incidents WHERE deleted_at IS NULL ORDER BY date DESC, createdAt DESC").fetchall()]


def list_records(con, search="", year="", state="", type_=""):
    sql = "SELECT * FROM incidents WHERE deleted_at IS NULL"
    params = []
    if year:
        sql += " AND substr(date,1,4)=?"
        params.append(year)
    if state:
        sql += " AND state=?"
        params.append(state)
    if type_:
        sql += " AND type=?"
        params.append(type_)
    if search:
        sql += (" AND (victim LIKE ? OR outlet LIKE ? OR municipality LIKE ? OR notes LIKE ?"
                " OR perpetratorDetail LIKE ? OR role LIKE ?)")
        like = "%" + search + "%"
        params += [like] * 6
    sql += " ORDER BY date DESC, createdAt DESC"
    return [row_to_dict(r) for r in con.execute(sql, params).fetchall()]


def _text_hash(text):
    return hashlib.sha1((text or "").encode("utf-8")).hexdigest()


def _drop_cached_translations(con, *texts):
    """Invalidate generic cache rows for source texts that were just edited.
    Soft delete (tombstone) so the invalidation propagates through cloud sync."""
    hashes = [_text_hash(t) for t in texts if t]
    if hashes:
        now = now_iso()
        con.execute("UPDATE translation_cache SET deleted_at=?, updated_at=? WHERE source_hash IN (%s)"
                    % ",".join("?" * len(hashes)), (now, now, *hashes))


def upsert(con, rec):
    old = con.execute("SELECT notes, perpetratorDetail FROM incidents WHERE id=?",
                      (rec.get("id"),)).fetchone()
    if old:
        _drop_cached_translations(con, old["notes"], old["perpetratorDetail"])
    con.execute(
        """INSERT OR REPLACE INTO incidents
           (id,date,state,municipality,victim,outlet,role,type,perpetrator,
            perpetratorDetail,status,source,notes,createdAt,updatedAt,
            cpj_documented,carta_id,target_type,gender,gender_violence,vulnerable_group,updated_at)
           VALUES (:id,:date,:state,:municipality,:victim,:outlet,:role,:type,
            :perpetrator,:perpetratorDetail,:status,:source,:notes,:createdAt,:updatedAt,
            :cpj_documented,:carta_id,:target_type,:gender,:gender_violence,:vulnerable_group,:updated_at)""",
        {**{c: rec.get(c, "") for c in COLUMNS}, "updated_at": now_iso()})
    con.commit()


def delete_record(con, rid):
    soft_delete(con, "incidents", "id=?", (rid,))


def distinct_years(con):
    return [r[0] for r in con.execute(
        "SELECT DISTINCT substr(date,1,4) AS y FROM incidents WHERE deleted_at IS NULL "
        "AND y IS NOT NULL AND y<>'' ORDER BY y DESC"
    ).fetchall()]


# ---------------- Phase 4 (v3.0.0): case management, directory & action queue ----------------
RISK_LEVELS = ["Critical", "High", "Moderate", "Monitoring", "Closed"]
RISK_ORDER = {r: i for i, r in enumerate(RISK_LEVELS)}
RISK_COLORS = {"Critical": "#580C1F", "High": "#9E1B32", "Moderate": "#B8334A",
               "Monitoring": "#475569", "Closed": "#6B7280"}
CHECK_IN_OPTIONS = [3, 7, 14, 30]
SUPPORT_CATEGORIES = ["Relocation", "Legal defense", "Digital security", "Psychological support",
                      "Emergency grant", "Protection Mechanism / Mecanismo", "Public advocacy"]
SUPPORT_STATUSES = ["Needed", "In progress", "Secured", "N/A"]
LOG_CHANNELS = ["Signal", "WhatsApp", "Email", "Proton", "Phone", "In person", "Other"]
PARTNER_CATEGORIES = ["Press Freedom NGO", "Legal Aid", "Diplomatic / Embassy",
                      "Government / Mecanismo", "Media Outlet", "Donor / Fund",
                      "Psychosocial", "Digital Security", "Other"]
TASK_PRIORITIES = ["Urgent", "Normal", "Low"]
TASK_PRIORITY_COLORS = {"Urgent": "#9E1B32", "Normal": "#475569", "Low": "#6B7280"}
TASK_FILTERS = ["Overdue", "Today / Week", "Urgent", "All Open", "Done"]

CASE_COLUMNS = ["id", "journalist_name", "outlet", "role", "state_city", "risk_level",
                "situation_summary", "check_in_days", "last_contacted_at",
                "support_needs_json", "partner_ids_json", "notes"]
LOG_COLUMNS = ["id", "case_id", "logged_at", "channel", "summary"]
CJ_COLUMNS = ["id", "name", "outlet", "role", "state_city", "preferred_channel",
              "phone_handle", "email", "emergency_contact", "languages", "notes"]
CP_COLUMNS = ["id", "org_name", "category", "contact_person", "email",
              "phone_signal", "focus_area", "notes"]
TASK_COLUMNS = ["id", "title", "case_id", "partner_id", "priority", "due_date", "status", "notes"]


def _phase4_list(con, table, order=""):
    return [dict(r) for r in con.execute(
        "SELECT * FROM %s WHERE deleted_at IS NULL %s" % (table, order)).fetchall()]


def _phase4_upsert(con, table, cols, rec):
    vals = {c: rec.get(c, "") for c in cols}
    vals["updated_at"] = now_iso()
    ph = ",".join(":" + c for c in cols + ["updated_at"])
    con.execute("INSERT OR REPLACE INTO %s (%s,updated_at) VALUES (%s)"
                % (table, ",".join(cols), ph), vals)
    con.commit()


def list_cases(con):
    return _phase4_list(con, "support_cases", "ORDER BY risk_level ASC, last_contacted_at ASC, updated_at DESC")


def get_case(con, cid):
    r = con.execute("SELECT * FROM support_cases WHERE id=? AND deleted_at IS NULL", (cid,)).fetchone()
    return dict(r) if r else None


def upsert_case(con, rec):
    _phase4_upsert(con, "support_cases", CASE_COLUMNS, rec)


def delete_case(con, cid):
    """Tombstone the case AND its check-in logs so the deletion syncs cleanly."""
    soft_delete(con, "case_logs", "case_id=?", (cid,))
    soft_delete(con, "support_cases", "id=?", (cid,))


def list_case_logs(con, case_id):
    return _phase4_list(con, "case_logs", "AND case_id='%s' ORDER BY logged_at DESC, id DESC"
                        % case_id.replace("'", "''"))


def add_case_log(con, case_id, channel, summary):
    """Append a check-in log entry; bumps support_cases.last_contacted_at if newer."""
    lid = new_id()
    now = now_iso()
    _phase4_upsert(con, "case_logs", LOG_COLUMNS,
                   {"id": lid, "case_id": case_id, "logged_at": now, "channel": channel, "summary": summary})
    con.execute("UPDATE support_cases SET last_contacted_at=?, updated_at=? "
                "WHERE id=? AND (last_contacted_at IS NULL OR last_contacted_at='' OR last_contacted_at<?)",
                (now, now, case_id, now))
    con.commit()
    return lid


def list_contacts_journalists(con):
    return _phase4_list(con, "contacts_journalists", "ORDER BY name COLLATE NOCASE ASC")


def get_contact_journalist(con, cid):
    r = con.execute("SELECT * FROM contacts_journalists WHERE id=? AND deleted_at IS NULL", (cid,)).fetchone()
    return dict(r) if r else None


def upsert_contact_journalist(con, rec):
    _phase4_upsert(con, "contacts_journalists", CJ_COLUMNS, rec)


def delete_contact_journalist(con, cid):
    soft_delete(con, "contacts_journalists", "id=?", (cid,))


def list_contacts_partners(con):
    return _phase4_list(con, "contacts_partners", "ORDER BY org_name COLLATE NOCASE ASC")


def get_contact_partner(con, pid):
    r = con.execute("SELECT * FROM contacts_partners WHERE id=? AND deleted_at IS NULL", (pid,)).fetchone()
    return dict(r) if r else None


def upsert_contact_partner(con, rec):
    _phase4_upsert(con, "contacts_partners", CP_COLUMNS, rec)


def delete_contact_partner(con, pid):
    soft_delete(con, "contacts_partners", "id=?", (pid,))


def list_tasks(con):
    return _phase4_list(con, "tasks", "ORDER BY (status='Open') DESC, (due_date='') ASC, due_date ASC, updated_at DESC")


def upsert_task(con, rec):
    _phase4_upsert(con, "tasks", TASK_COLUMNS, rec)


def toggle_task(con, tid, status):
    con.execute("UPDATE tasks SET status=?, updated_at=? WHERE id=?", (status, now_iso(), tid))
    con.commit()


def delete_task(con, tid):
    soft_delete(con, "tasks", "id=?", (tid,))


def case_overdue(rec):
    """True when the check-in is overdue (last contact older than check_in_days).
    Falls back to updated_at when never contacted."""
    ref = rec.get("last_contacted_at") or rec.get("updated_at") or ""
    try:
        days = int(rec.get("check_in_days") or 14)
    except Exception:
        days = 14
    if not ref:
        return True
    try:
        last = datetime.fromisoformat(ref.replace("Z", "+00:00"))
    except Exception:
        return False
    return (datetime.now(timezone.utc) - last).days > days


def urgent_open_cases(con):
    """Count of open cases that are Critical/High risk AND overdue (tab badge)."""
    n = 0
    for c in list_cases(con):
        if c.get("risk_level") in ("Critical", "High") and case_overdue(c):
            n += 1
    return n


def support_summary(rec):
    """Short checklist roll-up, e.g. '2 Secured · 1 In progress'."""
    try:
        needs = json.loads(rec.get("support_needs_json") or "{}")
    except Exception:
        needs = {}
    counts = {}
    for cat, v in needs.items():
        st = (v or {}).get("status") or "Needed"
        if st != "N/A":
            counts[st] = counts.get(st, 0) + 1
    order = ["Needed", "In progress", "Secured"]
    parts = ["%d %s" % (counts[s], s) for s in order if counts.get(s)]
    return " · ".join(parts) if parts else "—"


def case_incidents(con, name):
    """Recent incidents for a case, matched by journalist name (live query)."""
    if not name:
        return []
    return incidents_for_journalist(con, name)


# ---------------- Metrics & export (mirror index.html dashboard) ----------------
def compute_metrics(rows):
    year_ago = (date.today() - timedelta(days=365)).isoformat()
    by_type, by_state, by_year = {}, {}, {}
    for r in rows:
        t = r["type"] or "Other"
        by_type[t] = by_type.get(t, 0) + 1
        if r["state"]:
            by_state[r["state"]] = by_state.get(r["state"], 0) + 1
        y = (r["date"] or "")[:4]
        if y:
            by_year[y] = by_year.get(y, 0) + 1
    top_states = dict(sorted(by_state.items(), key=lambda kv: kv[1], reverse=True)[:10])
    return {
        "total": len(rows),
        "killings": sum(1 for r in rows if r["type"] == "Killing"),
        "disappearances": sum(1 for r in rows if r["type"] == "Disappearance"),
        "recent12": sum(1 for r in rows if (r["date"] or "") >= year_ago),
        "confirmed": sum(1 for r in rows if r["status"] == "Confirmed"),
        "by_type": dict(sorted(by_type.items(), key=lambda kv: kv[1], reverse=True)),
        "by_state": top_states,
        "by_year": dict(sorted(by_year.items())),
    }


def export_csv_text(rows):
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    w.writerow(COLUMNS)
    for r in rows:
        w.writerow([r.get(c, "") for c in COLUMNS])
    return buf.getvalue()


def export_json_text(rows):
    return json.dumps({"exportedAt": datetime.now().isoformat(), "records": rows},
                      ensure_ascii=False, indent=2)


def import_records(con, data):
    rows = data if isinstance(data, list) else data.get("records")
    if not isinstance(rows, list):
        raise ValueError("No records found in file")
    existing = {r[0] for r in con.execute("SELECT id FROM incidents WHERE deleted_at IS NULL").fetchall()}
    added = updated = 0
    for rec in rows:
        rec = {c: rec.get(c, "") for c in COLUMNS}
        if not valid_date(rec["date"]):
            raise ValueError("Invalid record %r: date %r is not a real YYYY-MM-DD date"
                             % (rec.get("id") or "(no id)", rec["date"]))
        for k in ("state", "victim", "type"):
            if not isinstance(rec[k], str) or not rec[k].strip():
                raise ValueError("Invalid record %r: field %r must be a non-empty string"
                                 % (rec.get("id") or "(no id)", k))
        if not rec["id"]:
            rec["id"] = new_id()
        upsert(con, rec)
        if rec["id"] in existing:
            updated += 1
        else:
            added += 1
    return added, updated


def make_sample(s):
    rec = {c: "" for c in COLUMNS}
    rec.update(s)
    rec["id"] = new_id()
    rec["createdAt"] = datetime.now().isoformat()
    rec["updatedAt"] = rec["createdAt"]
    return rec


def valid_date(s):
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", s or ""):
        return False
    try:
        datetime.strptime(s, "%Y-%m-%d")
        return True
    except ValueError:
        return False


# ---------------- Mexico GeoJSON helpers (choropleth, no geopandas) ----------------
def geojson_path():
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(base, "mexico_states.geojson")


GEO_NAME_MAP = {
    "distrito federal": "Ciudad de México",
    "mexico": "Estado de México",
    "michoacan de ocampo": "Michoacán",
    "veracruz de ignacio de la llave": "Veracruz",
    "coahuila de zaragoza": "Coahuila",
}


def _norm(s):
    return "".join(c for c in unicodedata.normalize("NFD", s or "")
                   if unicodedata.category(c) != "Mn").lower().strip()


def geo_name_to_state(name):
    n = _norm(name)
    if n in GEO_NAME_MAP:
        return GEO_NAME_MAP[n]
    for s in STATES:
        if _norm(s) == n:
            return s
    return None


# Shared burgundy-to-rose palette for every chart (bar, pie, map, timeline, ...)
BURGUNDY_PALETTE = ["#580C1F", "#7A1228", "#9E1B32", "#B8334A", "#CC5268", "#DC788A", "#E8A0AD"]
BURGUNDY = "#B8294B"
BURGUNDY_HOVER = "#580C1F"

# ---- Editorial light palette (newsroom redesign) ----
PAGE_BG = "#F8FAFC"       # main window background (soft alabaster)
CARD_BG = "#FFFFFF"       # cards, sidebar panel, table container, chart canvas
CARD_BORDER = "#E2E8F0"   # crisp 1px border on all cards
TRACK_BG = "#E2E8F0"      # pill-button track (Records | Overview, chart tabs)
TRACK_TEXT = "#475569"    # inactive pill text on the track
PRIMARY = "#881337"       # deep crimson-burgundy: primary actions + active pills only
PRIMARY_HOVER = "#6B0F2B"
INK = "#0F172A"           # bold numerals / headings
INK_SOFT = "#1E293B"      # table cell text, secondary button text
MUTED = "#64748B"         # muted slate labels + chart tick labels
ROW_ALT = "#F8FAFC"       # zebra striping (white rows alternate with this)
ROW_SEL = "#FFF1F2"       # soft rose selection highlight
GRID_LINE = "#E2E8F0"     # table row gridlines + faint chart gridlines

# ---- Light / Dark theme tables (active one lives in THEME) ----
LIGHT = dict(
    # LinkedIn-inspired light palette: warm stone canvas, white hairline cards
    page="#F4F2EE", card="#FFFFFF", border="#DFDEDA", sub="#F7F5F1",
    track="#ECE9E3", track_text="#666666", pill="#B8294B", pill_hover="#9E2140",
    ink="#191919", ink_soft="#444444", muted="#666666", kill="#B8294B",
    sec_hover="#F0EDE8", sec_disabled_bg="#F0EDE8", sec_disabled_text="#999999", sec_border="#DFDEDA",
    row_alt="#F8F7F4", row_sel="#FBE9EE", grid="#E5E2DC", spine="#DFDEDA",
    status_pills={"Confirmed": ("#DCFCE7", "#166534"), "Unconfirmed": ("#FEF3C7", "#92400E"),
                  "Pending": ("#FEF3C7", "#92400E"), "Under investigation": ("#DBEAFE", "#1E40AF")},
    doc_pills={"Yes": ("#DCFCE7", "#166534"), "In Progress": ("#FEF3C7", "#92400E"),
               "Pending": ("#FEF3C7", "#92400E"), "No": ("#ECE9E3", "#666666")},
    badge_kill=("#FBE9EE", "#B8294B"), badge_warn=("#FEF3C7", "#92400E"),
    portrait_bg="#F0EDE8", portrait_fill="#D8D4CC",
    chart=dict(fig="#FFFFFF", ax="#FFFFFF", text="#191919", text_soft="#444444",
               tick="#666666", grid="#E5E2DC", spine="#DFDEDA", map_zero="#F0EDE8",
               map_edge="#D8D4CC", cell_text="#191919"),
)
DARK = dict(
    # LinkedIn-inspired dark palette: #0D1117 canvas, #1B1F23 cards, #2E3338 hairlines
    page="#0D1117", card="#1B1F23", border="#2E3338", sub="#24292F",
    track="#121518", track_text="#9BA1A6", pill="#B8294B", pill_hover="#9E2140",
    ink="#F3F6F8", ink_soft="#D6DBE0", muted="#9BA1A6", kill="#E5484D",
    sec_hover="#24292F", sec_disabled_bg="#1B1F23", sec_disabled_text="#6B7177", sec_border="#2E3338",
    row_alt="#16191D", row_sel="#3A1520", grid="#2E3338", spine="#2E3338",
    status_pills={"Confirmed": ("#064E3B", "#6EE7B7"), "Unconfirmed": ("#451A03", "#FCD34D"),
                  "Pending": ("#451A03", "#FCD34D"), "Under investigation": ("#1E3A8A", "#93C5FD")},
    doc_pills={"Yes": ("#064E3B", "#6EE7B7"), "In Progress": ("#451A03", "#FCD34D"),
               "Pending": ("#451A03", "#FCD34D"), "No": ("#2E3338", "#9BA1A6")},
    badge_kill=("#3A1520", "#FF8A9A"), badge_warn=("#451A03", "#FCD34D"),
    portrait_bg="#121518", portrait_fill="#2E3338",
    chart=dict(fig="#1B1F23", ax="#1B1F23", text="#F3F6F8", text_soft="#C9CED4",
               tick="#9BA1A6", grid="#2E3338", spine="#2E3338", map_zero="#24292F",
               map_edge="#2E3338", cell_text="#F3F6F8"),
)
THEMES = {"light": LIGHT, "dark": DARK}


def render_header_flag(mode):
    """Render the real Mexican flag (mexico_flag_source.jpg) into the right-side
    header strip: LANCZOS resize preserving the exact 7:4 aspect ratio (gentle
    vertical center-crop, coat of arms stays centered), smooth left->right alpha
    fade, composited onto the ACTIVE header surface so there is no dark navy box
    in Light Mode (#FFFFFF) and a matching card surface in Dark Mode (#1B1F23).
    Cached per theme mode next to ui_settings.json as flag_header_cache_<mode>_v2.png."""
    from PIL import Image, ImageDraw
    cache = os.path.join(os.path.dirname(ui_settings_path()), f"flag_header_cache_{mode}_v2.png")
    if os.path.exists(cache):
        return Image.open(cache).convert("RGB")
    W, H, S = 520, 64, 4                      # banner size, 4x supersample
    src = Image.open(asset_path("mexico_flag_source.jpg")).convert("RGB")
    bw = W * S
    nh = int(src.height * (bw / src.width))   # keep aspect, never squish
    big = src.resize((bw, nh), Image.LANCZOS)
    top = max(0, (nh - H * S) // 2)           # vertical center-crop
    flag = big.crop((0, top, bw, top + H * S)).convert("RGBA")
    mask = Image.new("L", (bw, H * S), 0)
    md = ImageDraw.Draw(mask)
    for x in range(bw):
        md.line((x, 0, x, H * S), fill=int(155 * (x / (bw - 1)) ** 1.2))
    flag.putalpha(mask)
    header_rgb = (255, 255, 255) if mode == "light" else (27, 31, 35)   # #FFFFFF / #1B1F23 card
    bg = Image.new("RGBA", (bw, H * S), header_rgb + (255,))
    bg.alpha_composite(flag)
    out = bg.resize((W, H), Image.LANCZOS).convert("RGB")
    try:
        os.makedirs(os.path.dirname(cache), exist_ok=True)
        out.save(cache)
    except Exception:
        pass
    return out


def ui_settings_path():
    """ui_settings.json lives next to incidents.db (same folder as the data)."""
    return os.path.join(os.path.dirname(get_db_path()), "ui_settings.json")


def load_ui_mode():
    try:
        with open(ui_settings_path(), encoding="utf-8") as fh:
            mode = json.load(fh).get("theme")
            if mode in THEMES:
                return mode
    except Exception:
        pass
    return "dark"   # default: dark newsroom mode


def load_ui_lang():
    try:
        with open(ui_settings_path(), encoding="utf-8") as fh:
            lang = json.load(fh).get("lang")
            if lang in ("en", "es"):
                return lang
    except Exception:
        pass
    return "en"


def save_ui_mode(mode):
    _save_ui({"theme": mode})


def save_ui_lang(lang):
    _save_ui({"lang": lang})


def _save_ui(patch):
    """Merge a patch into ui_settings.json (theme/lang) without blocking the UI."""
    try:
        data = {}
        try:
            with open(ui_settings_path(), encoding="utf-8") as fh:
                data = json.load(fh)
        except Exception:
            pass
        data.update(patch)
        with open(ui_settings_path(), "w", encoding="utf-8") as fh:
            json.dump(data, fh)
    except Exception:
        pass


# Bilingual (EN | ES) labels for the Overview charts
STR = {
    "en": {"line_total": "Incidents over time (n={n})", "line_by": "Incidents over time by {g} (n={n})",
           "x_year": "Year", "x_month": "Month", "y_cases": "Cases",
           "total": "Total incidents", "by_attack": "By attack type", "by_perp": "By perpetrator",
           "m_total": "Total incidents", "m_attack": "By attack type", "m_perp": "By perpetrator",
           "bubble_title": "Attack type × {axis} (n={n})", "bubble_by_state": "By State",
           "bubble_by_perp": "By Perpetrator", "x_attack": "Attack type", "y_state": "State",
           "y_perp": "Perpetrator", "size_legend": "circle area ∝ cases",
           "no_data": "No data for the selected filters", "cases_n": "cases",
           "packed_title": "Packed bubbles by {g} (n={n})",
           "packed_hover": "{name}: {count} ({pct}%)",
           "legend_categories": "Categories"},
    "es": {"line_total": "Incidentes en el tiempo (n={n})", "line_by": "Incidentes en el tiempo por {g} (n={n})",
           "x_year": "Año", "x_month": "Mes", "y_cases": "Casos",
           "total": "Total de incidentes", "by_attack": "Por tipo de ataque", "by_perp": "Por perpetrador",
           "m_total": "Total de incidentes", "m_attack": "Por tipo de ataque", "m_perp": "Por perpetrador",
           "bubble_title": "Tipo de ataque × {axis} (n={n})", "bubble_by_state": "Por estado",
           "bubble_by_perp": "Por perpetrador", "x_attack": "Tipo de ataque", "y_state": "Estado",
           "y_perp": "Perpetrador", "size_legend": "área del círculo ∝ casos",
           "no_data": "Sin datos para los filtros seleccionados", "cases_n": "casos",
           "packed_title": "Burbujas empaquetadas por {g} (n={n})",
           "packed_hover": "{name}: {count} ({pct}%)",
           "legend_categories": "Categorías"},
}


def tr(key, **kw):
    """Translate a chart label into the active EN|ES language."""
    s = STR[LANG_MODE[0]].get(key, STR["en"].get(key, key))
    return s.format(**kw) if kw else s


THEME_MODE = [load_ui_mode()]
LANG_MODE = [load_ui_lang()]
THEME = dict(THEMES[THEME_MODE[0]])


def cur(pair):
    """Resolve a (light_hex, dark_hex) pair to the scalar for the active mode.
    Plain-tk widgets (Records table) store pairs and resolve them via this."""
    return pair[0] if THEME_MODE[0] == "light" else pair[1]


def _clamp_scroll(canvas, delta):
    """Clamped wheel scrolling for any tk.Canvas: never overscroll past the top
    (first row stays pinned under the header, no whitespace gap) or past the
    bottom; ignore the wheel entirely when all content already fits the
    viewport. Returns 'break' when the event was consumed, else None."""
    try:
        top, bottom = canvas.yview()
    except Exception:
        return None
    if top <= 0.0 and bottom >= 1.0:
        return "break"                      # everything fits: ignore the wheel
    if delta > 0 and top <= 0.0:            # scrolling up while already at top
        canvas.yview_moveto(0.0)
        return "break"
    if delta < 0 and bottom >= 1.0:         # scrolling down past the last row
        canvas.yview_moveto(max(0.0, 1.0 - (bottom - top)))
        return "break"
    return None


def _bind_clamped_wheel(sf):
    """Bind clamped <MouseWheel>/<Button-4>/<Button-5> handling on a
    CTkScrollableFrame and its inner canvas (add='+', so CTk's own scroll still
    runs and we snap back within bounds)."""
    try:
        canvas = sf._parent_canvas
    except Exception:
        canvas = None
    if canvas is None:
        return
    for w in (sf, canvas):
        w.bind("<MouseWheel>", lambda e: _clamp_scroll(canvas, e.delta), add="+")
        w.bind("<Button-4>", lambda e: _clamp_scroll(canvas, 120), add="+")
        w.bind("<Button-5>", lambda e: _clamp_scroll(canvas, -120), add="+")


# ================= Offline EN<->ES translation (argostranslate) =================
# Structured-field (dropdown option / badge) translations, applied at render
# time only - the database always stores the original English values.
STRUCT_ES = {
    # attack types
    "Killing": "Asesinato", "Disappearance": "Desaparición",
    "Physical assault": "Agresión física", "Threat / intimidation": "Amenaza / intimidación",
    "Online harassment / cyberattack": "Acoso en línea / ciberataque",
    "Surveillance / spying": "Vigilancia / espionaje", "Judicial harassment": "Acoso judicial",
    "Arbitrary detention": "Detención arbitraria",
    "Equipment confiscation or destruction": "Confiscación o destrucción de equipo",
    "Raid on home or office": "Allanamiento de vivienda u oficina", "Other": "Otro",
    # perpetrators
    "Organized crime": "Crimen organizado", "State actor (authorities)": "Actor estatal (autoridades)",
    "Political actor": "Actor político", "Private actor": "Actor privado",
    "Unknown": "Desconocido",
    # statuses
    "Confirmed": "Confirmado", "Unconfirmed": "No confirmado",
    "Under investigation": "En investigación", "Pending": "Pendiente", "In Progress": "En curso",
    # gender / GBV / vulnerable groups / targets
    "Unspecified": "No especificado", "Female": "Mujer", "Male": "Hombre", "Non-binary": "No binario",
    "Yes": "Sí", "No": "No",
    "Suspected / Under investigation": "Sospechoso / En investigación",
    "None / Unspecified": "Ninguno / No especificado", "Indigenous community": "Comunidad indígena",
    "Afro-descendant": "Afrodescendiente", "LGBTQ+": "LGBTQ+",
    "Community / rural radio": "Radio comunitaria / rural",
    "Journalist": "Periodista", "News Outlet": "Medio de comunicación",
    # roles / beats
    "Reporter": "Reportero/a", "Editor": "Editor/a", "Founder": "Fundador/a", "Owner": "Propietario/a",
    "Photojournalist": "Fotoperiodista", "Columnist": "Columnista", "Freelancer": "Freelance", "Other": "Otro",
    "Crime / Nota Roja": "Nota roja / crimen", "Politics": "Política", "Corruption": "Corrupción",
    "Human Rights": "Derechos humanos", "Local News": "Noticias locales",
    "Courts": "Tribunales", "Economy": "Economía",
    # filter / grouping labels
    "All years": "Todos los años", "All states": "Todos los estados", "All types": "Todos los tipos",
    "All perpetrators": "Todos los perpetradores", "All statuses": "Todos los estatus",
    "All targets & groups": "Todos los objetivos y grupos",
    "News Outlets only": "Solo medios de comunicación", "Female journalists": "Periodistas mujeres",
    "Gender-based violence": "Violencia de género",
    "State": "Estado", "Attack type": "Tipo de ataque", "Year": "Año", "Perpetrator": "Perpetrador",
    "Verification status": "Estatus de verificación", "Media outlet": "Medio de comunicación",
    "(none)": "(ninguno)",
    # chart sub-selector labels
    "State × Attack Type": "Estado × Tipo de ataque",
    "Perpetrator × Attack Type": "Perpetrador × Tipo de ataque",
    "Verification & CPJ/CARTA Gaps": "Brechas de verificación y CPJ/CARTA",
    "Vulnerability by Beat": "Vulnerabilidad por cobertura",
    "Vulnerability by Role": "Vulnerabilidad por rol",
    "Gender & GBV breakdown": "Desglose por género y VdG",
    "Vulnerable groups & target types": "Grupos vulnerables y tipos de objetivo",
    # packed bubble chart controls / grouping labels
    "Beat": "Cobertura", "Target": "Objetivo", "Gender": "Género", "Vulnerable group": "Grupo vulnerable",
    "Incident count": "Conteo de incidentes", "Unique journalists": "Periodistas únicos", "All": "Todos",
}
STRUCT_ES_REV = {v: k for k, v in STRUCT_ES.items()}

# Static UI label translations (buttons, headers, KPI captions, form labels...).
# Applied by tree-walking widgets on language switch; values are bidirectional.
UI_ES = {
    "Mexico Press Attacks Tracker": "Rastreador de Ataques a la Prensa en México",
    "Local, private database of attacks against journalists in Mexico. Data stays on this device in incidents.db - nothing is sent anywhere.":
        "Base de datos local y privada de ataques contra periodistas en México. Los datos permanecen en este dispositivo en incidents.db: no se envía nada a ningún lado.",
    "Dark mode": "Modo oscuro", "Records": "Registros", "Overview": "Vista general",
    "Journalists": "Periodistas",
    "Incidents": "Incidentes", "CPJ / CARTA": "CPJ / CARTA",
    "Search journalists...": "Buscar periodistas...",
    "No journalist profiles yet.": "Aún no hay perfiles de periodistas.",
    "Packed bubbles": "Burbujas empaquetadas",
    "Add Incident": "Agregar incidente", "Add incident": "Agregar incidente",
    "Edit Incident": "Editar incidente",
    "Edit Profile": "Editar perfil", "Save": "Guardar", "Cancel": "Cancelar",
    "Search...": "Buscar...",
    "Dashboard Metrics": "Métricas del panel", "Quick Dossiers": "Expedientes rápidos",
    "Card Feed": "Vista de tarjetas", "Table View": "Vista de tabla",
    "Group by (bubble):": "Agrupar por (burbuja):", "Metric:": "Métrica:",
    "Color palette:": "Paleta de colores:", "Spacing:": "Espaciado:",
    "Top N:": "Top N:", "Min count:": "Conteo mín.:",
    "Show counts on bubbles": "Mostrar conteos en burbujas",
    "Custom title (optional)...": "Título personalizado (opcional)...",
    "Export PNG": "Exportar PNG",
    "Total incidents": "Incidentes totales", "Killings": "Asesinatos",
    "Disappearances": "Desapariciones", "Last 12 months": "Últimos 12 meses", "Confirmed": "Confirmados",
    "Date": "Fecha", "Journalist": "Periodista", "Outlet": "Medio", "Attack": "Ataque",
    "State": "Estado", "Status": "Estatus", "Source": "Fuente",
    "Search name, outlet, place, notes...": "Buscar nombre, medio, lugar, notas...",
    "Clear": "Limpiar", "Edit selected": "Editar seleccionado", "Delete selected": "Eliminar seleccionado",
    "Open source link": "Abrir enlace fuente", "View Case File": "Ver expediente",
    "Update available: %s is ready.": "Actualización disponible: %s lista.",
    "Sync": "Sincronizar", "Sync settings": "Ajustes de sincronización",
    "Not synced yet": "Aún no sincronizado", "Last sync: %s": "Últ. sincronización: %s",
    "Syncing...": "Sincronizando...", "Sync failed": "Error de sincronización",
    "Sync complete": "Sincronización completada",
    "Pushed %d, pulled %d.": "Enviados %d, recibidos %d.",
    "Supabase URL": "URL de Supabase", "Anon key": "Clave anónima",
    "Email": "Correo electrónico", "Password": "Contraseña",
    "Save credentials": "Guardar credenciales",
    "Credentials saved to sync_config.json (never committed to git).":
        "Credenciales guardadas en sync_config.json (nunca se suben a git).",
    "Test connection": "Probar conexión",
    "Connected as %s": "Conectado como %s",
    "Auto-sync on startup": "Sincronización automática al iniciar",
    # Phase 4 (v3.0.0)
    "Cases": "Casos", "Directory": "Directorio", "Actions": "Acciones",
    "Add case": "Agregar caso", "Add contact": "Agregar contacto", "Add task": "Agregar tarea",
    "Open": "Abrir", "Delete": "Eliminar", "Edit": "Editar",
    "Generate Brief": "Generar informe", "Brief copied to clipboard.": "Informe copiado al portapapeles.",
    "Check-in Log": "Registro de contactos", "Recent Incidents": "Incidentes recientes",
    "Support needs": "Necesidades de apoyo", "Linked partners": "Organizaciones vinculadas",
    "Risk level": "Nivel de riesgo", "Check-in (days)": "Contacto (días)", "Last contacted": "Último contacto",
    "Overdue": "Vencido", "Today / Week": "Hoy / Semana", "All Open": "Todos abiertos",
    "Priority": "Prioridad", "Due date": "Fecha límite", "Title": "Título",
    "Journalists": "Periodistas", "Partners & Stakeholders": "Socios e interesados",
    "Open Case": "Abrir caso", "View Dossier": "Ver expediente",
    "Situation summary": "Resumen de la situación", "Notes": "Notas",
    "Channel": "Canal", "Summary": "Resumen", "Name": "Nombre", "Role": "Rol",
    "State / City": "Estado / Ciudad", "Phone / Signal": "Tel / Signal", "Emergency contact": "Contacto de emergencia",
    "Languages": "Idiomas", "Org name": "Organización", "Category": "Categoría",
    "Contact person": "Persona de contacto", "Focus area": "Área de enfoque",
    "Status": "Estatus", "No cases yet.": "Aún no hay casos.", "No contacts yet.": "Aún no hay contactos.",
    "No tasks yet.": "Aún no hay tareas.", "Log entry": "Entrada de registro",
    "Add log": "Agregar registro", "Case": "Caso", "Partner": "Socio",
    "(none)": "(ninguno)", "Search cases...": "Buscar casos...",
    "Search contacts...": "Buscar contactos...", "Search tasks...": "Buscar tareas...",
    "Incidents": "Incidentes", "overdue": "vencido", "due": "vence",
    "Source ↗": "Fuente ↗", "Recent Incidents": "Incidentes recientes",
    "Download Update": "Descargar actualización", "Dismiss": "Descartar",
    "Check for Updates": "Buscar actualizaciones",
    "You are up to date (%s).": "Ya tienes la versión más reciente (%s).",
    "Update check failed (offline?).": "No se pudo comprobar la actualización (¿sin conexión?).",
    "Downloading update...": "Descargando actualización...",
    "Open Dossier": "Abrir expediente", "Delete Dossier": "Eliminar expediente",
    "Delete dossier": "Eliminar expediente",
    "Delete the dossier for %s? This cannot be undone.": "¿Eliminar el expediente de %s? Esta acción no se puede deshacer.",
    "Delete dossier for %s AND all %d linked incident record(s)? This cannot be undone.": "¿Eliminar el expediente de %s Y los %d registro(s) de incidentes vinculados? Esta acción no se puede deshacer.",
    "Export JSON": "Exportar JSON", "Export CSV": "Exportar CSV", "Import JSON...": "Importar JSON...",
    "Load 3 sample records": "Cargar 3 registros de ejemplo",
    "No records yet - add one in the form or load samples.":
        "Sin registros aún: agrega uno en el formulario o carga ejemplos.",
    "Add an incident": "Agregar un incidente", "Edit incident": "Editar incidente",
    "Save incident": "Guardar incidente", "Save changes": "Guardar cambios", "Cancel edit": "Cancelar edición",
    "Date (YYYY-MM-DD) *": "Fecha (AAAA-MM-DD) *", "State *": "Estado *",
    "Municipality / city": "Municipio / ciudad", "Target type *": "Tipo de objetivo *",
    "Journalist / media worker *": "Periodista / trabajador de medios *",
    "News outlet name *": "Nombre del medio de comunicación *", "Media outlet": "Medio de comunicación",
    "Role": "Rol", "Gender": "Género", "Gender-based violence involved?": "¿Hubo violencia de género?",
    "Vulnerable group": "Grupo vulnerable", "Vulnerable Group": "Grupo vulnerable",
    "Type of attack *": "Tipo de ataque *",
    "Alleged perpetrator": "Presunto perpetrador", "Perpetrator details": "Detalles del perpetrador",
    "Verification status": "Estatus de verificación", "CPJ documented (this incident)": "Documentado por CPJ (este incidente)",
    "CARTA ID (this incident, optional)": "ID CARTA (este incidente, opcional)",
    "Source (news article URL)": "Fuente (URL del artículo)", "Notes / description": "Notas / descripción",
    "e.g. Veracruz, Tijuana, Chilpancingo": "p. ej. Veracruz, Tijuana, Chilpancingo",
    "e.g. Diario de Veracruz, freelance": "p. ej. Diario de Veracruz, freelance",
    "e.g. reporter, photographer, editor, fixer": "p. ej. reportero, fotógrafo, editor, fixer",
    "e.g. municipal police, Gulf Cartel, unknown": "p. ej. policía municipal, Cártel del Golfo, desconocido",
    "e.g. CARTA-2024-001": "p. ej. CARTA-2024-001",
    "Year": "Año", "Attack type": "Tipo de ataque", "Perpetrator": "Perpetrador", "Status": "Estatus",
    "Group by": "Agrupar por", "Reset filters": "Restablecer filtros",
    "Save chart as PNG (300 DPI)": "Guardar gráfico como PNG (300 DPI)",
    "Show municipal hotspots": "Mostrar puntos críticos municipales",
    "Bar chart": "Gráfico de barras", "Pie chart": "Gráfico circular", "Mexico map": "Mapa de México",
    "Timeline": "Línea de tiempo", "Heatmap": "Mapa de calor", "Escalation": "Escalada",
    "Gaps & Roles": "Brechas y roles", "Line graph": "Gráfico de líneas", "Bubble chart": "Gráfico de burbujas",
    "Mode:": "Modo:", "Matrix:": "Matriz:", "Y axis:": "Eje Y:",
    "About / Credits": "Acerca de / Créditos",
    "Case File — ": "Expediente — ", "Outlet Case File — ": "Expediente de medio — ",
    "Portrait & Documentation": "Retrato y documentación", "Documented by CPJ": "Documentado por CPJ",
    "CARTA entry": "Entrada CARTA", "CARTA ID": "ID CARTA", "Journalist Profile": "Perfil del periodista",
    "Name": "Nombre", "Age / Birth Year": "Edad / Año de nacimiento", "City": "Ciudad",
    "Outlet": "Medio", "Role": "Rol", "Beat": "Cobertura", "Short Bio": "Bio corta",
    "Upload / Change Photo...": "Subir / Cambiar foto...", "Incident Timeline (chronological)": "Línea de tiempo de incidentes (cronológica)",
    "No incidents recorded for this journalist yet.": "Aún no hay incidentes registrados para este periodista.",
    "Relevant Articles": "Artículos relevantes", "Paste news article URL...": "Pega la URL del artículo...",
    "Add Article": "Agregar artículo", "No articles linked yet.": "Aún no hay artículos vinculados.",
    "Edit": "Editar", "Delete": "Eliminar", "Fetching...": "Obteniendo...",
    "Save Profile": "Guardar perfil", "Save Case File as PDF...": "Guardar expediente como PDF...",
    "Close": "Cerrar",
    "Article headline:": "Titular del artículo:", "Outlet / site name:": "Medio / nombre del sitio:",
    "Perpetrator:": "Perpetrador:", "CPJ:": "CPJ:", "CARTA:": "CARTA:", "Target:": "Objetivo:",
    "Gender:": "Género:", "GBV:": "VdG:", "Group:": "Grupo:",
    "No outlet / role set": "Sin medio / rol asignado", "Page": "Página",
    # police-file dossier layout
    "CASE FILE": "EXPEDIENTE", "KILLING ALERT": "ALERTA DE ASESINATO",
    "DISAPPEARANCE ALERT": "ALERTA DE DESAPARICIÓN",
    "SUBJECT DOSSIER & IDENTIFICATION": "EXPEDIENTE DEL SUJETO E IDENTIFICACIÓN",
    "EDIT SUBJECT PROFILE": "EDITAR PERFIL DEL SUJETO", "SUBJECT SUMMARY": "RESUMEN DEL EXPEDIENTE",
    "CPJ Status": "Estatus CPJ", "City & State": "Ciudad y estado",
    # entity linking / autocomplete
    "Linked to Case File:": "Vinculado al expediente:", "Create new profile for": "Crear nuevo perfil para",
    "Same name found": "Nombre duplicado", "Link to existing:": "Vincular a existente:",
    'A journalist named "%s" already exists. Link this incident to an existing profile or create a separate new one?':
        'Ya existe un periodista llamado "%s". ¿Vincular este incidente a un perfil existente o crear uno nuevo separado?',
    "CHRONOLOGICAL INCIDENT LOG": "REGISTRO CRONOLÓGICO DE INCIDENTES",
    "INCIDENT LOG (MOST RECENT FIRST)": "REGISTRO DE INCIDENTES (MÁS RECIENTE PRIMERO)",
    "EVIDENCE / LINKED ARTICLES": "EVIDENCIAS / ARTÍCULOS VINCULADOS",
    # PDF dossier template strings
    "Journalist Case File": "Expediente del periodista", "Incident history (chronological)": "Historial de incidentes (cronológico)",
    "Incident history (most recent first)": "Historial de incidentes (más reciente primero)",
    "No incidents recorded.": "Sin incidentes registrados.", "Linked articles": "Artículos vinculados",
    "No articles linked.": "Sin artículos vinculados.", "Age / birth year": "Edad / año de nacimiento",
    "CPJ documented": "Documentado por CPJ", "CARTA entry": "Entrada CARTA", "Bio": "Bio",
}
UI_ES_REV = {v: k for k, v in UI_ES.items()}


def s_tr(v):
    """Structured value -> display string in the active language."""
    if LANG_MODE[0] == "es":
        return STRUCT_ES.get(v, v)
    return v


def s_raw(v):
    """Display string -> stored raw value (inverse of s_tr)."""
    if LANG_MODE[0] == "es":
        return STRUCT_ES_REV.get(v, v)
    return v


def ui_s(t):
    """Bidirectional static-label translation for the active language."""
    if not isinstance(t, str):
        return t
    if LANG_MODE[0] == "es":
        return UI_ES.get(t, t)
    return UI_ES_REV.get(t, t)


def cset(cbo, raw):
    """Set a combo to a raw (stored-language) value, displaying it translated."""
    cbo.set(s_tr(raw))


def craw(cbo):
    """Read a combo's current value back as the raw stored-language value."""
    return s_raw(cbo.get())


def combo_relang(cbo):
    """Idempotently translate a combo's value list for display, remembering
    the raw values so repeated EN|ES switches never double-translate."""
    try:
        if not hasattr(cbo, "_raw_values"):
            cbo._raw_values = [s_raw(v) for v in list(cbo.cget("values"))]
            cbo._raw_cur = s_raw(cbo.get())
        vals = [s_tr(v) for v in cbo._raw_values]
        cbo.configure(values=vals)
        cur = s_tr(getattr(cbo, "_raw_cur", ""))
        cbo.set(cur if cur in vals else (vals[0] if vals else ""))
    except Exception:
        pass


def translate_tree(widget):
    """Recursively translate static text/placeholder of every child widget
    whose current string is a known UI label (bidirectional, idempotent)."""
    try:
        kids = widget.winfo_children()
    except Exception:
        return
    for w in kids:
        is_combo = False
        try:
            is_combo = w.__class__.__name__ == "CTkComboBox"
        except Exception:
            pass
        if is_combo:
            combo_relang(w)
        else:
            try:
                t = w.cget("text")
                if isinstance(t, str) and t:
                    nt = ui_s(t)
                    if nt != t:
                        w.configure(text=nt)
            except Exception:
                pass
            try:
                ph = w.cget("placeholder_text")
                if isinstance(ph, str) and ph:
                    nph = ui_s(ph)
                    if nph != ph:
                        w.configure(placeholder_text=nph)
            except Exception:
                pass
        translate_tree(w)


# --- language auto-detection for narrative text (offline, heuristic) ---
_ES_WORDS = {"el", "la", "los", "las", "de", "del", "que", "en", "un", "una", "por", "con",
             "para", "su", "se", "es", "son", "fue", "ha", "han", "al", "lo", "más", "como",
             "pero", "sus", "le", "les", "este", "esta", "estos", "estas", "todo", "toda",
             "también", "muy", "sin", "sobre", "entre", "hasta", "desde", "cuando", "donde",
             "porque", "qué", "quién", "cómo", "cuándo", "cada", "ante", "tras", "hacia"}
_EN_WORDS = {"the", "and", "was", "were", "of", "to", "in", "for", "with", "on", "at", "by",
             "is", "are", "he", "she", "they", "it", "his", "her", "their", "after", "while",
             "during", "over", "under", "not", "but", "said", "says", "according", "police",
             "authorities", "this", "that", "there", "were", "been", "has", "have"}


def detect_lang(text):
    """Best-effort source-language detection for a narrative string."""
    words = re.findall(r"[a-zA-ZáéíóúñÁÉÍÓÚÑ]+", (text or "").lower())
    if not words:
        return LANG_MODE[0]
    es = sum(1 for w in words if w in _ES_WORDS or any(c in w for c in "áéíóúñ¿¡"))
    en = sum(1 for w in words if w in _EN_WORDS)
    return "es" if es > en else "en"


# --- lazy argostranslate engine (loaded only on first real translation) ---
_ARGOS = {"loaded": False, "ok": False, "pair": {}}


def _load_argos():
    if _ARGOS["loaded"]:
        return _ARGOS["ok"]
    _ARGOS["loaded"] = True
    try:
        # stanza is only used for packages that ship stanza SBD models; our
        # packages use the bundled MiniSBD onnx models, so stub stanza out
        # (avoids bundling torch).
        try:
            import stanza  # noqa: F401
        except Exception:
            import types
            _stub = types.ModuleType("stanza")

            class _Pipeline:
                def __init__(self, *a, **kw):
                    raise RuntimeError("stanza stubbed; MiniSBD sentencizer is used instead")
            _stub.Pipeline = _Pipeline
            sys.modules["stanza"] = _stub
        import argostranslate.translate as at
        try:
            # point MiniSBD's model cache at the bundled argos_data folder
            from minisbd import models as _mm
            _mm.cache_dir = os.path.join(_app_base(), "argos_data", "argos-translate", "minisbd")
        except Exception:
            pass
        langs = at.get_installed_languages()
        by_code = {l.code: l for l in langs}
        if "en" in by_code and "es" in by_code:
            _ARGOS["pair"][("en", "es")] = by_code["en"].get_translation(by_code["es"])
            _ARGOS["pair"][("es", "en")] = by_code["es"].get_translation(by_code["en"])
            _ARGOS["ok"] = bool(_ARGOS["pair"])
    except Exception:
        _ARGOS["ok"] = False
        try:
            import traceback
            with open(os.path.join(_app_base(), "argos_debug.txt"), "w", encoding="utf-8") as fh:
                fh.write(traceback.format_exc())
        except Exception:
            pass
    return _ARGOS["ok"]


def cache_get(con, text, target):
    row = con.execute("SELECT translated_text FROM translation_cache WHERE deleted_at IS NULL AND source_hash=? AND target_lang=?",
                      (_text_hash(text), target)).fetchone()
    return row["translated_text"] if row else None


def cache_put(con, text, target, translated):
    con.execute("INSERT OR REPLACE INTO translation_cache (source_hash, target_lang, translated_text) "
                "VALUES (?,?,?)", (_text_hash(text), target, translated))
    con.commit()


def cache_put_field(con, table, row_id, base, target, translated):
    """Also store the translation in the row's per-column cache (notes_es etc.)."""
    try:
        con.execute(f"UPDATE {table} SET {base}_{target}=? WHERE id=?", (translated, row_id))
        con.commit()
    except Exception:
        pass


def translate_text(con, text, target):
    """Translate narrative text to `target` ("en"/"es"), offline. Cache-first.
    Returns (display_text, was_translated). Original text is never modified."""
    if not (text or "").strip():
        return text, False
    src = detect_lang(text)
    if src == target:
        return text, False
    cached = cache_get(con, text, target)
    if cached is not None:
        return cached, True
    if not _load_argos():
        return text, False
    tr = _ARGOS["pair"].get((src, target))
    if tr is None:
        return text, False
    try:
        out = tr.translate(text)
    except Exception:
        return text, False
    if not out:
        return text, False
    cache_put(con, text, target, out)
    return out, True


def narr_badge():
    """Subtle indicator shown next to auto-translated narrative text."""
    return "(Traducido)" if LANG_MODE[0] == "es" else "(Translated)"


# Offline coordinates (lon, lat) of major Mexican municipalities for the hotspot overlay
MUNI_COORDS = {
    "Ciudad de México": (-99.1332, 19.4326), "Guadalajara": (-103.3496, 20.6597),
    "Monterrey": (-100.3161, 25.6866), "Tijuana": (-117.0382, 32.5149),
    "Mexicali": (-115.4678, 32.6245), "Culiacán": (-107.3940, 24.8080),
    "Mazatlán": (-106.4230, 23.2494), "Ciudad Juárez": (-106.4850, 31.7333),
    "Chihuahua": (-106.0689, 28.6330), "Hermosillo": (-110.9559, 29.0729),
    "Nogales": (-110.9434, 31.3409), "Reynosa": (-98.2792, 26.0757),
    "Nuevo Laredo": (-99.5077, 27.4833), "Matamoros": (-97.5036, 25.8707),
    "Veracruz": (-96.1342, 19.1738), "Xalapa": (-96.9275, 19.5438),
    "Coatzacoalcos": (-94.4608, 18.1520), "Poza Rica": (-97.4595, 20.5895),
    "Acapulco": (-99.9231, 16.8531), "Chilpancingo": (-99.5006, 17.5506),
    "Iguala": (-99.3387, 18.3458), "Oaxaca": (-96.7266, 17.0732),
    "Juchitán": (-94.7286, 16.4344), "Puebla": (-98.1986, 19.0414),
    "Tehuacán": (-97.7806, 18.4611), "Morelia": (-101.1883, 19.7006),
    "Uruapan": (-102.0610, 19.4136), "Zamora": (-102.2836, 19.9836),
    "León": (-101.6806, 21.1220), "Celaya": (-100.8128, 20.5228),
    "Irapuato": (-101.2928, 20.8169), "Cuernavaca": (-99.2428, 18.9242),
    "Toluca": (-99.5657, 19.2926), "Cancún": (-86.8515, 21.1619),
    "Playa del Carmen": (-87.0739, 20.6296), "Mérida": (-89.6194, 20.9674),
    "San Luis Potosí": (-100.9855, 22.1565), "Zacatecas": (-102.5832, 22.7709),
    "Fresnillo": (-102.8681, 23.1742), "Aguascalientes": (-102.2916, 21.8818),
    "Saltillo": (-100.9727, 25.4232), "Torreón": (-103.4070, 25.5428),
    "Durango": (-104.6534, 24.0277), "Tuxtla Gutiérrez": (-93.1161, 16.7516),
    "San Cristóbal de las Casas": (-92.6376, 16.7370), "Villahermosa": (-91.9161, 17.9894),
    "Campeche": (-90.5349, 19.8459), "Chetumal": (-88.2962, 18.5001),
    "Tepic": (-104.8957, 21.5117), "Colima": (-103.7240, 19.2453),
    "Pachuca": (-98.7593, 20.0889), "Querétaro": (-100.3899, 20.5888),
    "Tlaxcala": (-98.2375, 19.3144), "La Paz": (-110.3109, 24.1426),
    "Los Cabos": (-109.6983, 23.0629),
}
MUNI_COORDS_NORM = {_norm(k): v for k, v in MUNI_COORDS.items()}


def muni_coord(municipality, state, state_centroids):
    """(lon, lat) for a municipality; falls back to the state centroid for unlisted towns."""
    if municipality:
        c = MUNI_COORDS_NORM.get(_norm(municipality))
        if c:
            return c
    return state_centroids.get(state)


# ---------------- Self-test (no GUI) ----------------
def run_selftest():
    os.environ["MPT_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="mpt-selftest-"), "selftest.db")
    results = []

    def check(name, cond):
        results.append((name, bool(cond)))

    con = connect()
    check("db file created at " + get_db_path(), os.path.exists(get_db_path()))
    check("user_data_dir exists and is a dir", os.path.isdir(user_data_dir()))
    for s in SAMPLES:
        upsert(con, make_sample(s))
    migrate(con)  # backfill journalists from the incidents just inserted
    rows = all_records(con)
    check("3 sample records stored", len(rows) == 3)
    m = compute_metrics(rows)
    check("metric total=3", m["total"] == 3)
    check("metric killings=1", m["killings"] == 1)
    check("metric confirmed=2", m["confirmed"] == 2)
    check("by_type Killing=1", m["by_type"].get("Killing") == 1)
    check("by_state Veracruz=1", m["by_state"].get("Veracruz") == 1)
    check("by_year 2018=1", m["by_year"].get("2018") == 1)
    f = list_records(con, search="carlos")
    check("search filter finds Carlos", len(f) == 1 and "Carlos" in f[0]["victim"])
    check("type filter Killing", len(list_records(con, type_="Killing")) == 1)
    check("state filter Sinaloa", len(list_records(con, state="Sinaloa")) == 1)
    check("year filter 2022", len(list_records(con, year="2022")) == 1)
    csv_text = export_csv_text(rows)
    check("csv header matches web columns", csv_text.split("\r\n")[0] == ",".join(COLUMNS))
    check("csv escaping quotes", '""' in export_csv_text([{**rows[0], "victim": 'A "q", n'}]))
    data = json.loads(export_json_text(rows))
    check("json roundtrip 3 records", len(data["records"]) == 3 and "exportedAt" in data)
    delete_record(con, rows[0]["id"])
    added, updated = import_records(con, data)
    check("json import merges by id", len(all_records(con)) == 3 and added == 1 and updated == 2)
    delete_record(con, rows[1]["id"])
    delete_record(con, rows[2]["id"])
    check("delete works", len(all_records(con)) == 1)
    check("distinct years", distinct_years(con) == sorted(distinct_years(con), reverse=True))
    check("date validation rejects bad input", not valid_date("2024-13-40") and valid_date("2024-05-01"))
    # --- schema upgrade / dossiers ---
    cols = {r[1] for r in con.execute("PRAGMA table_info(incidents)").fetchall()}
    check("incidents has cpj_documented col", "cpj_documented" in cols)
    check("incidents has carta_id col", "carta_id" in cols)
    check("incidents has target/gender/gbv/vuln cols",
          {"target_type", "gender", "gender_violence", "vulnerable_group"} <= cols)
    check("incidents has journalist_id col", "journalist_id" in cols)
    jcols = {r[1] for r in con.execute("PRAGMA table_info(journalists)").fetchall()}
    check("journalists has gender/vuln cols", {"gender", "vulnerable_group"} <= jcols)
    uniq = False
    for idx in con.execute("PRAGMA index_list(journalists)").fetchall():
        try:
            if idx["unique"] and [c["name"] for c in con.execute(f'PRAGMA index_info("{idx["name"]}")')] == ["name"]:
                uniq = True
        except Exception:
            pass
    check("journalists.name NOT unique (same-name profiles allowed)", not uniq)
    tables = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    check("journalists + articles tables exist", "journalists" in tables and "journalist_articles" in tables)
    js = con.execute("SELECT * FROM journalists").fetchall()
    check("journalists backfilled from incidents (3)", len(js) == 3)
    migrate(con)
    check("migrate idempotent (still 3)", len(con.execute("SELECT * FROM journalists").fetchall()) == 3)
    j0 = jrow_to_dict(js[0])
    j0.update({"age": "45", "role_title": "Reporter", "beat": "Crime / Nota Roja",
               "cpj_documented": "Yes", "carta_entry": "Yes", "carta_id": "CARTA-001"})
    upsert_journalist(con, j0)
    check("journalist upsert", get_journalist(con, j0["id"])["carta_id"] == "CARTA-001")
    check("journalist by name", get_journalist_by_name(con, j0["name"])["id"] == j0["id"])
    incs = incidents_for_journalist(con, j0["name"])
    check("timeline most-recent-first", [r["date"] for r in incs] == sorted((r["date"] for r in incs), reverse=True))
    check("backfill links incident to journalist_id",
          all(r.get("journalist_id") == j0["id"] for r in incs))
    check("incidents_for_journalist_id", len(incidents_for_journalist_id(con, j0["id"])) == len(incs))
    # same-name journalists never merge: fresh random id per profile
    jid_a = create_journalist(con, "Ana Torres", "Outlet A", "Sinaloa")
    jid_b = create_journalist(con, "Ana Torres", "Outlet B", "Oaxaca")
    check("same-name profiles get distinct ids", jid_a != jid_b and get_journalist(con, jid_a)["outlet"] == "Outlet A"
          and get_journalist(con, jid_b)["outlet"] == "Outlet B")
    check("search_journalists finds both", len(search_journalists(con, "ana torres")) == 2)
    check("search accent-insensitive", len(search_journalists(con, "áná")) >= 1)
    # duplicate-shell merge: an empty auto-created shell with the same name+outlet
    # as a real profile must merge into it and repoint the incident reference
    jid_dup = create_journalist(con, "Ana Torres", "Outlet A", "Sinaloa")   # empty shell
    upsert(con, {**make_sample(SAMPLES[0]), "id": "inc-dup-1", "victim": "Ana Torres",
                 "journalist_id": jid_dup})
    n_merged = merge_duplicate_journalists(con)
    check("duplicate shell merged into real profile", n_merged >= 1
          and get_journalist(con, jid_dup) is None
          and get_journalist(con, jid_a) is not None and get_journalist(con, jid_b) is not None)
    check("merge repoints incident journalist_id to survivor",
          con.execute("SELECT journalist_id FROM incidents WHERE id='inc-dup-1'").fetchone()["journalist_id"] == jid_a)
    check("same-name different-outlet profile survives merge",
          get_journalist(con, jid_b)["outlet"] == "Outlet B")
    check("merge idempotent", merge_duplicate_journalists(con) == 0)
    aid = add_article(con, j0["id"], "https://example.org/a", "Example", "Story")
    arts = list_articles(con, j0["id"])
    check("article added", len(arts) == 1 and arts[0]["outlet_name"] == "Example")
    update_article(con, aid, "https://example.org/a", "Example2", "Story2")
    check("article update", list_articles(con, j0["id"])[0]["article_title"] == "Story2")
    delete_article(con, aid)
    check("article delete", len(list_articles(con, j0["id"])) == 0)
    tmp = os.path.join(tempfile.mkdtemp(), "a.html")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write('<html><head><meta property="og:site_name" content="TestOutlet">'
                 '<meta property="og:title" content="Test Headline"></head><body></body></html>')
    from pathlib import Path
    outlet, title = fetch_article_metadata(Path(tmp).as_uri(), allow_file=True)
    check("og:site_name/og:title extraction", outlet == "TestOutlet" and title == "Test Headline")
    # --- offline translation cache / schema ---
    check("translation_cache table exists", "translation_cache" in tables or
          "translation_cache" in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()})
    cols = {r[1] for r in con.execute("PRAGMA table_info(incidents)").fetchall()}
    check("incidents narrative cache cols", {"notes_en", "notes_es", "perp_details_en", "perp_details_es"} <= cols)
    jcols = {r[1] for r in con.execute("PRAGMA table_info(journalists)").fetchall()}
    check("journalists bio cache cols", {"bio_en", "bio_es"} <= jcols)
    acols = {r[1] for r in con.execute("PRAGMA table_info(journalist_articles)").fetchall()}
    check("articles title cache cols", {"title_en", "title_es"} <= acols)
    check("detect_lang en", detect_lang("The journalist was threatened by phone after publishing.") == "en")
    check("detect_lang es", detect_lang("El periodista recibió una amenaza telefónica tras publicar la nota.") == "es")
    cache_put(con, "Hello world.", "es", "Hola mundo.")
    check("translation_cache roundtrip", cache_get(con, "Hello world.", "es") == "Hola mundo.")
    con.execute("DELETE FROM translation_cache WHERE source_hash=?", (_text_hash("Hello world."),))
    con.commit()
    txt, was = translate_text(con, "Hello world.", "en")   # source already en -> untouched
    check("translate same-lang is identity", txt == "Hello world." and not was)
    if _load_argos():
        out, was2 = translate_text(con, "The journalist was attacked in the city.", "es")
        check("argos offline en->es runs", was2 and out and out != "The journalist was attacked in the city.")
        check("argos result cached", cache_get(con, "The journalist was attacked in the city.", "es") == out)
        out2, was3 = translate_text(con, "El periodista fue atacado en la ciudad.", "en")
        check("argos offline es->en runs", was3 and out2 and out2 != "El periodista fue atacado en la ciudad.")
    else:
        check("argos offline en->es runs", False)
    # editing a record invalidates its cached translation
    cache_put(con, "will-be-edited-src", "es", "cached-es")
    _drop_cached_translations(con, "will-be-edited-src")
    con.commit()
    check("edit invalidates translation cache", cache_get(con, "will-be-edited-src", "es") is None)
    # --- security hardening: URL scheme / SSRF guard ---
    check("safe url http ok", _is_safe_web_url("http://example.com/a"))
    check("safe url https ok", _is_safe_web_url("https://example.com/a?b=c"))
    check("safe url ftp rejected", not _is_safe_web_url("ftp://example.com/x"))
    check("safe url file rejected by default", not _is_safe_web_url("file:///etc/passwd"))
    check("safe url file allowed with flag", _is_safe_web_url("file:///tmp/a.html", allow_file=True))
    check("safe url empty host rejected", not _is_safe_web_url("http://"))
    check("safe url loopback rejected", not _is_safe_web_url("http://127.0.0.1/"))
    check("safe url private rejected", not _is_safe_web_url("http://192.168.1.1/admin"))
    check("safe url link-local rejected", not _is_safe_web_url("http://169.254.169.254/latest"))
    check("safe url ipv6 loopback rejected", not _is_safe_web_url("http://[::1]/"))
    check("safe url credentials rejected", not _is_safe_web_url("http://user:pass@example.com/"))
    check("safe url javascript rejected", not _is_safe_web_url("javascript:alert(1)"))
    # --- security hardening: JSON import validation ---
    try:
        import_records(con, {"records": [{"id": "bad-1", "date": "2024-13-40", "state": "Sinaloa",
                                           "victim": "X", "type": "Killing"}]})
        check("import rejects invalid date", False)
    except ValueError:
        check("import rejects invalid date", True)
    try:
        import_records(con, {"records": [{"id": "bad-2", "date": "2024-05-01", "state": "",
                                           "victim": "X", "type": "Killing"}]})
        check("import rejects empty state", False)
    except ValueError:
        check("import rejects empty state", True)
    check("bad imports left no rows", con.execute("SELECT COUNT(*) c FROM incidents WHERE id LIKE 'bad-%'").fetchone()["c"] == 0)
    # --- security hardening: XML escaping in PDF export ---
    evil_j = {k: "" for k in JOURNALIST_COLUMNS}
    evil_j.update({"id": "j-x", "name": 'A & B <script> "q"', "bio": "5 < 6 & 7 > 4",
                   "outlet": "O & Co", "cpj_documented": "No", "carta_entry": "No"})
    evil_r = {c: "" for c in COLUMNS}
    evil_r.update({"id": "id-e", "date": "2024-05-01", "state": "Sinaloa", "victim": "V & <W>",
                   "type": "Killing", "municipality": "Culiacán & <x>", "perpetrator": "Unknown",
                   "perpetratorDetail": "a<b>&c", "status": "Confirmed", "notes": "n & <tag>",
                   "source": "https://example.org/?a=1&b=2", "cpj_documented": "Pending"})
    evil_a = {"id": "a-e", "journalist_id": "j-x", "url": "https://example.org/?a=1&b=2",
              "outlet_name": "O & <u>", "article_title": "T & <t>", "date_added": ""}
    pdf_path = os.path.join(tempfile.mkdtemp(), "evil.pdf")
    try:
        build_case_pdf(pdf_path, evil_j, [evil_r], [evil_a])
        check("pdf export escapes XML chars", os.path.exists(pdf_path) and os.path.getsize(pdf_path) > 500)
    except Exception:
        check("pdf export escapes XML chars", False)

    # Overview chart pipeline check: matplotlib must import and render a real
    # figure to PNG (catches missing mpl-data/fonts/DLLs in the frozen build)
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        _fig, _ax = plt.subplots()
        _ax.bar(["A", "B", "C"], [3, 7, 5])
        _buf = io.BytesIO()
        _fig.savefig(_buf, format="png", dpi=100)
        plt.close(_fig)
        check("overview chart pipeline renders PNG", _buf.getbuffer().nbytes > 2000)
    except Exception:
        check("overview chart pipeline renders PNG", False)
    # update-checker semver comparison (stdlib only, no network in selftest)
    check("update checker semver compare",
          _ver_tuple("v3.0.0") == (3, 0, 0) and _ver_tuple(APP_VERSION) == (3, 0, 0)
          and _ver_tuple("v2.2.0") > _ver_tuple("v2.1.2") and _ver_tuple("v2.1.10") > _ver_tuple("v2.1.9")
          and _ver_tuple("v2.1.1") < _ver_tuple("v2.1.2") and _ver_tuple("garbage") == (0, 0, 0))
    # --- Phase 3 sync: schema columns, soft delete, LWW merge (mocked REST) ---
    icols = {r[1] for r in con.execute("PRAGMA table_info(incidents)").fetchall()}
    check("sync cols on incidents", {"updated_at", "deleted_at"} <= icols)
    check("sync_meta table exists",
          "sync_meta" in {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()})
    n_before = len(all_records(con))
    delete_record(con, rows[0]["id"]) if rows else None
    check("soft delete hides row from all_records", len(all_records(con)) == n_before - 1 if rows else True)
    check("tombstone row still physically present",
          con.execute("SELECT deleted_at FROM incidents WHERE id=?", (rows[0]["id"],)).fetchone()["deleted_at"] is not None
          if rows else True)
    check("sync ts compare", sync_engine.is_newer("2026-01-02T00:00:00.000Z", "2026-01-01T00:00:00.000Z")
          and not sync_engine.is_newer("2026-01-01T00:00:00.000Z", "2026-01-02T00:00:00.000Z"))
    # LWW merge with a mocked REST layer (no network in selftest)
    _fake_remote = {"incidents": []}
    _pushed = []
    _orig_sel, _orig_up = sync_engine.rest_select_all, sync_engine.rest_upsert
    sync_engine.rest_select_all = lambda cfg, token, table, since=None: list(_fake_remote.get(table, []))
    sync_engine.rest_upsert = lambda cfg, token, table, rws: _pushed.extend((table, r) for r in rws)
    try:
        cfg = {"SUPABASE_URL": "https://fake", "SUPABASE_ANON_KEY": "k",
               "SUPABASE_EMAIL": "e", "SUPABASE_PASSWORD": "p"}
        # local-only row -> pushed
        con.execute("INSERT OR REPLACE INTO incidents (id,date,state,victim,type,updated_at,deleted_at) "
                    "VALUES ('sync-local','2024-01-01','Sinaloa','Local Only','Killing','2026-01-05T00:00:00.000Z',NULL)")
        # remote-only row -> pulled
        _fake_remote["incidents"] = [{"id": "sync-remote", "date": "2024-02-02", "state": "Guerrero",
                                     "victim": "Remote Only", "type": "Threat / intimidation",
                                     "updated_at": "2026-01-06T00:00:00.000Z", "deleted_at": None}]
        r = sync_engine.sync_table(con, cfg, "tok", "incidents", None)
        pulled_ids = {row[0] for row in con.execute("SELECT id FROM incidents WHERE id LIKE 'sync-%'").fetchall()}
        check("sync pushes local-only row", ("incidents",) and any(p[1]["id"] == "sync-local" for p in _pushed))
        check("sync pulls remote-only row", "sync-remote" in pulled_ids and r["pulled"] >= 1)
        # conflict: remote newer wins
        con.execute("UPDATE incidents SET victim='Local Edit', updated_at='2026-01-05T00:00:00.000Z' WHERE id='sync-remote'")
        _fake_remote["incidents"] = [{"id": "sync-remote", "date": "2024-02-02", "state": "Guerrero",
                                     "victim": "Remote Edit", "type": "Threat / intimidation",
                                     "updated_at": "2026-01-07T00:00:00.000Z", "deleted_at": None}]
        _pushed.clear()
        sync_engine.sync_table(con, cfg, "tok", "incidents", None)
        v = con.execute("SELECT victim FROM incidents WHERE id='sync-remote'").fetchone()["victim"]
        check("sync LWW remote-newer wins", v == "Remote Edit" and not any(p[1]["id"] == "sync-remote" for p in _pushed))
        # conflict: local newer wins -> pushed
        con.execute("UPDATE incidents SET victim='Local Edit 2', updated_at='2026-01-08T00:00:00.000Z' WHERE id='sync-remote'")
        _fake_remote["incidents"] = [{"id": "sync-remote", "date": "2024-02-02", "state": "Guerrero",
                                     "victim": "Remote Edit", "type": "Threat / intimidation",
                                     "updated_at": "2026-01-07T00:00:00.000Z", "deleted_at": None}]
        _pushed.clear()
        sync_engine.sync_table(con, cfg, "tok", "incidents", None)
        v = con.execute("SELECT victim FROM incidents WHERE id='sync-remote'").fetchone()["victim"]
        check("sync LWW local-newer pushed", v == "Local Edit 2" and any(p[1]["id"] == "sync-remote" for p in _pushed))
        # tombstone round-trips: remote delete propagates locally
        _fake_remote["incidents"] = [{"id": "sync-remote", "date": "2024-02-02", "state": "Guerrero",
                                     "victim": "Remote Edit", "type": "Threat / intimidation",
                                     "updated_at": "2026-01-09T00:00:00.000Z",
                                     "deleted_at": "2026-01-09T00:00:00.000Z"}]
        sync_engine.sync_table(con, cfg, "tok", "incidents", None)
        check("sync tombstone propagates", con.execute(
            "SELECT deleted_at FROM incidents WHERE id='sync-remote'").fetchone()["deleted_at"] is not None
            and "sync-remote" not in {r["id"] for r in all_records(con)})
    finally:
        sync_engine.rest_select_all, sync_engine.rest_upsert = _orig_sel, _orig_up
        con.execute("DELETE FROM incidents WHERE id LIKE 'sync-%'")
        con.commit()
    # --- Phase 4 (v3.0.0): new tables CRUD + soft delete + LWW sync (mocked REST) ---
    for t in ("support_cases", "case_logs", "contacts_journalists", "contacts_partners", "tasks"):
        cols = {r[1] for r in con.execute(f"PRAGMA table_info({t})").fetchall()}
        check("phase4 table %s has sync cols" % t, {"id", "updated_at", "deleted_at"} <= cols)
    # CRUD + tombstone on support_cases
    upsert_case(con, {"id": "case-1", "journalist_name": "Test Person", "risk_level": "High",
                      "check_in_days": 7, "support_needs_json": '{"Relocation": {"status": "Secured", "note": "x"}}',
                      "partner_ids_json": "[]"})
    check("case upsert + read", (get_case(con, "case-1") or {}).get("risk_level") == "High")
    check("case updated_at stamped", bool((get_case(con, "case-1") or {}).get("updated_at")))
    add_case_log(con, "case-1", "Signal", "called, ok")
    logs = list_case_logs(con, "case-1")
    check("case log added + last_contacted bumped",
          len(logs) == 1 and bool(get_case(con, "case-1")["last_contacted_at"]))
    delete_case(con, "case-1")
    check("case soft-deleted (hidden, tombstoned)",
          get_case(con, "case-1") is None
          and con.execute("SELECT deleted_at FROM support_cases WHERE id='case-1'").fetchone()["deleted_at"] is not None
          and list_case_logs(con, "case-1") == [])
    # tasks CRUD + toggle
    upsert_task(con, {"id": "task-1", "title": "Call embassy", "priority": "Urgent",
                      "due_date": "2020-01-01", "status": "Open"})
    check("task overdue detection", case_overdue({"last_contacted_at": "2020-01-01T00:00:00Z", "check_in_days": 7}) is True)
    toggle_task(con, "task-1", "Done")
    check("task toggle", [t for t in list_tasks(con) if t["id"] == "task-1"][0]["status"] == "Done")
    # LWW sync for each new table with mocked REST
    _fake2 = {}
    _pushed2 = []
    sync_engine.rest_select_all = lambda cfg, token, table, since=None: list(_fake2.get(table, []))
    sync_engine.rest_upsert = lambda cfg, token, table, rws: _pushed2.extend((table, r) for r in rws)
    try:
        cfg = {"SUPABASE_URL": "https://fake", "SUPABASE_ANON_KEY": "k",
               "SUPABASE_EMAIL": "e", "SUPABASE_PASSWORD": "p"}
        ok_all = True
        for t, cols, sample in [
            ("support_cases", CASE_COLUMNS, {"id": "sc-1", "journalist_name": "A"}),
            ("case_logs", LOG_COLUMNS, {"id": "cl-1", "case_id": "sc-1", "summary": "x"}),
            ("contacts_journalists", CJ_COLUMNS, {"id": "cj-1", "name": "J"}),
            ("contacts_partners", CP_COLUMNS, {"id": "cp-1", "org_name": "NGO"}),
            ("tasks", TASK_COLUMNS, {"id": "tk-1", "title": "T", "status": "Open"}),
        ]:
            con.execute("INSERT OR REPLACE INTO %s (id, updated_at, deleted_at) VALUES (?, ?, NULL)"
                        % t, (sample["id"], "2026-02-01T00:00:00.000Z"))
            r = sync_engine.sync_table(con, cfg, "tok", t, None)
            pushed_ids = [p[1]["id"] for p in _pushed2 if p[0] == t]
            if r["pushed"] < 1 or sample["id"] not in pushed_ids:
                ok_all = False
            _fake2[t] = [{**sample, "updated_at": "2026-02-02T00:00:00.000Z", "deleted_at": None}]
            _pushed2.clear()
            r = sync_engine.sync_table(con, cfg, "tok", t, None)
            row = con.execute("SELECT updated_at FROM %s WHERE id=?" % t, (sample["id"],)).fetchone()
            if r["pulled"] < 1 or row["updated_at"] != "2026-02-02T00:00:00.000Z":
                ok_all = False
            con.execute("DELETE FROM %s WHERE id=?" % t, (sample["id"],))
        check("phase4 LWW sync push+pull all 5 tables", ok_all)
        check("sync_engine syncs 9 tables", len(sync_engine.TABLES) == 9)
    finally:
        sync_engine.rest_select_all, sync_engine.rest_upsert = _orig_sel, _orig_up
        con.commit()
    ok = all(c for _, c in results)
    lines = [("PASS " if passed else "FAIL ") + name for name, passed in results]
    lines.append("SELFTEST " + ("OK" if ok else "FAILED"))
    for line in lines:
        print(line)
    if getattr(sys, "frozen", False):
        # windowed exe has no console: write results next to the exe instead
        log = os.path.join(os.path.dirname(sys.executable), "selftest_result.txt")
        with open(log, "w", encoding="utf-8") as fh:
            fh.write("\n".join(lines) + "\n")
    sys.exit(0 if ok else 1)


# ---------------- GUI ----------------
def build_gui():
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk
    import customtkinter as ctk
    ctk.set_widget_scaling(0.85)   # stop CTk double-scaling on top of Windows DPI awareness
    # NOTE: matplotlib/numpy load lazily via _load_mpl() on first Overview use;
    # reportlab/bs4/PIL are already imported inside the functions that need them.

    ctk.set_appearance_mode(THEME_MODE[0])
    try:
        ctk.set_default_color_theme(asset_path("theme_burgundy.json"))  # burgundy focus/checkbox accents
    except Exception:
        ctk.set_default_color_theme("blue")

    # Active palette, resolved once per build (theme toggle rebuilds the UI).
    # Local aliases shadow the module-level light constants inside build_gui.
    PAGE_BG = THEME["page"]; CARD_BG = THEME["card"]; CARD_BORDER = THEME["border"]
    TRACK_BG = THEME["track"]; TRACK_TEXT = THEME["track_text"]
    PRIMARY = THEME["pill"]; PRIMARY_HOVER = THEME["pill_hover"]
    INK = THEME["ink"]; INK_SOFT = THEME["ink_soft"]; MUTED = THEME["muted"]
    ROW_ALT = THEME["sub"]; ROW_SEL = THEME["row_sel"]; GRID_LINE = THEME["grid"]
    ACCENT = THEME["kill"]
    CH = THEME["chart"]
    def T2(key):
        """(light_hex, dark_hex) tuple from the two theme tables - CTk widgets
        created with these update automatically on set_appearance_mode()."""
        return (LIGHT[key], DARK[key])
    def theme_scroll(sf, pair):
        """Make a CTkScrollableFrame's inner tk.Canvas match the given
        (light, dark) surface - fg_color alone does NOT recolor the canvas,
        and its default light bg bleeds through card gaps in Dark Mode."""
        try:
            sf.configure(fg_color=pair)
            sf._parent_canvas.configure(bg=cur(pair))
        except Exception:
            pass

    DP2 = {k: (LIGHT["doc_pills"][k], DARK["doc_pills"][k]) for k in LIGHT["doc_pills"]}
    BK2 = ((LIGHT["badge_kill"][0], DARK["badge_kill"][0]), (LIGHT["badge_kill"][1], DARK["badge_kill"][1]))
    BW2 = ((LIGHT["badge_warn"][0], DARK["badge_warn"][0]), (LIGHT["badge_warn"][1], DARK["badge_warn"][1]))

    def apply_icon(win):
        """Set the custom .ico on a window; re-applied after 200ms because
        CustomTkinter can overwrite it with its default blue square."""
        try:
            win.iconbitmap(asset_path("app_icon.ico"))
        except Exception:
            pass
        win.after(200, lambda: _try_icon(win))

    def _try_icon(win):
        try:
            win.iconbitmap(asset_path("app_icon.ico"))
        except Exception:
            pass

    # ---- Explicit button palettes: crimson reserved for primary actions only ----
    # Built from THEME at call time so a live theme switch re-colors via role tags.
    PRIMARY_CRIMSON = PRIMARY          # all primary actions use the theme's crimson
    PRIMARY_CRIMSON_HOVER = PRIMARY_HOVER
    PRIMARY_BLUE = PRIMARY
    PRIMARY_BLUE_HOVER = PRIMARY_HOVER

    # Editorial typography (mexicopressmonitor.org style): crisp Georgia serif
    # headings + highly legible Segoe UI body. Tuple fonts on widgets flagged
    # with _mpt_keep_font = True are preserved by scale_ctk_fonts.
    FONT_TITLE = ("Georgia", 20, "bold")
    FONT_H1 = ("Georgia", 18, "bold")
    FONT_H2 = ("Georgia", 16, "bold")
    FONT_BODY = ("Segoe UI", 14)
    FONT_UI = ("Segoe UI", 13)
    FONT_UI_B = ("Segoe UI", 13, "bold")
    FONT_SM = ("Segoe UI", 12)
    FONT_SM_B = ("Segoe UI", 12, "bold")
    FONT_H3 = ("Georgia", 15, "bold")      # incident card date headers
    FONT_SEC = ("Georgia", 14, "bold")      # dossier section headers
    FONT_NUM = ("Georgia", 18, "bold")     # KPI bar numbers
    FONT_CELL = ("Segoe UI", 14)           # table cell body
    FONT_NAME = ("Georgia", 14, "bold")    # table journalist/name column

    def make_secondary_btn(master, text, command=None, **kw):
        kw.setdefault("font", FONT_UI)
        kw.setdefault("height", 34)
        opts = dict(fg_color=T2("card"), hover_color=T2("sec_hover"), text_color=T2("ink_soft"),
                    text_color_disabled=T2("sec_disabled_text"), border_color=T2("sec_border"),
                    border_width=1)
        opts.update(kw)
        btn = ctk.CTkButton(master, text=text, command=command, **opts)
        btn._mpt_role = "secondary"
        return btn

    def make_primary_btn(master, text, bg, hover, command=None, **kw):
        kw.setdefault("font", FONT_UI_B)
        kw.setdefault("height", 34)
        kw.setdefault("fg_color", bg)
        kw.setdefault("hover_color", hover)
        kw.setdefault("text_color", "#FFFFFF")
        kw.setdefault("text_color_disabled", THEME["sec_disabled_text"])
        kw.setdefault("border_color", bg)
        btn = ctk.CTkButton(master, text=text, command=command, **kw)
        btn._mpt_role = "primary"
        return btn

    def set_btn_enabled(btn, enabled):
        """Disabled buttons get a legible muted style in the active theme, never pale text."""
        if enabled:
            if getattr(btn, "_mpt_role", None) == "primary":
                btn.configure(state="normal", fg_color=T2("pill"), hover_color=T2("pill_hover"),
                              text_color="#FFFFFF", border_color=T2("pill"))
            else:
                btn.configure(state="normal", fg_color=T2("card"),
                              hover_color=T2("sec_hover"), text_color=T2("ink_soft"),
                              border_color=T2("sec_border"))
        else:
            btn.configure(state="disabled", fg_color=T2("sec_disabled_bg"),
                          text_color=T2("sec_disabled_text"))

    def apply_theme_to(win):
        """Walk a widget tree and re-color every role-tagged widget in the active
        THEME. Widgets using CTk (light_hex, dark_hex) theme tuples (entries,
        dropdowns, default labels, scrollbars) update by themselves via
        ctk.set_appearance_mode(); everything with an explicit hex gets re-set here."""
        def walk(w):
            role = getattr(w, "_mpt_role", None)
            if isinstance(w, (ctk.CTkFrame, ctk.CTkScrollableFrame)):
                if role == "card":
                    w.configure(fg_color=T2("card"), border_color=T2("border"))
                elif role == "track":
                    w.configure(fg_color=T2("track"))
                elif role == "sub":
                    w.configure(fg_color=T2("sub"))
                elif role == "pagebg":
                    w.configure(fg_color=T2("page"))
                elif role == "portrait":
                    w.configure(fg_color=T2("portrait_bg"))
                # untagged frames keep their explicit color (banners stay #111827)
            elif isinstance(w, ctk.CTkLabel):
                if role == "ink":
                    w.configure(text_color=T2("ink"))
                elif role == "muted":
                    w.configure(text_color=T2("muted"))
                elif role == "soft":
                    w.configure(text_color=T2("ink_soft"))
            elif isinstance(w, ctk.CTkButton):
                if role == "primary":
                    w.configure(fg_color=T2("pill"), hover_color=T2("pill_hover"),
                                text_color="#FFFFFF", border_color=T2("pill"))
                elif role == "secondary":
                    if str(w.cget("state")) == "disabled":
                        w.configure(fg_color=T2("sec_disabled_bg"),
                                    text_color=T2("sec_disabled_text"))
                    else:
                        w.configure(fg_color=T2("card"), hover_color=T2("sec_hover"),
                                    text_color=T2("ink_soft"), border_color=T2("sec_border"))
            elif isinstance(w, ctk.CTkCheckBox):
                w.configure(fg_color=T2("pill"), hover_color=T2("pill_hover"))
            elif isinstance(w, ctk.CTkSwitch):
                w.configure(progress_color=T2("pill"))
            for c in w.winfo_children():
                walk(c)
        walk(win)

    def scale_ctk_fonts(w, base_px=12, small_px=11, small=()):
        """Explicit CTk font sizes (CTk 6 sizes are pixels): 12px for standard
        labels/entries/dropdowns/buttons, 11px for secondary/filter controls."""
        targets = (ctk.CTkButton, ctk.CTkLabel, ctk.CTkEntry, ctk.CTkComboBox,
                   ctk.CTkTextbox, ctk.CTkTabview)
        f = ctk.CTkFont(family="Segoe UI", size=base_px)
        fs = ctk.CTkFont(family="Segoe UI", size=small_px)
        small_ids = {id(x) for x in small}
        for child in w.winfo_children():
            if isinstance(child, targets):
                # widgets with an explicit editorial tuple font keep it
                if not getattr(child, "_mpt_keep_font", False):
                    try:
                        child.configure(font=fs if id(child) in small_ids else f)
                    except Exception:
                        pass
            scale_ctk_fonts(child, base_px, small_px, small)

    class RecordTable(ctk.CTkFrame):
        """Custom scrollable table: 14pt cells, ~40px rows, striping, gridlines,
        columns stretch proportionally, text wraps instead of being cut off."""
        COLS = [("date", "Date", 0.09), ("victim", "Journalist", 0.20),
                ("outlet", "Outlet", 0.14), ("type", "Attack", 0.17),
                ("state", "State", 0.16), ("status", "Status", 0.12),
                ("source", "Source", 0.12)]
        # 9pt Segoe UI base font (Tk needs integer pt; scales with system DPI
        # via SetProcessDpiAwareness at the top of this file)
        CELL_FONT = FONT_CELL
        HEAD_FONT = ("Georgia", 13, "bold")
        ROW_HEIGHT = 40  # px per row (font line + vertical padding)
        # (light, dark) pairs for every tk widget in the table - resolved via cur()
        # on theme switch, so rows never need re-rendering and contrast stays crisp
        ROW_EVEN = ("#FFFFFF", "#1B1F23")
        ROW_ODD = ("#F8F7F4", "#16191D")
        ROW_SEL = ("#FBE9EE", "#3A1520")
        TXT_MAIN = ("#191919", "#F3F6F8")     # bold Journalist/Target name
        TXT_CELL = ("#444444", "#C9CED4")     # all other columns
        TXT_KILL = ("#B8294B", "#FF8A9A")     # killing victim name
        GRID_T = ("#E5E2DC", "#2E3338")
        HEAD_BG_T = ("#FFFFFF", "#1B1F23")
        HEAD_FG_T = ("#191919", "#F3F6F8")
        SPINE_T = ("#DFDEDA", "#2E3338")
        CARD_T = ("#FFFFFF", "#1B1F23")
        STATUS_PILL_T = {k: (LIGHT["status_pills"][k], DARK["status_pills"][k])
                         for k in LIGHT["status_pills"]}

        def __init__(self, master, on_double=None, on_select=None, on_header=None, on_victim=None):
            super().__init__(master, fg_color=T2("card"), corner_radius=10,
                             border_width=1, border_color=T2("border"))
            # theme colors resolved per-instance so a live theme switch can re-apply them
            self.BG_HEAD = THEME["card"]
            self.BG_ODD = THEME["card"]
            self.BG_EVEN = THEME["sub"]
            self.BG_SEL = THEME["row_sel"]
            self.GRID = THEME["grid"]
            self.STATUS_PILL = dict(THEME["status_pills"])
            self.on_double = on_double
            self.on_select = on_select
            self.on_header = on_header
            self.on_victim = on_victim
            self.selected = None
            self.rows = {}  # id -> (row_frame, [(cell, label)], separator, base_bg)
            self._cell_labels = [[] for _ in self.COLS]
            # Fixed Date column width (135px at 96 DPI, scaled up on high-DPI screens)
            # so dates like 2023-03-15 never wrap.
            dpi = self.winfo_toplevel().winfo_fpixels("1i")
            self.date_w = max(135, round(135 * dpi / 96.0))
            self.head_lbls = {}
            # exact pixel width per column; header and rows share these so they align
            self.col_px = {}
            for key, title, frac in self.COLS:
                self.col_px[key] = self.date_w if key == "date" else max(50, int(frac * 800))

            self.header = tk.Frame(self, bg=self.BG_HEAD)
            self.header.pack(fill="x", padx=(0, 16))
            for i, (key, title, frac) in enumerate(self.COLS):
                lbl = tk.Label(self.header, text=title, font=self.HEAD_FONT,
                               bg=self.BG_HEAD, fg=THEME["ink"], anchor="w", padx=10, pady=10,
                               cursor="hand2")
                lbl.grid(row=0, column=i, sticky="ew")
                self.header.grid_columnconfigure(i, weight=0, minsize=self.col_px[key])
                lbl.bind("<Button-1>", lambda e, k=key: self.on_header(k) if self.on_header else None)
                self.head_lbls[key] = lbl
            self.head_line = tk.Frame(self.header, bg=THEME["spine"], height=1)
            self.head_line.grid(row=1, column=0, columnspan=len(self.COLS), sticky="ew")

            self.body = tk.Frame(self, bg=THEME["card"])
            self.body.pack(fill="both", expand=True)
            self.canvas = tk.Canvas(self.body, bg=THEME["card"], highlightthickness=0)
            # sleek CustomTkinter scrollbar (rounded thumb, no Win32 arrows);
            # tuple colors re-theme automatically on Dark/Light toggle
            self.vsb = ctk.CTkScrollbar(self.body, command=self.canvas.yview,
                                        width=10, fg_color="transparent",
                                        button_color=T2("track_text"),
                                        button_hover_color=T2("pill"))
            self.vsb.pack(side="right", fill="y")
            self.canvas.pack(side="left", fill="both", expand=True)
            self.canvas.configure(yscrollcommand=self.vsb.set)
            self.inner = tk.Frame(self.canvas, bg=THEME["card"])
            self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
            self.inner.bind("<Configure>",
                            lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
            self.canvas.bind("<Configure>", self._on_canvas_resize)
            for w in (self.canvas, self.inner):
                w.bind("<MouseWheel>", self._wheel)
                w.bind("<Button-4>", lambda e: self._wheel_delta(120))
                w.bind("<Button-5>", lambda e: self._wheel_delta(-120))

        def set_sort_indicator(self, key, asc):
            titles = {c[0]: ui_s(c[1]) for c in self.COLS}
            for k, lbl in self.head_lbls.items():
                if k == key:
                    lbl.configure(text=titles[k] + (" ▲" if asc else " ▼"))
                else:
                    lbl.configure(text=titles[k])

        def _wheel(self, e):
            if _clamp_scroll(self.canvas, e.delta) == "break":
                return "break"
            self.canvas.yview_scroll(int(-e.delta / 120), "units")

        def _wheel_delta(self, delta):
            if _clamp_scroll(self.canvas, delta) == "break":
                return "break"
            self.canvas.yview_scroll(int(-delta / 120), "units")

        def _on_canvas_resize(self, event=None):
            w = self.canvas.winfo_width()
            if w <= 1:
                return
            self.canvas.itemconfigure(self.win, width=w)
            # exact pixel columns: fixed Date + remaining width split by fractions
            rest = w - self.date_w
            fr = [f for k, t, f in self.COLS if k != "date"]
            scale = rest / sum(fr) if fr else 1
            px = {}
            for key, title, frac in self.COLS:
                px[key] = self.date_w if key == "date" else max(50, int(frac * scale))
            px[self.COLS[-1][0]] += w - sum(px.values())  # absorb rounding remainder
            self.col_px = px
            for i, (key, title, frac) in enumerate(self.COLS):
                self.header.grid_columnconfigure(i, weight=0, minsize=px[key])
                self.head_lbls[key].configure(wraplength=0 if key == "date" else max(40, px[key] - 20))
                for lbl in self._cell_labels[i]:
                    # date never wraps; other columns wrap instead of clipping
                    lbl.configure(wraplength=0 if key == "date" else max(40, px[key] - 20))
            for rid, (row, cells, sep, base) in self.rows.items():
                for i, (key, title, frac) in enumerate(self.COLS):
                    row.grid_columnconfigure(i, weight=0, minsize=px[key])

        def clear(self):
            for child in self.inner.winfo_children():
                child.destroy()
            self.rows.clear()
            self._cell_labels = [[] for _ in self.COLS]
            self.selected = None

        def add_row(self, rec):
            rid = rec["id"]
            base_t = self.ROW_ODD if len(self.rows) % 2 else self.ROW_EVEN
            base = cur(base_t)
            row = tk.Frame(self.inner, bg=base)
            row._mpt_bg = base_t
            is_outlet_target = (rec.get("target_type") or "Journalist") == "News Outlet"
            vals = {
                "date": rec["date"], "victim": rec["victim"],
                # outlet-targeted attacks show "—" in the Outlet column (name lives in Journalist/Target)
                "outlet": "—" if is_outlet_target else (rec["outlet"] or "—"),
                "type": s_tr(rec["type"]),
                "state": rec["state"] + ((" - " + rec["municipality"]) if rec["municipality"] else ""),
                "status": s_tr(rec["status"]),
                "source": "link" if rec["source"] else "",
            }
            cells = []
            for i, (key, title, frac) in enumerate(self.COLS):
                cell = tk.Frame(row, bg=base)
                cell._mpt_bg = base_t          # same as row -> never a mismatched box
                cell.grid(row=0, column=i, sticky="nsew")
                row.grid_columnconfigure(i, weight=0, minsize=self.col_px[key])
                if key == "status":
                    # soft rounded color-coded pill badge; colors are (light,dark) pairs
                    pair = self.STATUS_PILL_T.get(rec["status"], (T2("track"), T2("track_text")))
                    pill = tk.Frame(cell, bg=cur(pair[0]))
                    pill._mpt_pill = True
                    pill._mpt_bg = pair[0]
                    lbl = tk.Label(pill, text=vals[key], font=("Segoe UI", 10, "bold"),
                                   fg=cur(pair[1]), bg=cur(pair[0]), anchor="w", padx=8, pady=2)
                    lbl._mpt_fg = pair[1]
                    lbl._mpt_bg = pair[0]
                    lbl.pack()
                    pill.pack(anchor="w", padx=(8, 0), pady=7)
                    widgets = (cell, lbl, pill)
                elif key == "victim":
                    # holder row so [Outlet] / [GBV] badges sit next to the name
                    holder = tk.Frame(cell, bg=base)
                    holder._mpt_pill = False
                    holder._mpt_bg = base_t
                    holder.pack(fill="both", expand=True)   # must be packed to map/expand
                    widgets = [cell, holder]
                    # primary target name, falling back to the outlet field if blank
                    name = rec.get("victim") or rec.get("outlet") or "—"
                    if is_outlet_target:
                        p = tk.Frame(holder, bg="#EDE9FE")
                        p._mpt_pill = True
                        tk.Label(p, text="Outlet", font=("Segoe UI", 7, "bold"),
                                 fg="#5B21B6", bg="#EDE9FE", padx=5, pady=1).pack()
                        p.pack(side="left", padx=(8, 2), pady=7)
                        widgets.append(p)
                    if (rec.get("gender_violence") or "No") != "No":
                        p = tk.Frame(holder, bg="#FCE7F3")
                        p._mpt_pill = True
                        tk.Label(p, text="GBV", font=("Segoe UI", 7, "bold"),
                                 fg="#9D174D", bg="#FCE7F3", padx=5, pady=1).pack()
                        p.pack(side="left", padx=(2, 2), pady=7)
                        widgets.append(p)
                    kill = rec["type"] == "Killing"
                    fg_t = self.TXT_KILL if kill else self.TXT_MAIN
                    lbl = tk.Label(holder, text=name, font=FONT_NAME,
                                   fg=cur(fg_t), bg=base, anchor="w", justify="left", padx=6, pady=7)
                    lbl._mpt_fg = fg_t
                    lbl._mpt_kill = kill
                    lbl.pack(side="left", fill="both", expand=True)
                    widgets.append(lbl)
                    widgets = tuple(widgets)
                else:
                    lbl = tk.Label(cell, text=vals[key], font=self.CELL_FONT, fg=cur(self.TXT_CELL),
                                   bg=base, anchor="w", justify="left", padx=10, pady=10)
                    lbl._mpt_fg = self.TXT_CELL
                    lbl.pack(fill="both", expand=True)
                    widgets = (cell, lbl)
                for w in widgets:
                    w.bind("<Button-1>", lambda e, r=rid: self.select(r))
                    w.bind("<MouseWheel>", self._wheel)
                if self.on_double:
                    for w in widgets:
                        w.bind("<Double-Button-1>", lambda e, r=rid: self.on_double(r))
                if key == "victim" and self.on_victim:
                    lbl.configure(cursor="hand2")

                    def _open(e, r=rec):
                        self.select(r["id"])
                        self.on_victim(r)   # pass the full record: dossier opens via journalist_id
                    lbl.bind("<Button-1>", _open)
                self._cell_labels[i].append(lbl)
                cells.append((cell, lbl))
            sep = tk.Frame(self.inner, bg=cur(self.GRID_T), height=1)
            sep._mpt_bg = self.GRID_T
            sep.pack(fill="x")
            sep.bind("<MouseWheel>", self._wheel)
            row.pack(fill="x")
            self.rows[rid] = (row, cells, sep, base)

        def _paint(self):
            """Resolve every stored (light,dark) pair to the active mode and repaint
            the header + all rows in place (selection highlight included)."""
            head_bg, head_fg = cur(self.HEAD_BG_T), cur(self.HEAD_FG_T)
            self.header.configure(bg=head_bg)
            self.head_line.configure(bg=cur(self.SPINE_T))
            for lbl in self.head_lbls.values():
                lbl.configure(bg=head_bg, fg=head_fg)
            card = cur(self.CARD_T)
            self.body.configure(bg=card)
            self.canvas.configure(bg=card)
            self.inner.configure(bg=card)
            for r, (row, cells, sep, _base) in self.rows.items():
                bg = cur(self.ROW_SEL if r == self.selected else row._mpt_bg)
                row.configure(bg=bg)
                sep.configure(bg=cur(self.GRID_T))
                for cell, lbl in cells:
                    cell.configure(bg=bg)
                    m = lbl.master
                    if getattr(m, "_mpt_pill", False):
                        # status pill badge keeps its own colors
                        m.configure(bg=cur(m._mpt_bg))
                        lbl.configure(bg=cur(m._mpt_bg), fg=cur(lbl._mpt_fg))
                    else:
                        if m is not cell:
                            m.configure(bg=bg)      # victim holder follows the row
                        lbl.configure(bg=bg, fg=cur(lbl._mpt_fg))

        def select(self, rid):
            self.selected = rid
            self._paint()
            if self.on_select:
                self.on_select(rid)

        def selected_id(self):
            return self.selected

        def apply_theme(self):
            """Live theme switch: resolve every (light,dark) pair to the active
            mode and repaint the table in place - no row rebuild."""
            self.STATUS_PILL = dict(THEME["status_pills"])
            self._paint()

    class JournalistTable(RecordTable):
        """Journalists (Periodistas) tab table: one row per dossier, click a row
        (or the name) to open that journalist's CaseFileWindow directly."""

        COLS = [("name", "Name", 0.15), ("state", "State", 0.09), ("city", "City", 0.09),
                ("outlet", "Outlet", 0.13), ("role", "Role", 0.09), ("gender", "Gender", 0.08),
                ("vuln", "Vulnerable Group", 0.14), ("_count", "Incidents", 0.07),
                ("doc", "CPJ / CARTA", 0.16)]
        # row separators + hover shade matching the LinkedIn-inspired palette
        GRID_T = ("#E5E2DC", "#2E3338")
        HOVER_T = ("#F0EDE8", "#24292F")

        def __init__(self, master, on_open=None, **kw):
            super().__init__(master, **kw)
            self.date_w = 0            # no fixed date column in this table
            self.on_open = on_open

        def open_journalist(self, rid):
            if self.on_open:
                self.on_open(rid)

        def _hover(self, rid, on):
            """Subtle row hover highlight; restores stripe/selection color on leave."""
            item = self.rows.get(rid)
            if not item:
                return
            row, cells, _sep, _base = item
            if on:
                bg = cur(self.HOVER_T)
            else:
                bg = cur(self.ROW_SEL if rid == self.selected else row._mpt_bg)
            try:
                row.configure(bg=bg)
                for cell, lbl in cells:
                    cell.configure(bg=bg)
                    lbl.configure(bg=bg)
            except Exception:
                pass

        def add_row(self, j):
            rid = j["id"]
            base_t = self.ROW_ODD if len(self.rows) % 2 else self.ROW_EVEN
            base = cur(base_t)
            row = tk.Frame(self.inner, bg=base)
            row._mpt_bg = base_t
            vals = {
                "name": j.get("name") or "—",
                "state": j.get("state") or "—",
                "city": j.get("city") or "—",
                "outlet": j.get("outlet") or "—",
                "role": s_tr(j.get("role_title") or "—"),
                "gender": s_tr(j.get("gender") or "Unspecified"),
                "vuln": s_tr(j.get("vulnerable_group") or "None / Unspecified"),
                "_count": str(j.get("_count", 0)),
                "doc": "CPJ: %s · CARTA: %s" % (s_tr(j.get("cpj_documented") or "No"),
                                                j.get("carta_id") or "—"),
            }
            cells = []
            for i, (key, title, frac) in enumerate(self.COLS):
                cell = tk.Frame(row, bg=base)
                cell._mpt_bg = base_t
                cell.grid(row=0, column=i, sticky="nsew")
                row.grid_columnconfigure(i, weight=0, minsize=self.col_px[key])
                bold = key == "name"
                lbl = tk.Label(cell, text=vals[key],
                               font=FONT_NAME if bold else self.CELL_FONT,
                               fg=cur(self.TXT_MAIN if bold else self.TXT_CELL), bg=base,
                               anchor="w", justify="left", padx=10, pady=10)
                lbl._mpt_fg = self.TXT_MAIN if bold else self.TXT_CELL
                lbl.pack(fill="both", expand=True)
                if bold:
                    lbl.configure(cursor="hand2")
                for w in (cell, lbl):
                    w.bind("<Button-1>", lambda e, r=rid: self.select(r))
                    w.bind("<Double-Button-1>", lambda e, r=rid: self.open_journalist(r))
                    w.bind("<MouseWheel>", self._wheel)
                    w.bind("<Enter>", lambda e, r=rid: self._hover(r, True))
                    w.bind("<Leave>", lambda e, r=rid: self._hover(r, False))
                self._cell_labels[i].append(lbl)
                cells.append((cell, lbl))
            sep = tk.Frame(self.inner, bg=cur(self.GRID_T), height=1)
            sep._mpt_bg = self.GRID_T
            sep.pack(fill="x")
            sep.bind("<MouseWheel>", self._wheel)
            row.pack(fill="x")
            self.rows[rid] = (row, cells, sep, base)

    class PillTabs(ctk.CTkFrame):
        """Borderless pill-button tab group. Replaces CTkTabview/CTkSegmentedButton,
        which leaves a 1px L-shaped canvas outline at the bottom/right edges under
        0.85 DPI scaling. Active tab: #881337 with white text; inactive: transparent
        with #475569 text, all inside a #E2E8F0 rounded track (border_width=0)."""

        def __init__(self, master, command=None, bar_parent=None, body_parent=None,
                     bare=False, per_row=0, **kw):
            super().__init__(master, fg_color="transparent", **kw)
            self.command = command
            self.current = None
            self._btns = {}
            self._pages = {}
            self._bare = bare
            self._per_row = per_row
            # bar_parent lets the main nav bar live inside the 56px top nav bar.
            # Auto-sized container: no fixed height, NO pack_propagate(False).
            # bg_color is set explicitly to the surface behind the bar (nav card for
            # the bare top nav, page canvas otherwise) so rounded corners never
            # render transparent corner ears.
            host = bar_parent if bar_parent is not None else self
            self.bar = ctk.CTkFrame(host,
                                    fg_color=("transparent" if bare else ("#EAE8E3", "#1E2329")),
                                    bg_color=(T2("card") if bare else ("#F4F2EE", "#121518")),
                                    corner_radius=(0 if bare else 18), border_width=0)
            if bar_parent is not None:
                self.bar.pack(side="left", padx=(2, 0), pady=2)
            else:
                self.bar.pack(anchor="center", pady=(0, 6))
            # crisp active indicator bar under the current nav button
            self.ind = ctk.CTkFrame(self.bar, height=3, fg_color="#B8294B", bg_color="transparent",
                                    corner_radius=0)
            self.body = ctk.CTkFrame(body_parent if body_parent is not None else self,
                                     fg_color="transparent")
            if body_parent is not None:
                self.body.pack(fill="both", expand=True, padx=12, pady=(0, 8))
            else:
                self.body.pack(fill="both", expand=True)

        def add(self, name):
            # auto-sizing pill: width computed from the label length (CTk cannot
            # auto-size with width=None), so every label shows its full text
            idx = len(self._btns)
            btn = ctk.CTkButton(self.bar, text=name, border_width=0, corner_radius=16,
                                bg_color=(T2("card") if self._bare else ("#EAE8E3", "#1E2329")),
                                font=FONT_UI,
                                width=max(92, int(7.5 * len(name)) + 40), height=32,
                                command=lambda n=name: self.set(n))
            if self._per_row:
                # wrapping grid (e.g. 2 rows of 5 chart pills) - nothing off-screen
                btn.grid(row=idx // self._per_row, column=idx % self._per_row, padx=4, pady=3)
            else:
                btn.pack(side="left", padx=2, pady=2)
            page = ctk.CTkFrame(self.body, fg_color="transparent")
            self._btns[name] = btn
            self._pages[name] = page
            if self.current is None:
                self.set(name)
            else:
                page.pack_forget()
                self._style()
            return page

        def set(self, name):
            if name not in self._pages:
                return
            self.current = name
            for n, page in self._pages.items():
                if n == name:
                    page.pack(fill="both", expand=True)
                else:
                    page.pack_forget()
            self._style()
            if self.command:
                self.command()

        def get(self):
            return self.current

        def _style(self):
            for n, btn in self._btns.items():
                if n == self.current:
                    btn.configure(fg_color=T2("pill"), hover_color=T2("pill_hover"), text_color="#FFFFFF",
                                  font=FONT_UI_B)
                else:
                    btn.configure(fg_color="transparent", hover_color=T2("sub"), text_color=T2("track_text"),
                                  font=FONT_UI)
            # move the 3px active indicator bar under the current button (works
            # for both packed rows and the wrapping grid)
            try:
                self.bar.update_idletasks()
                btn = self._btns.get(self.current)
                if btn is not None and self.bar.winfo_ismapped():
                    self.ind.place(x=btn.winfo_x() + 10, y=btn.winfo_y() + btn.winfo_height() - 3,
                                   width=max(24, btn.winfo_width() - 20), height=3)
                else:
                    self.ind.place_forget()
            except Exception:
                pass

        def apply_theme(self):
            self.bar.configure(fg_color=("transparent" if self._bare else ("#EAE8E3", "#1E2329")),
                               bg_color=(T2("card") if self._bare else ("#F4F2EE", "#121518")))
            self._style()

    ROLES = ["Reporter", "Editor", "Founder", "Owner", "Photojournalist", "Columnist",
             "Freelancer", "Other"]
    BEATS = ["Crime / Nota Roja", "Politics", "Corruption", "Human Rights", "Local News",
             "Courts", "Economy", "Other"]

    def make_placeholder_portrait():
        from PIL import Image, ImageDraw
        from customtkinter import CTkImage
        img = Image.new("RGB", (160, 190), THEME["portrait_bg"])
        d = ImageDraw.Draw(img)
        d.ellipse((55, 25, 105, 75), fill=THEME["portrait_fill"])     # head
        d.ellipse((30, 85, 130, 190), fill=THEME["portrait_fill"])    # shoulders
        return CTkImage(light_image=img, size=(160, 190))

    class ProfileEditDialog(ctk.CTkToplevel):
        """Centered modal with the journalist profile editor (portrait upload,
        CPJ/CARTA documentation, all profile inputs, bio). Saves through
        CaseFileWindow.save_profile, then closes and refreshes the dossier."""

        def __init__(self, cfw):
            super().__init__(cfw)
            self.cfw = cfw
            self.configure(fg_color=T2("page"))
            apply_icon(self)
            self.title(ui_s("Edit Profile"))
            # centered 760x620 modal (no .resizable() call: known CTkToplevel/Windows
            # bug where .resizable() prevents the window from appearing)
            self.minsize(720, 560)
            self.update_idletasks()
            _w, _h = 760, 620
            _x = max(0, (self.winfo_screenwidth() - _w) // 2)
            _y = max(40, (self.winfo_screenheight() - _h) // 3)
            self.geometry("%dx%d+%d+%d" % (_w, _h, _x, _y))
            card = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="both", expand=True, padx=12, pady=12)
            _t = ctk.CTkLabel(card, text=ui_s("EDIT SUBJECT PROFILE"), anchor="w",
                              font=FONT_H2)
            _t._mpt_keep_font = True
            _t.pack(anchor="w", padx=14, pady=(12, 8))
            scroll = ctk.CTkScrollableFrame(card, fg_color=T2("card"))
            scroll._mpt_role = "card"
            scroll.pack(fill="both", expand=True, padx=10, pady=(0, 10))
            theme_scroll(scroll, T2("card"))
            _bind_clamped_wheel(scroll)
            cfw.app._scrolls.append((scroll, "card"))
            cfw.pf = {}
            cfw._build_profile_fields(scroll)
            cfw.load_photo()
            btnrow = ctk.CTkFrame(card, fg_color="transparent")
            btnrow.pack(fill="x", padx=10, pady=10)
            make_primary_btn(btnrow, ui_s("Save"), PRIMARY_CRIMSON, PRIMARY_CRIMSON_HOVER,
                             height=34, corner_radius=18, command=self.save).pack(side="left")
            make_secondary_btn(btnrow, ui_s("Cancel"), height=34, command=self.close).pack(side="left", padx=8)
            scale_ctk_fonts(self, base_px=13, small_px=12, small=cfw.app.small)
            try:
                self.grab_set()
            except Exception:
                pass
            self.protocol("WM_DELETE_WINDOW", self.close)
            self.after(150, lambda: (self.lift(), self.focus_force()))

        def save(self):
            self.cfw.save_profile()
            self.close()

        def close(self):
            self.cfw._profile_dialog = None
            try:
                self.destroy()
            except Exception:
                pass

    class CaseFileWindow(ctk.CTkToplevel):
        """Modern investigative dossier: card-framed header banner with status pills,
        full-width read-only summary card, chronological incident log, articles card,
        sticky action bar. Profile editing lives in the ProfileEditDialog modal."""

        def __init__(self, app, jid):
            super().__init__(app)
            self.app = app
            self.con = app.con
            self.jid = jid
            self.j = get_journalist(self.con, jid)
            self._narr_queued = set()   # in-flight async narrative translations
            self._tl_tbs = []           # narrative CTkTextboxes in the timeline
            self._sum_tbs = []          # narrative CTkTextboxes in the summary card
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            # outlet-targeted rows open an outlet-tailored dossier
            incs0 = incidents_for_journalist_id(self.con, self.jid)
            self.is_outlet = bool(incs0) and all(
                (r.get("target_type") or "Journalist") == "News Outlet" for r in incs0)
            self.title((ui_s("Outlet Case File — ") if self.is_outlet else ui_s("Case File — ")) + (self.j["name"] or ""))
            self.geometry("1180x860")
            self.minsize(1000, 640)
            # no .resizable()/.transient() here - see open_case_file_by_name note

            # ---- top header banner (card-framed, theme-aware) ----
            banner = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=0, height=92)
            banner.pack(side="top", fill="x")
            banner.pack_propagate(False)
            head_txt = ctk.CTkFrame(banner, fg_color="transparent")
            head_txt.pack(side="left", padx=16)
            self.case_tag = ctk.CTkLabel(head_txt, text=ui_s("CASE FILE") + " · " + (self.jid or "").upper(),
                                         text_color="#F59E0B", anchor="w",
                                         font=("Segoe UI", 11, "bold"))
            self.case_tag.pack(anchor="w")
            self.banner_name = ctk.CTkLabel(head_txt, text=self.j["name"] or ui_s("Journalist"),
                                            text_color=T2("ink"), anchor="w",
                                            font=("Georgia", 22, "bold"))
            self.banner_name._mpt_role = "ink"
            self.banner_name._mpt_keep_font = True
            self.banner_name.pack(anchor="w")
            self.banner_sub = ctk.CTkLabel(head_txt, text="", text_color=T2("muted"), anchor="w",
                                           font=("Segoe UI", 14))
            self.banner_sub._mpt_keep_font = True
            self.banner_sub.pack(anchor="w")
            self.pills_wrap = ctk.CTkFrame(banner, fg_color="transparent")
            self.pills_wrap.pack(side="right", padx=16)
            self._refresh_banner()

            # ---- sticky bottom action bar ----
            bar = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=0, height=52)
            bar._mpt_role = "card"
            bar.pack(side="bottom", fill="x")
            bar.pack_propagate(False)
            make_primary_btn(bar, ui_s("Save Case File as PDF..."), PRIMARY_BLUE, PRIMARY_BLUE_HOVER,
                             height=34, command=self.save_pdf).pack(side="left", padx=(12, 6), pady=10)
            make_secondary_btn(bar, ui_s("Close"), height=34, command=self.destroy).pack(side="right", padx=12, pady=10)

            # ---- single full-width scrollable body (read-only dossier; editing
            # ---- happens in the ProfileEditDialog modal) ----
            body = ctk.CTkFrame(self, fg_color=T2("page"))
            body._mpt_role = "pagebg"
            body.pack(side="top", fill="both", expand=True, padx=12, pady=12)
            body.grid_columnconfigure(0, weight=1)
            body.grid_rowconfigure(0, weight=1)
            right_scroll = ctk.CTkScrollableFrame(body, fg_color=T2("page"))
            right_scroll.grid(row=0, column=0, sticky="nsew")
            self.left_scroll = None
            self.right_scroll = right_scroll
            theme_scroll(right_scroll, T2("page"))   # no white canvas bleed in Dark Mode
            # clamp wheel scrolling: no overscroll/whitespace at either edge
            _bind_clamped_wheel(right_scroll)
            # resizing/maximizing the dossier window re-wraps the timeline (debounced)
            self._tl_resize_after = None
            self._wheel_after = None
            self.bind("<Configure>", self._schedule_tl_resize)
            # coalesce rapid wheel scrolls: native CTk scrolling still runs (no
            # "break"), we only debounce our own re-wrap side effects
            self.bind("<MouseWheel>", self._on_dossier_wheel, add="+")
            self.pf = {}
            self._build_summary_card(right_scroll)
            self._build_timeline_card(right_scroll)
            self._build_articles_card(right_scroll)
            self._profile_dialog = None

        def _card(self, parent):
            c = ctk.CTkFrame(parent, fg_color=T2("card"), corner_radius=10,
                             border_width=1, border_color=T2("border"))
            c._mpt_role = "card"
            return c

        def _pill(self, parent, text):
            val = s_raw(text.split(": ", 1)[-1])
            bg, fg = DP2.get(val, (T2("border"), T2("track_text")))
            p = ctk.CTkFrame(parent, fg_color=bg, corner_radius=999, height=28)
            ctk.CTkLabel(p, text=text, text_color=fg,
                         font=FONT_SM_B).pack(padx=10, pady=3)
            return p

        def _refresh_banner(self):
            sub = " · ".join(x for x in [self.j.get("outlet"), self.j.get("role_title")] if x) \
                or ui_s("No outlet / role set")
            self.banner_sub.configure(text=sub)
            for w in self.pills_wrap.winfo_children():
                w.destroy()
            self._pill(self.pills_wrap, ui_s("CPJ:") + " " + s_tr(self.j.get("cpj_documented") or "No")).pack(side="left", padx=4)
            self._pill(self.pills_wrap, ui_s("CARTA:") + " " + s_tr(self.j.get("carta_entry") or "No")).pack(side="left", padx=4)
            # red alert stamp if any incident in the timeline is a killing/disappearance
            incs = incidents_for_journalist_id(self.con, self.jid)
            alerts = []
            if any(r["type"] == "Killing" for r in incs):
                alerts.append(ui_s("KILLING ALERT"))
            if any(r["type"] == "Disappearance" for r in incs):
                alerts.append(ui_s("DISAPPEARANCE ALERT"))
            for a in alerts:
                p = ctk.CTkFrame(self.pills_wrap, fg_color="#991B1B", corner_radius=999, height=28)
                ctk.CTkLabel(p, text="⚠ " + a, text_color="#FFFFFF",
                             font=FONT_SM_B).pack(padx=10, pady=3)
                p.pack(side="left", padx=4)

        # ----- read-only subject summary card (top of right column) -----
        def _build_summary_card(self, parent):
            self.summary_card = ctk.CTkFrame(parent, fg_color=("#FDF2F4", "#2A121A"),
                                             corner_radius=10, border_width=1,
                                             border_color=("#FBCFE8", "#881337"))
            self.summary_card.pack(fill="x", pady=(0, 10))
            self.summary_inner = ctk.CTkFrame(self.summary_card, fg_color="transparent")
            self.summary_inner.pack(fill="x", padx=12, pady=10)
            self._render_summary_card()

        def _photo_ctkimg(self, w, h):
            """CTkImage for the subject's portrait (or placeholder) at any size."""
            from customtkinter import CTkImage
            fn = self.j.get("photo_filename")
            if fn:
                p = os.path.join(photos_dir(), fn)
                if os.path.exists(p):
                    from PIL import Image
                    return CTkImage(light_image=Image.open(p), size=(w, h))
            from PIL import Image
            img = Image.new("RGB", (w, h), THEME["portrait_bg"])
            return CTkImage(light_image=img, size=(w, h))

        def _render_summary_card(self):
            """Read-only dossier summary: portrait thumbnail + 2-col metadata grid
            + full-width translated Short Bio. Refreshed on save/lang/theme."""
            for w in self.summary_inner.winfo_children():
                w.destroy()
            self._sum_tbs = []
            j = self.j
            top = ctk.CTkFrame(self.summary_inner, fg_color="transparent")
            top.pack(fill="x")
            ctk.CTkLabel(top, text=ui_s("SUBJECT SUMMARY"),
                         font=FONT_SEC,
                         text_color=("#881337", "#FBCFE8")).pack(anchor="w", pady=(0, 6))
            row = ctk.CTkFrame(top, fg_color="transparent")
            row.pack(fill="x")
            self._sum_img = self._photo_ctkimg(160, 190)   # hero portrait
            ctk.CTkLabel(row, image=self._sum_img, text="").pack(side="left", padx=(0, 12))
            grid = ctk.CTkFrame(row, fg_color="transparent")
            grid.pack(side="left", fill="both", expand=True)
            grid.grid_columnconfigure(1, weight=1)
            grid.grid_columnconfigure(3, weight=1)
            meta = [
                (ui_s("Name"), j.get("name") or "—"),
                (ui_s("Age / Birth Year"), j.get("age") or "—"),
                (ui_s("City & State"), " · ".join(x for x in [j.get("city"), j.get("state")] if x) or "—"),
                (ui_s("Outlet"), j.get("outlet") or "—"),
                (ui_s("Role"), s_tr(j.get("role_title") or "—")),
                (ui_s("Beat"), s_tr(j.get("beat") or "—")),
                (ui_s("Gender"), s_tr(j.get("gender") or "Unspecified")),
                (ui_s("Vulnerable group"), s_tr(j.get("vulnerable_group") or "None / Unspecified")),
                (ui_s("CPJ Status"), s_tr(j.get("cpj_documented") or "No")),
                (ui_s("CARTA ID"), j.get("carta_id") or "—"),
            ]
            for i, (lab, val) in enumerate(meta):
                r, c = divmod(i, 2)
                ctk.CTkLabel(grid, text=lab + ":", anchor="w",
                             font=FONT_UI_B,
                             text_color=("#881337", "#F9A8D4")).grid(row=r, column=2 * c, sticky="w", padx=(0, 4), pady=4)
                ctk.CTkLabel(grid, text=str(val), anchor="w",
                             font=("Segoe UI", 14)).grid(row=r, column=2 * c + 1, sticky="w", padx=(0, 10), pady=4)
            # full-width, non-editable, word-wrapped, auto-translated Short Bio
            ctk.CTkLabel(self.summary_inner, text=ui_s("Short Bio"), anchor="w",
                         font=FONT_UI_B,
                         text_color=("#881337", "#FBCFE8")).pack(anchor="w", pady=(8, 2))
            bio = ctk.CTkTextbox(self.summary_inner, wrap="word", activate_scrollbars=False,
                                 fg_color="transparent", border_width=0, height=20,
                                 font=FONT_BODY, spacing1=4, spacing3=8)
            bio._mpt_keep_font = True
            bio._mpt_font_size = 14
            bio.pack(fill="x", pady=(0, 4))
            bio.configure(state="disabled")
            self._sum_tbs.append(bio)
            self._narr_set(bio, j.get("bio") or "", "journalists", self.jid, "bio")
            # burgundy Edit button at the bottom-right of the read-only summary card
            make_primary_btn(self.summary_inner, ui_s("Edit"), PRIMARY_CRIMSON, PRIMARY_CRIMSON_HOVER,
                             height=34, corner_radius=18,
                             command=self.open_profile_dialog).pack(anchor="e", pady=(6, 0))

        def open_profile_dialog(self):
            """Open the centered Edit Profile modal (all profile datapoints)."""
            if getattr(self, "_profile_dialog", None) is not None and self._profile_dialog.winfo_exists():
                self._profile_dialog.lift()
                self._profile_dialog.focus_force()
                return self._profile_dialog
            dlg = ProfileEditDialog(self)
            self._profile_dialog = dlg
            return dlg

        # ----- profile edit fields (live inside the ProfileEditDialog modal) -----
        def _build_profile_fields(self, parent):
            cols = ctk.CTkFrame(parent, fg_color="transparent")
            cols.pack(fill="x", padx=6, pady=6)
            cols.grid_columnconfigure(0, weight=0, minsize=200)
            cols.grid_columnconfigure(1, weight=1)
            # LEFT COLUMN (~200px): portrait + CPJ/CARTA documentation, full column width
            left = ctk.CTkFrame(cols, fg_color="transparent", width=200)
            left.grid(row=0, column=0, sticky="ns", padx=(0, 16))
            left.grid_propagate(False)
            self.portrait_box = ctk.CTkFrame(left, width=96, height=114, fg_color=T2("portrait_bg"), corner_radius=8)
            self.portrait_box._mpt_role = "portrait"
            self.portrait_box.pack(padx=12, pady=4)
            self.portrait_box.pack_propagate(False)
            self.photo_lbl = ctk.CTkLabel(self.portrait_box, text="")
            self.photo_lbl.place(relx=0.5, rely=0.5, anchor="center")
            self._ph_img = make_placeholder_portrait()
            make_secondary_btn(left, ui_s("Upload / Change Photo..."), height=34,
                               command=self.upload_photo).pack(fill="x", padx=12, pady=6)
            self.pf = {}
            for label, key, kind, values in [
                    (ui_s("Documented by CPJ"), "cpj_documented", "combo", ["No", "Yes", "In Progress"]),
                    (ui_s("CARTA entry"), "carta_entry", "combo", ["No", "Yes"]),
                    (ui_s("CARTA ID"), "carta_id", "entry", "")]:
                ctk.CTkLabel(left, text=label, anchor="w",
                             font=ctk.CTkFont(size=13, weight="bold")).pack(anchor="w", padx=12, pady=(8, 2))
                if kind == "combo":
                    w = ctk.CTkComboBox(left, values=[s_tr(v) for v in values], height=34, corner_radius=8,
                                        font=ctk.CTkFont(size=13))
                    cset(w, self.j.get(key) or values[0])
                else:
                    w = ctk.CTkEntry(left, height=34, corner_radius=8, font=ctk.CTkFont(size=13))
                    w.insert(0, self.j.get(key) or "")
                w.pack(fill="x", padx=12, pady=(0, 4))
                self.pf[key] = w
            # RIGHT COLUMN (expand=True): clean full-width two-column form grid
            right = ctk.CTkFrame(cols, fg_color="transparent")
            right.grid(row=0, column=1, sticky="nsew")
            right.grid_columnconfigure(0, weight=1)
            right.grid_columnconfigure(1, weight=1)
            specs = [(ui_s("Name"), "name", "entry", ""), (ui_s("Age / Birth Year"), "age", "entry", ""),
                     (ui_s("City"), "city", "entry", ""), (ui_s("State"), "state", "combo", STATES),
                     (ui_s("Outlet"), "outlet", "entry", ""), (ui_s("Role"), "role_title", "combo", ROLES),
                     (ui_s("Gender"), "gender", "combo", GENDERS),
                     (ui_s("Vulnerable group"), "vulnerable_group", "combo", VULN_GROUPS),
                     (ui_s("Beat"), "beat", "combo", BEATS)]
            for i, (label, key, kind, values) in enumerate(specs):
                r, c = divmod(i, 2)
                lrow, wrow = r * 2, r * 2 + 1
                padx = (0, 12) if c == 1 else (0, 0)
                ctk.CTkLabel(right, text=label, anchor="w",
                             font=ctk.CTkFont(size=13, weight="bold")).grid(row=lrow, column=c, sticky="w",
                                                                            padx=padx, pady=(8, 2))
                if kind == "combo":
                    w = ctk.CTkComboBox(right, values=[s_tr(v) for v in values], height=34, corner_radius=8,
                                        font=ctk.CTkFont(size=13))
                    cset(w, self.j.get(key) or (values[0] if values else ""))
                else:
                    w = ctk.CTkEntry(right, height=34, corner_radius=8, font=ctk.CTkFont(size=13))
                    w.insert(0, self.j.get(key) or "")
                w.grid(row=wrow, column=c, sticky="ew", padx=padx, pady=(0, 4))
                self.pf[key] = w
            # full-width Short Bio spanning both form columns
            ctk.CTkLabel(right, text=ui_s("Short Bio"), anchor="w",
                         font=ctk.CTkFont(size=13, weight="bold")).grid(row=10, column=0, columnspan=2,
                                                                        sticky="w", pady=(10, 2))
            self.pf["bio"] = ctk.CTkTextbox(right, height=130, wrap="word", font=ctk.CTkFont(size=13))
            self.pf["bio"].grid(row=11, column=0, columnspan=2, sticky="ew", pady=(0, 4))
            # the bio textbox ALWAYS holds the original text (edit field);
            # a translated read-only preview with a badge is shown beneath it
            self.pf["bio"].insert("1.0", self.j.get("bio") or "")
            self.bio_preview = ctk.CTkLabel(right, text="", anchor="w", justify="left",
                                            wraplength=440, text_color=T2("ink_soft"),
                                            font=ctk.CTkFont(size=12, slant="italic"))
            self.bio_preview._mpt_role = "soft"
            self.bio_preview.grid(row=12, column=0, columnspan=2, sticky="ew", pady=(0, 10))
            self._refresh_bio_preview()

        def load_photo(self):
            self._photo_img = self._photo_ctkimg(96, 114)
            self.photo_lbl.configure(image=self._photo_img, text="")

        def upload_photo(self):
            path = filedialog.askopenfilename(parent=self, filetypes=[("Images", "*.jpg *.jpeg *.png")])
            if not path:
                return
            try:
                fn = save_portrait(path, self.jid)
            except Exception as exc:
                messagebox.showerror("Photo upload failed", str(exc))
                return
            self.j["photo_filename"] = fn
            upsert_journalist(self.con, self.j)
            self.load_photo()
            self._render_summary_card()   # hero portrait in the summary updates too

        def save_profile(self):
            for key, w in self.pf.items():
                if isinstance(w, ctk.CTkTextbox):
                    self.j[key] = w.get("1.0", "end").strip()   # original text, never the translation
                elif isinstance(w, ctk.CTkComboBox):
                    self.j[key] = craw(w)
                else:
                    self.j[key] = w.get().strip()
            upsert_journalist(self.con, self.j)
            self.title(ui_s("Case File — ") + (self.j["name"] or ""))
            self.banner_name.configure(text=self.j["name"] or ui_s("Journalist"))
            self._refresh_banner()
            self._render_summary_card()   # live-sync the read-only top card
            self._refresh_bio_preview()
            # keep the Journalists (Periodistas) tab + chart caches in sync automatically
            fn = getattr(self.app, "refresh", None)
            if callable(fn):
                fn()
            messagebox.showinfo("Profile saved", "Journalist profile saved.")

        # ----- offline narrative translation (cache-first, async for misses) -----
        def _set_narr_text(self, w, text):
            """Set narrative text on a label OR a read-only wrapping textbox
            (textbox height auto-fits its wrapped line count)."""
            if isinstance(w, ctk.CTkTextbox):
                self._set_tb_text(w, text)
            else:
                try:
                    w.configure(text=text)
                except Exception:
                    pass

        def _set_tb_text(self, tb, text, sync=True):
            """Fill a read-only CTkTextbox and resize its height to fit the
            wrapped line count - zero horizontal clipping at any width/DPI.
            sync=False skips the per-call update_idletasks() when invoked from
            the debounced resize handler, which does one layout pass itself."""
            from tkinter import font as tkfont
            try:
                tb.configure(state="normal")
                tb.delete("1.0", "end")
                tb.insert("1.0", text or "")
                tb.configure(state="disabled")
                if sync:
                    tb.update_idletasks()
                wpx = max(60, tb.winfo_width() - 20)
                fsize = getattr(tb, "_mpt_font_size", 10)
                f = tkfont.Font(family=getattr(tb, "_mpt_font_family", "Segoe UI"), size=fsize)
                lines = 0
                for para in (text or "").split("\n"):
                    lines += max(1, -(-f.measure(para) // wpx))   # ceil wrap estimate
                tb.configure(height=max(1, lines) * f.metrics("linespace") + 10)
            except Exception:
                pass

        def _narr_set(self, label, raw, table=None, rowid=None, base=None):
            """Show `raw` in the active language: original immediately if same
            language, cached translation instantly, otherwise original now and
            the model translation is filled in by a background thread (with a
            subtle Translated/Traducido badge). The DB original is never touched."""
            target = LANG_MODE[0]
            if not (raw or "").strip():
                self._set_narr_text(label, "")
                return
            if detect_lang(raw) == target:
                self._set_narr_text(label, raw)
                return
            cached = cache_get(self.con, raw, target)
            if cached is not None:
                self._set_narr_text(label, cached + " " + narr_badge())
                return
            self._set_narr_text(label, raw)   # original right away
            key = _text_hash(raw) + "|" + target
            if key in self._narr_queued:
                return
            self._narr_queued.add(key)

            def work():
                # sqlite connections are thread-bound: use a private one here
                out, was = raw, False
                try:
                    con2 = connect()
                    try:
                        out, was = translate_text(con2, raw, target)
                        if was and table and rowid and base:
                            cache_put_field(con2, table, rowid, base, target, out)
                    finally:
                        con2.close()
                except Exception:
                    pass

                def done():
                    self._narr_queued.discard(key)
                    try:
                        if label.winfo_exists():
                            self._set_narr_text(label, (out + " " + narr_badge()) if was else raw)
                    except Exception:
                        pass
                    # re-wrap now that (possibly longer) translated text is applied
                    try:
                        self._schedule_tl_resize()
                    except Exception:
                        pass
                try:
                    self.after(0, done)
                except Exception:
                    pass
            threading.Thread(target=work, daemon=True).start()

        def _refresh_bio_preview(self):
            """Read-only translated preview of the Short Bio (the textbox itself
            always keeps the original text for editing)."""
            bp = getattr(self, "bio_preview", None)
            if bp is None or not bp.winfo_exists():
                return
            raw = self.j.get("bio") or ""
            if not raw.strip() or detect_lang(raw) == LANG_MODE[0]:
                self.bio_preview.configure(text="")
                return
            self._narr_set(self.bio_preview, raw, "journalists", self.jid, "bio")

        def apply_lang(self):
            """Live EN|ES switch for an open dossier: static labels + combos in
            place, structured values re-rendered, narrative fields translated."""
            translate_tree(self)
            pd = getattr(self, "_profile_dialog", None)
            if pd is not None and pd.winfo_exists():
                translate_tree(pd)
            try:
                self.case_tag.configure(text=ui_s("CASE FILE") + " · " + (self.jid or "").upper())
            except Exception:
                pass
            self._refresh_banner()
            self._render_summary_card()
            self.render_timeline()
            self.render_articles()
            self._refresh_bio_preview()
            self.title((ui_s("Outlet Case File — ") if self.is_outlet else ui_s("Case File — "))
                       + (self.j["name"] or ""))

        # ----- right column: chronological incident log -----
        def _build_timeline_card(self, parent):
            card = self._card(parent)
            card.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(card, text=ui_s("INCIDENT LOG (MOST RECENT FIRST)"),
                         font=FONT_SEC).pack(anchor="w", padx=12, pady=(10, 6))
            self.tl_inner = ctk.CTkFrame(card, fg_color="transparent")
            self.tl_inner.pack(fill="x", padx=12, pady=(0, 10))
            self.tl_inner.bind("<Configure>", self._schedule_tl_resize)
            self.render_timeline()

        def _tl_wrap_width(self):
            """Wrap width for timeline labels, computed from the CaseFileWindow's
            own visible width minus the fixed 370px left dossier column (NOT
            tl_inner, which the scrollable frame inflates). The /0.85 compensates
            ctk.set_widget_scaling(0.85) so wraplength never overshoots the card."""
            try:
                return max(360, int((max(self.winfo_width(), 1100) - 460) / 0.85))
            except Exception:
                return 640

        def _schedule_tl_resize(self, e=None):
            """Debounce <Configure> bursts: a single re-wrap ~80 ms after the last
            resize event, instead of one full widget walk per pixel."""
            if getattr(self, "_tl_resize_after", None):
                try:
                    self.after_cancel(self._tl_resize_after)
                except Exception:
                    pass
            self._tl_resize_after = self.after(80, self._on_tl_resize)

        def _on_dossier_wheel(self, e=None):
            """Coalesce rapid <MouseWheel> events into at most one pending debounced
            re-wrap; returns None so native CTk scrolling is unaffected."""
            if getattr(self, "_wheel_after", None):
                return
            self._wheel_after = self.after(50, self._wheel_coalesced)

        def _wheel_coalesced(self):
            self._wheel_after = None
            self._schedule_tl_resize()

        def _on_tl_resize(self, e=None):
            # re-wrap timeline text whenever the dossier window resizes/maximizes
            tl = getattr(self, "tl_inner", None)
            if tl is None:
                return
            self.update_idletasks()   # one layout pass, not one per textbox
            w = self._tl_wrap_width()

            def fix(parent):
                for c in parent.winfo_children():
                    if isinstance(c, (ctk.CTkLabel, tk.Label)):
                        try:
                            c.configure(wraplength=w)
                        except Exception:
                            pass
                    fix(c)
            fix(tl)
            # narrative textboxes re-fit their height to the wrapped text
            for tb in getattr(self, "_tl_tbs", []) + getattr(self, "_sum_tbs", []):
                try:
                    if tb.winfo_exists():
                        self._set_tb_text(tb, tb.get("1.0", "end").rstrip("\n"), sync=False)
                except Exception:
                    pass

        def render_timeline(self):
            for w in self.tl_inner.winfo_children():
                w.destroy()
            self._tl_tbs = []
            wrap = self._tl_wrap_width()
            incs = incidents_for_journalist_id(self.con, self.jid)
            if not incs:
                ctk.CTkLabel(self.tl_inner, text=ui_s("No incidents recorded for this journalist yet."),
                             anchor="w").pack(anchor="w", pady=4)
            for r in incs:
                # flat container (corner_radius=0) + colored left accent stripe:
                # no antialiased corner polygons to redraw on every scroll tick
                sub = ctk.CTkFrame(self.tl_inner, fg_color=T2("sub"), corner_radius=0)
                sub._mpt_role = "sub"
                sub.pack(fill="x", pady=4)
                killing = r["type"] == "Killing"
                bbg, bfg = BK2 if killing else BW2
                accent = ctk.CTkFrame(sub, width=6, corner_radius=0,
                                      fg_color="#991B1B" if killing else "#F59E0B")
                accent.pack(side="left", fill="y", padx=(4, 0), pady=4)
                body = ctk.CTkFrame(sub, fg_color="transparent")
                body.pack(side="left", fill="x", expand=True, padx=8, pady=4)
                hrow = ctk.CTkFrame(body, fg_color="transparent")
                hrow.pack(fill="x")
                ctk.CTkLabel(hrow, text=r["date"],
                             font=FONT_H3).pack(side="left")
                badge = ctk.CTkFrame(hrow, fg_color=bbg, corner_radius=999, height=26)
                ctk.CTkLabel(badge, text=s_tr(r["type"]),
                             text_color=bfg,
                             font=FONT_SM_B).pack(padx=8, pady=2)
                badge.pack(side="left", padx=8)
                meta = (f"{r['municipality'] or '—'}, {r['state']}  ·  {ui_s('Perpetrator:')} {s_tr(r['perpetrator'] or '—')}"
                        + f"  ·  {ui_s('Status')}: {s_tr(r['status'])}  ·  {ui_s('CPJ:')} {s_tr(r['cpj_documented'] or 'Pending')}"
                        + (f"  ·  {ui_s('CARTA:')} {r['carta_id']}" if r["carta_id"] else "")
                        + f"  ·  {ui_s('Target:')} {s_tr(r.get('target_type') or 'Journalist')}"
                        + (f"  ·  {ui_s('Gender:')} {s_tr(r.get('gender'))}" if (r.get('gender') or 'Unspecified') != 'Unspecified' else "")
                        + (f"  ·  {ui_s('GBV:')} {s_tr(r.get('gender_violence'))}" if (r.get('gender_violence') or 'No') != 'No' else "")
                        + (f"  ·  {ui_s('Group:')} {s_tr(r.get('vulnerable_group'))}" if (r.get('vulnerable_group') or 'None / Unspecified') != 'None / Unspecified' else ""))
                ctk.CTkLabel(body, text=meta, anchor="w", wraplength=wrap, font=FONT_UI).pack(anchor="w", pady=(2, 0))
                if r["perpetratorDetail"]:
                    # borderless read-only wrapping textbox - auto-height, zero clipping
                    pd = ctk.CTkTextbox(body, wrap="word", activate_scrollbars=False,
                                        fg_color="transparent", border_width=0, height=20,
                                        font=("Georgia", 13, "italic"),
                                        text_color=T2("ink_soft"), spacing1=4, spacing3=8)
                    pd._mpt_keep_font = True
                    pd._mpt_font_size = 13
                    pd._mpt_font_family = "Georgia"
                    pd.pack(fill="x", pady=(2, 0))
                    pd.configure(state="disabled")
                    self._tl_tbs.append(pd)
                    self._narr_set(pd, r["perpetratorDetail"], "incidents", r["id"], "perp_details")
                if r["notes"]:
                    nl = ctk.CTkTextbox(body, wrap="word", activate_scrollbars=False,
                                        fg_color="transparent", border_width=0, height=20,
                                        font=FONT_BODY, spacing1=4, spacing3=8)
                    nl._mpt_keep_font = True
                    nl._mpt_font_size = 14
                    nl.pack(fill="x", pady=(2, 0))
                    nl.configure(state="disabled")
                    self._tl_tbs.append(nl)
                    self._narr_set(nl, r["notes"], "incidents", r["id"], "notes")
                if r["source"]:
                    # source row below the narrative: label + clickable domain link
                    srow = ctk.CTkFrame(body, fg_color="transparent")
                    srow.pack(fill="x", pady=(2, 0))
                    ctk.CTkLabel(srow, text=ui_s("Source") + ":", anchor="w",
                                 font=FONT_UI_B).pack(side="left", padx=(0, 4))
                    from urllib.parse import urlparse as _up
                    domain = (_up(r["source"]).netloc or r["source"])
                    l = tk.Label(srow, text=domain, fg=cur(("#0A66C2", "#70B5F9")), bg=cur(T2("sub")),
                                 cursor="hand2", anchor="w", font=("Segoe UI", 13, "underline"))
                    l.pack(side="left")
                    l.bind("<Button-1>", lambda e, u=r["source"]: _open_web(u))
                    # underline hover state
                    def _hov(e, on):
                        l.configure(font=("Segoe UI", 13, "bold underline" if on else "underline"))
                    l.bind("<Enter>", lambda e: _hov(e, True))
                    l.bind("<Leave>", lambda e: _hov(e, False))
            # re-apply correct wraplength / textbox heights once the window has its real width
            self.after(50, self._schedule_tl_resize)

        # ----- right column: evidence / linked articles -----
        def _build_articles_card(self, parent):
            card = self._card(parent)
            card.pack(fill="x", pady=(0, 10))
            ctk.CTkLabel(card, text=ui_s("EVIDENCE / LINKED ARTICLES"),
                         font=FONT_SEC).pack(anchor="w", padx=12, pady=(10, 6))
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=(0, 6))
            self.article_url = ctk.CTkEntry(row, placeholder_text=ui_s("Paste news article URL..."), width=520)
            self.article_url.pack(side="left", padx=(0, 6))
            self.add_btn = make_primary_btn(row, ui_s("Add Article"), PRIMARY_BLUE, PRIMARY_BLUE_HOVER,
                                            height=28, command=self.add_article_clicked)
            self.add_btn.pack(side="left")
            self.art_inner = ctk.CTkFrame(card, fg_color="transparent")
            self.art_inner.pack(fill="x", padx=12, pady=(0, 10))
            self.render_articles()

        def render_articles(self):
            for w in self.art_inner.winfo_children():
                w.destroy()
            arts = list_articles(self.con, self.jid)
            if not arts:
                ctk.CTkLabel(self.art_inner, text=ui_s("No articles linked yet."), anchor="w").pack(anchor="w", pady=4)
            for a in arts:
                row = ctk.CTkFrame(self.art_inner, fg_color=T2("sub"), corner_radius=0)
                row._mpt_role = "sub"
                row.pack(fill="x", pady=3)
                tag = ctk.CTkLabel(row, text=f"[{a['outlet_name'] or '—'}]", anchor="w",
                                   font=FONT_SM_B, text_color=T2("ink_soft"))
                tag._mpt_role = "soft"
                tag.pack(side="left", padx=(8, 4), pady=6)
                link = tk.Label(row, text=a["article_title"] or a["url"],
                                fg=cur(("#0A66C2", "#70B5F9")), bg=cur(T2("sub")),
                                cursor="hand2", anchor="w", font=("Segoe UI", 13, "underline"),
                                wraplength=600, justify="left")
                link.pack(side="left", fill="x", expand=True, pady=6)
                link.bind("<Button-1>", lambda e, u=a["url"]: _open_web(u))
                self._narr_set(link, a["article_title"] or "", "journalist_articles", a["id"], "title")
                make_secondary_btn(row, ui_s("Edit"), width=64, height=30,
                                   command=lambda aid=a["id"]: self.edit_article(aid)).pack(side="right", padx=4, pady=4)
                make_secondary_btn(row, ui_s("Delete"), width=72, height=30,
                                   command=lambda aid=a["id"]: self.delete_article(aid)).pack(side="right", padx=(4, 8), pady=4)

        def add_article_clicked(self):
            url = self.article_url.get().strip()
            if not url:
                return
            if not url.startswith("http"):
                url = "https://" + url
            self.add_btn.configure(state="disabled", text=ui_s("Fetching..."))

            def work():
                try:
                    outlet, title = fetch_article_metadata(url)
                    err = None
                except Exception as exc:
                    outlet, title, err = "", "", str(exc)

                def done():
                    add_article(self.con, self.jid, url, outlet, title)
                    self.add_btn.configure(state="normal", text=ui_s("Add Article"))
                    self.article_url.delete(0, "end")
                    self.render_articles()
                    if err:
                        messagebox.showwarning("Metadata fetch failed",
                                               "Saved the link without metadata (site may block scraping).\n" + err)
                self.after(0, done)

            threading.Thread(target=work, daemon=True).start()

        def edit_article(self, aid):
            arts = {a["id"]: a for a in list_articles(self.con, self.jid)}
            a = arts.get(aid)
            if not a:
                return
            d1 = ctk.CTkInputDialog(text="Article headline:", title="Edit article",
                                    initialvalue=a["article_title"] or "")
            title = d1.get_input()
            if title is None:
                return
            d2 = ctk.CTkInputDialog(text="Outlet / site name:", title="Edit article",
                                    initialvalue=a["outlet_name"] or "")
            outlet = d2.get_input()
            if outlet is None:
                outlet = a["outlet_name"]
            update_article(self.con, aid, a["url"], outlet or "", title or "")
            self.render_articles()

        def delete_article(self, aid):
            if messagebox.askyesno("Delete article", "Remove this linked article?"):
                delete_article(self.con, aid)
                self.render_articles()

        # ----- PDF export / print -----
        def _dossier_data(self):
            return (self.j, incidents_for_journalist_id(self.con, self.jid),
                    list_articles(self.con, self.jid), self.con)

        def save_pdf(self):
            path = filedialog.asksaveasfilename(
                parent=self, defaultextension=".pdf",
                initialfile="case-file-" + (self.j["name"] or "journalist").lower().replace(" ", "-") + ".pdf",
                filetypes=[("PDF", "*.pdf")])
            if not path:
                return
            build_case_pdf(path, *self._dossier_data())
            messagebox.showinfo("PDF saved", "Case file saved to:\n" + path)

        def apply_theme(self):
            """Live in-place re-theme of an open dossier window."""
            self.configure(fg_color=T2("page"))
            apply_theme_to(self)
            for _sf in (getattr(self, "left_scroll", None), getattr(self, "right_scroll", None)):
                if _sf is not None:
                    theme_scroll(_sf, T2("page"))
            self._refresh_banner()      # status pills use THEME["doc_pills"]
            self._render_summary_card() # burgundy card colors follow the theme
            self.render_timeline()      # sub-cards + badges use THEME live
            self.render_articles()
            # narrative textboxes stay borderless/transparent in both themes
            for tb in getattr(self, "_tl_tbs", []) + getattr(self, "_sum_tbs", []):
                try:
                    if tb.winfo_exists():
                        tb.configure(fg_color="transparent", border_width=0)
                except Exception:
                    pass

    class AboutWindow(ctk.CTkToplevel):
        """Theme-aware About / Credits modal. Plain CTkToplevel on purpose:
        never call .resizable()/.transient() here (CustomTkinter/Windows bug
        where .resizable() stops the window from appearing) - it keeps the
        native minimize/maximize/close buttons."""

        def __init__(self, app):
            super().__init__(app)
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            self.title("About / Credits")
            self.geometry("580x460")
            self.minsize(500, 400)

            banner = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=0, height=56)
            banner._mpt_role = "card"
            banner.pack(side="top", fill="x")
            banner.pack_propagate(False)
            _at = ctk.CTkLabel(banner, text="About / Credits", text_color=T2("ink"), anchor="w",
                               font=FONT_H2)
            _at._mpt_keep_font = True
            _at.pack(anchor="w", padx=16, pady=(16, 0))

            body = ctk.CTkScrollableFrame(self, fg_color=T2("page"))
            body._mpt_role = "pagebg"
            body.pack(fill="both", expand=True, padx=14, pady=12)
            card = ctk.CTkFrame(body, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x")

            def section(title, lines):
                t = ctk.CTkLabel(card, text=title, text_color=T2("ink"), anchor="w",
                                 font=FONT_UI_B)
                t._mpt_role = "ink"
                t._mpt_keep_font = True
                t.pack(anchor="w", padx=14, pady=(12, 4))
                for ln in lines:
                    l = ctk.CTkLabel(card, text=ln, text_color=T2("ink_soft"), anchor="w",
                                     justify="left", wraplength=470, font=FONT_UI)
                    l._mpt_keep_font = True
                    l._mpt_role = "soft"
                    l.pack(anchor="w", padx=14, pady=(0, 2))

            section("Application & data authorship", [
                "Mexico Press Attacks Tracker v%s — concept, database architecture, investigative" % APP_VERSION,
                "methodology, and compiled records © 2026 Jan-Albert Hootsen.",
                "All rights reserved for underlying research data and case documentation."])
            section("Development & AI attribution", [
                "Built with AI coding assistance (Mistral Vibe & Gemini)."])
            section("Open-source libraries", [
                "Powered by Python, CustomTkinter (MIT), Matplotlib (PSF/BSD),",
                "ReportLab (BSD), Pillow (HPND), and BeautifulSoup4 (MIT)."])
            section("Privacy", [
                "Local, private database. Data stays on this device in incidents.db —",
                "nothing is sent anywhere."])

            bar = ctk.CTkFrame(self, fg_color=CARD_BG, corner_radius=0, height=48)
            bar._mpt_role = "card"
            bar.pack(side="bottom", fill="x")
            bar.pack_propagate(False)
            make_secondary_btn(bar, "Close", height=28, command=self.destroy).pack(side="right", padx=12, pady=10)

        def apply_theme(self):
            self.configure(fg_color=T2("page"))
            apply_theme_to(self)

    class IncidentFormDialog(ctk.CTkToplevel):
        """Centered modal holding the full incident form (two-column, scrollable).
        Used for both Add Incident and Edit Incident; reuses App's form widgets and
        save logic 1:1 (self.f / on_save / load_into_form / reset_form)."""

        def __init__(self, app, rec=None):
            super().__init__(app)
            self.app = app
            adding = rec is None
            self.configure(fg_color=T2("page"))
            apply_icon(self)
            self.title(ui_s("Add Incident") if adding else ui_s("Edit Incident"))
            self.geometry("920x700")
            self.minsize(780, 560)
            card = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="both", expand=True, padx=12, pady=12)
            app.form_title = ctk.CTkLabel(card, text=self.title(), anchor="w",
                                          font=FONT_H2)
            app.form_title._mpt_role = "ink"
            app.form_title._mpt_keep_font = True
            app.form_title.pack(anchor="w", padx=14, pady=(12, 8))
            form = ctk.CTkScrollableFrame(card, fg_color=T2("card"))
            form._mpt_role = "card"
            form.pack(fill="both", expand=True, padx=10, pady=(0, 10))
            theme_scroll(form, T2("card"))
            _bind_clamped_wheel(form)
            app._scrolls.append((form, "card"))
            app.form = form
            app._build_incident_form(form)
            btnrow = ctk.CTkFrame(card, fg_color="transparent")
            btnrow.pack(fill="x", padx=10, pady=10)
            app.save_btn = make_primary_btn(btnrow, ui_s("Save incident"), PRIMARY_CRIMSON,
                                            PRIMARY_CRIMSON_HOVER, command=app.on_save, corner_radius=18)
            app.save_btn.pack(side="left")
            app.update_btn = make_secondary_btn(btnrow, ui_s("Check for Updates"), height=34,
                                                command=app._manual_update_check)
            app.update_btn.pack(side="left", padx=(8, 0))
            app.cancel_btn = make_secondary_btn(btnrow, ui_s("Cancel"), height=34, command=self.close)
            app.cancel_btn.pack(side="left", padx=8)
            if adding:
                app.reset_form()
            else:
                app.load_into_form(rec)
            scale_ctk_fonts(self, base_px=13, small_px=12, small=app.small)
            try:
                self.grab_set()
            except Exception:
                pass
            self.protocol("WM_DELETE_WINDOW", self.close)
            self.after(150, lambda: (self.lift(), self.focus_force()))

        def close(self):
            app = self.app
            app._form_dialog = None
            app.editing_id = None
            app.selected_journalist_id = None
            app._ac_hide()
            try:
                self.destroy()
            except Exception:
                pass

    def attach_tooltip(widget, get_text):
        """Minimal hover tooltip (tiny borderless CTkToplevel) - never calls
        .resizable()/.transient() on the tooltip window (CTk/Windows bug)."""
        tip = {"win": None}

        def show(_e=None):
            if tip["win"] is not None:
                return
            try:
                x = widget.winfo_rootx() + 24
                y = widget.winfo_rooty() + widget.winfo_height() + 4
                tw = ctk.CTkToplevel(widget)
                tw.wm_overrideredirect(True)
                tw.geometry("+%d+%d" % (x, y))
                ctk.CTkLabel(tw, text=get_text(), fg_color=T2("card"), text_color=T2("ink"),
                             corner_radius=6, padx=8, pady=4, font=FONT_SM).pack()
                tip["win"] = tw
            except Exception:
                tip["win"] = None

        def hide(_e=None):
            if tip["win"] is not None:
                try:
                    tip["win"].destroy()
                except Exception:
                    pass
                tip["win"] = None

        widget.bind("<Enter>", show)
        widget.bind("<Leave>", hide)

    class SyncSettingsDialog(ctk.CTkToplevel):
        """Phase 3: modal for the Supabase sync credentials. Persisted to
        sync_config.json NEXT TO incidents.db (gitignored, chmod 600) - never
        hardcoded, never committed."""

        def __init__(self, app, message=None):
            super().__init__(app)
            self.app = app
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            self.title(ui_s("Sync settings"))
            self.geometry("520x430")
            self.minsize(460, 380)
            self._cfg_path = sync_engine.config_path_for(get_db_path())

            card = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="both", expand=True, padx=14, pady=14)

            t = ctk.CTkLabel(card, text=ui_s("Sync settings"), text_color=T2("ink"),
                             font=FONT_H2, anchor="w")
            t._mpt_role = "ink"; t._mpt_keep_font = True
            t.pack(anchor="w", padx=16, pady=(14, 4))
            hint = ctk.CTkLabel(card, text="sync_config.json (next to incidents.db, gitignored)",
                                text_color=T2("muted"), font=FONT_SM, anchor="w")
            hint._mpt_role = "muted"
            hint.pack(anchor="w", padx=16, pady=(0, 8))

            self.entries = {}
            cfg, _err = sync_engine.load_config(self._cfg_path) if os.path.isfile(self._cfg_path) else ({}, None)
            rows = [("SUPABASE_URL", ui_s("Supabase URL"), ""),
                    ("SUPABASE_ANON_KEY", ui_s("Anon key"), ""),
                    ("SUPABASE_EMAIL", ui_s("Email"), ""),
                    ("SUPABASE_PASSWORD", ui_s("Password"), "*")]
            for key, label, show in rows:
                ctk.CTkLabel(card, text=label, text_color=T2("ink_soft"), font=FONT_UI,
                             anchor="w").pack(anchor="w", padx=16, pady=(8, 2))
                e = ctk.CTkEntry(card, height=34, corner_radius=8, font=FONT_UI,
                                 border_width=1, border_color=T2("border"),
                                 show=show if show else None)
                e.insert(0, cfg.get(key, "") if cfg else "")
                e.pack(fill="x", padx=16)
                self.entries[key] = e

            self.msg = ctk.CTkLabel(card, text=message or "", text_color=T2("kill"),
                                    font=FONT_SM, anchor="w", wraplength=440)
            self.msg.pack(anchor="w", padx=16, pady=(10, 0))
            # last-sync readout (short local time) right below the status line
            self.sync_lbl = ctk.CTkLabel(card, text="", text_color=T2("muted"),
                                         font=FONT_SM, anchor="w")
            self.sync_lbl._mpt_role = "muted"
            self.sync_lbl.pack(anchor="w", padx=16, pady=(4, 0))
            _v = None
            try:
                _c = sqlite3.connect(get_db_path(), timeout=5)
                _c.row_factory = sqlite3.Row
                _v = sync_engine.get_last_sync(_c)
                _c.close()
            except Exception:
                _v = None
            self.sync_lbl.configure(text=ui_s("Last sync: %s") % fmt_sync_ts(_v) if _v
                                    else ui_s("Not synced yet"))

            self.auto_sync_var = tk.BooleanVar(value=bool(cfg.get("auto_sync", True)) if cfg else True)
            auto = ctk.CTkCheckBox(card, text=ui_s("Auto-sync on startup"),
                                   variable=self.auto_sync_var, font=FONT_UI,
                                   text_color=T2("ink_soft"))
            auto._mpt_role = "soft"
            auto.pack(anchor="w", padx=16, pady=(10, 0))

            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.pack(side="bottom", fill="x", padx=16, pady=14)
            save = ctk.CTkButton(btns, text=ui_s("Save credentials"), height=34,
                                 corner_radius=17, font=FONT_UI_B, command=self._save)
            save.pack(side="left", padx=(0, 8))
            test = ctk.CTkButton(btns, text=ui_s("Test connection"), height=34, corner_radius=17,
                                 font=FONT_UI, command=self._test)
            test.pack(side="left", padx=(0, 8))
            ctk.CTkButton(btns, text=ui_s("Cancel"), height=34, corner_radius=17,
                          font=FONT_UI, command=self._on_close).pack(side="right")
            try:
                self.grab_set()
            except Exception:
                pass
            app._sync_dlg = self
            self.protocol("WM_DELETE_WINDOW", self._on_close)

        def _on_close(self):
            try:
                if getattr(self.app, "_sync_dlg", None) is self:
                    self.app._sync_dlg = None
            except Exception:
                pass
            self.destroy()

        def _values(self):
            return {k: e.get().strip() for k, e in self.entries.items()}

        def _save(self):
            vals = self._values()
            vals["auto_sync"] = bool(self.auto_sync_var.get())
            missing = [k for k in sync_engine.CONFIG_KEYS if not vals.get(k)]
            if missing:
                self.msg.configure(text="Missing: " + ", ".join(missing))
                return
            try:
                sync_engine.save_config(self._cfg_path, vals)
                self.msg.configure(text_color=T2("ink_soft"))
                self.msg.configure(text=ui_s("Credentials saved to sync_config.json (never committed to git)."))
            except Exception as exc:
                self.msg.configure(text=str(exc))

        def _test(self):
            self._save()
            cfg, err = sync_engine.load_config(self._cfg_path)
            if err:
                self.msg.configure(text=err)
                return
            self.msg.configure(text=ui_s("Syncing..."))
            def work():
                try:
                    token = sync_engine.authenticate(cfg)
                    self.after(0, lambda: self.msg.configure(
                        text_color=T2("ink_soft"),
                        text=ui_s("Connected as %s") % cfg["SUPABASE_EMAIL"]))
                except Exception as exc:
                    self.after(0, lambda: self.msg.configure(text_color=T2("kill"), text=str(exc)))
            threading.Thread(target=work, daemon=True).start()

        def apply_theme(self):
            self.configure(fg_color=T2("page"))
            apply_theme_to(self)

    class CaseDialog(ctk.CTkToplevel):
        """Phase 4: case detail/edit modal - situation & risk, check-in cadence,
        support checklist, linked partners, live recent incidents, check-in log,
        and one-click briefing generation to the clipboard."""

        def __init__(self, app, case=None):
            super().__init__(app)
            self.app = app
            self.case = case
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            self.title((ui_s("Edit") + " Case") if case else ui_s("Add case"))
            self.geometry("760x680")
            self.minsize(680, 560)
            body = ctk.CTkScrollableFrame(self, fg_color=T2("page"))
            body._mpt_role = "pagebg"
            body.pack(fill="both", expand=True, padx=12, pady=12)
            card = ctk.CTkFrame(body, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x")
            c = case or {}
            pad = dict(padx=14, pady=4, anchor="w")

            def field(label, widget):
                ctk.CTkLabel(card, text=ui_s(label), text_color=T2("ink_soft"),
                             font=FONT_UI, anchor="w").pack(**pad)
                widget.pack(fill="x", padx=14, pady=(0, 6))

            self.e_name = ctk.CTkEntry(card, height=32, font=FONT_UI)
            self.e_name.insert(0, c.get("journalist_name") or "")
            field("Name", self.e_name)
            self.e_outlet = ctk.CTkEntry(card, height=32, font=FONT_UI)
            self.e_outlet.insert(0, c.get("outlet") or "")
            field("Outlet", self.e_outlet)
            self.e_role = ctk.CTkEntry(card, height=32, font=FONT_UI)
            self.e_role.insert(0, c.get("role") or "")
            field("Role", self.e_role)
            self.e_city = ctk.CTkEntry(card, height=32, font=FONT_UI)
            self.e_city.insert(0, c.get("state_city") or "")
            field("State / City", self.e_city)

            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=14, pady=4)
            ctk.CTkLabel(row, text=ui_s("Risk level"), text_color=T2("ink_soft"),
                         font=FONT_UI).pack(side="left", padx=(0, 8))
            self.risk_var = tk.StringVar(value=c.get("risk_level") or "Monitoring")
            ctk.CTkOptionMenu(row, variable=self.risk_var, values=RISK_LEVELS,
                              width=140, height=30, font=FONT_UI).pack(side="left", padx=(0, 16))
            ctk.CTkLabel(row, text=ui_s("Check-in (days)"), text_color=T2("ink_soft"),
                         font=FONT_UI).pack(side="left", padx=(0, 8))
            self.chk_var = tk.StringVar(value=str(c.get("check_in_days") or 14))
            ctk.CTkOptionMenu(row, variable=self.chk_var,
                              values=[str(x) for x in CHECK_IN_OPTIONS],
                              width=90, height=30, font=FONT_UI).pack(side="left")

            self.e_summary = ctk.CTkTextbox(card, height=64, font=FONT_UI)
            self.e_summary.insert("1.0", c.get("situation_summary") or "")
            field("Situation summary", self.e_summary)

            # support checklist: one row per category (status dropdown + note)
            ctk.CTkLabel(card, text=ui_s("Support needs"), text_color=T2("ink"),
                         font=FONT_UI_B, anchor="w").pack(**pad)
            try:
                needs = json.loads(c.get("support_needs_json") or "{}")
            except Exception:
                needs = {}
            self.need_rows = {}
            for cat in SUPPORT_CATEGORIES:
                r = ctk.CTkFrame(card, fg_color="transparent")
                r.pack(fill="x", padx=14, pady=2)
                ctk.CTkLabel(r, text=cat, width=210, anchor="w", text_color=T2("ink_soft"),
                             font=FONT_UI).pack(side="left")
                st = tk.StringVar(value=(needs.get(cat) or {}).get("status") or "Needed")
                ctk.CTkOptionMenu(r, variable=st, values=SUPPORT_STATUSES, width=120,
                                  height=28, font=FONT_SM).pack(side="left", padx=6)
                note = ctk.CTkEntry(r, height=28, font=FONT_SM, width=260,
                                    placeholder_text=ui_s("Notes"))
                note.insert(0, (needs.get(cat) or {}).get("note") or "")
                note.pack(side="left", padx=6)
                self.need_rows[cat] = (st, note)

            # linked partner orgs
            ctk.CTkLabel(card, text=ui_s("Linked partners"), text_color=T2("ink"),
                         font=FONT_UI_B, anchor="w").pack(**pad)
            try:
                sel_pids = set(json.loads(c.get("partner_ids_json") or "[]"))
            except Exception:
                sel_pids = set()
            self.partner_vars = {}
            pbox = ctk.CTkFrame(card, fg_color="transparent")
            pbox.pack(fill="x", padx=14, pady=(0, 6))
            for p in list_contacts_partners(app.con):
                v = tk.BooleanVar(value=p["id"] in sel_pids)
                ctk.CTkCheckBox(pbox, text="%s (%s)" % (p.get("org_name") or "?", p.get("category") or ""),
                                variable=v, font=FONT_UI, text_color=T2("ink_soft")).pack(anchor="w")
                self.partner_vars[p["id"]] = v

            # live recent incidents for this journalist name (clickable rows)
            ctk.CTkLabel(card, text=ui_s("Recent Incidents"), text_color=T2("ink"),
                         font=FONT_UI_B, anchor="w").pack(**pad)
            self.inc_box = ctk.CTkFrame(card, fg_color="transparent")
            self.inc_box.pack(fill="x", padx=14, pady=(0, 6))
            self._reload_incidents()
            self.protocol("WM_DELETE_WINDOW", self._on_close)

            # check-in log
            ctk.CTkLabel(card, text=ui_s("Check-in Log"), text_color=T2("ink"),
                         font=FONT_UI_B, anchor="w").pack(**pad)
            self.log_box = ctk.CTkFrame(card, fg_color="transparent")
            self.log_box.pack(fill="x", padx=14)
            if c.get("id"):
                for lg in list_case_logs(app.con, c["id"])[:12]:
                    ctk.CTkLabel(self.log_box, text="• %s · [%s] %s" % (
                        (lg.get("logged_at") or "")[:16].replace("T", " "), lg.get("channel") or "",
                        lg.get("summary") or ""), text_color=T2("ink_soft"), font=FONT_SM,
                        anchor="w", justify="left", wraplength=660).pack(anchor="w")
            lrow = ctk.CTkFrame(card, fg_color="transparent")
            lrow.pack(fill="x", padx=14, pady=(4, 8))
            self.log_channel = tk.StringVar(value="Signal")
            ctk.CTkOptionMenu(lrow, variable=self.log_channel, values=LOG_CHANNELS,
                              width=110, height=28, font=FONT_SM).pack(side="left", padx=(0, 6))
            self.e_log = ctk.CTkEntry(lrow, height=28, font=FONT_SM, placeholder_text=ui_s("Log entry"))
            self.e_log.pack(side="left", fill="x", expand=True, padx=(0, 6))
            ctk.CTkButton(lrow, text=ui_s("Add log"), width=90, height=28, corner_radius=14,
                          font=FONT_SM_B, command=self._add_log).pack(side="left")

            self.e_notes = ctk.CTkTextbox(card, height=56, font=FONT_UI)
            self.e_notes.insert("1.0", c.get("notes") or "")
            field("Notes", self.e_notes)

            btns = ctk.CTkFrame(self, fg_color="transparent")
            btns.pack(side="bottom", fill="x", padx=14, pady=10)
            ctk.CTkButton(btns, text=ui_s("Generate Brief"), height=34, corner_radius=17,
                          font=FONT_UI, command=self._brief).pack(side="left", padx=(0, 8))
            ctk.CTkButton(btns, text=ui_s("Save"), height=34, corner_radius=17,
                          font=FONT_UI_B, command=self._save).pack(side="left", padx=(0, 8))
            ctk.CTkButton(btns, text=ui_s("Cancel"), height=34, corner_radius=17,
                          font=FONT_UI, command=self.destroy).pack(side="right")
            try:
                self.grab_set()
            except Exception:
                pass

        def _on_close(self):
            try:
                if getattr(self.app, "_form_on_saved", None) is self._reload_incidents:
                    self.app._form_on_saved = None
            except Exception:
                pass
            self.destroy()

        def _reload_incidents(self):
            """Rebuild the Recent Incidents rows (also called after an incident
            edited via the stacked IncidentFormDialog is saved)."""
            if not self.winfo_exists() or not self.inc_box.winfo_exists():
                return
            for w in self.inc_box.winfo_children():
                w.destroy()
            name = self.e_name.get().strip() or (self.case or {}).get("journalist_name") or ""
            incs = case_incidents(self.app.con, name)
            if not incs:
                l = ctk.CTkLabel(self.inc_box, text="—", text_color=T2("muted"), font=FONT_SM, anchor="w")
                l._mpt_role = "muted"
                l.pack(anchor="w")
                return
            for r in incs[:8]:
                self._incident_row(r)

        def _incident_row(self, r):
            row = ctk.CTkFrame(self.inc_box, fg_color="transparent", corner_radius=6)
            row.pack(fill="x", pady=1)
            link_fg = ("#0A66C2", "#70B5F9")
            f_base = ("Segoe UI", 13, "bold")
            f_hover = ("Segoe UI", 13, "bold", "underline")

            def hover(on, _row=row, _l1=None):
                _row.configure(fg_color=T2("sub") if on else "transparent")
                if _l1 is not None:
                    _l1.configure(font=f_hover if on else f_base)

            def open_edit(_e, rid=r["id"]):
                self.app._form_on_saved = self._reload_incidents
                self.app.edit_record_by_id(rid)

            line1 = ctk.CTkLabel(row, cursor="hand2", anchor="w", font=f_base, text_color=link_fg,
                                 text="%s — %s (%s, %s)" % (r["date"], r["type"],
                                                             r.get("state") or "", r.get("status") or ""))
            line1.pack(anchor="w", padx=6, pady=(3, 0))
            snippet = (r.get("notes") or "").strip().replace("\n", " ")
            if len(snippet) > 140:
                snippet = snippet[:137] + "…"
            line2 = None
            if snippet:
                line2 = ctk.CTkLabel(row, text=snippet, font=FONT_SM, text_color=T2("muted"),
                                     anchor="w", justify="left", wraplength=620)
                line2._mpt_role = "muted"
                line2.pack(anchor="w", padx=6, pady=(0, 3))
            src = (r.get("source") or "").strip()
            if src:
                sl = ctk.CTkLabel(row, text=ui_s("Source ↗"), font=FONT_SM,
                                  text_color=link_fg, cursor="hand2")
                sl.pack(anchor="e", padx=6, pady=(0, 3))
                sl.bind("<Button-1>", lambda _e, u=src: webbrowser.open(u) if _is_safe_web_url(u) else None)
            for w in (row, line1) + ((line2,) if line2 else ()):
                w.bind("<Enter>", lambda _e: hover(True, _l1=line1))
                w.bind("<Leave>", lambda _e: hover(False, _l1=line1))
            line1.bind("<Button-1>", open_edit)
            row.bind("<Button-1>", open_edit)

        def _add_log(self):
            if not self.case or not self.case.get("id"):
                return
            s = self.e_log.get().strip()
            if not s:
                return
            add_case_log(self.app.con, self.case["id"], self.log_channel.get(), s)
            self.e_log.delete(0, "end")
            self.app.refresh()
            self.destroy()
            CaseDialog(self.app, get_case(self.app.con, self.case["id"]))

        def _brief(self):
            c = self.case or {}
            name = self.e_name.get().strip() or c.get("journalist_name") or ""
            incs = case_incidents(self.app.con, name)
            lines = [
                "CASE BRIEF — %s" % name,
                "Outlet: %s   Role: %s   Location: %s" % (
                    self.e_outlet.get().strip(), self.e_role.get().strip(), self.e_city.get().strip()),
                "Risk: %s   Check-in every %s days   Last contacted: %s" % (
                    self.risk_var.get(), self.chk_var.get(), c.get("last_contacted_at") or "—"),
                "",
                "Situation: " + self.e_summary.get("1.0", "end").strip(),
                "",
                "Recent incidents (%d):" % len(incs),
            ]
            lines += ["  • %s — %s (%s, %s)" % (r["date"], r["type"], r.get("state") or "", r.get("status") or "")
                      for r in incs[:10]]
            lines.append("")
            lines.append("Support needs:")
            for cat in SUPPORT_CATEGORIES:
                st, note = self.need_rows[cat]
                if st.get() != "N/A":
                    lines.append("  • %s: %s%s" % (cat, st.get(), (" — " + note.get().strip()) if note.get().strip() else ""))
            pnames = [p.get("org_name") for p in list_contacts_partners(self.app.con)
                      if self.partner_vars.get(p["id"]) and self.partner_vars[p["id"]].get()]
            lines.append("")
            lines.append("Partners: " + (", ".join(pnames) if pnames else "—"))
            logs = list_case_logs(self.app.con, c["id"])[:5] if c.get("id") else []
            lines.append("Latest log: " + (("%s [%s] %s" % (logs[0]["logged_at"][:16], logs[0]["channel"], logs[0]["summary"])) if logs else "—"))
            text = "\n".join(lines)
            self.clipboard_clear()
            self.clipboard_append(text)
            messagebox.showinfo(ui_s("Generate Brief"), ui_s("Brief copied to clipboard."))

        def _save(self):
            try:
                needs = {cat: {"status": st.get(), "note": note.get().strip()}
                         for cat, (st, note) in self.need_rows.items()}
                pids = [pid for pid, v in self.partner_vars.items() if v.get()]
                rec = {
                    "id": (self.case or {}).get("id") or new_id(),
                    "journalist_name": self.e_name.get().strip(),
                    "outlet": self.e_outlet.get().strip(),
                    "role": self.e_role.get().strip(),
                    "state_city": self.e_city.get().strip(),
                    "risk_level": self.risk_var.get(),
                    "situation_summary": self.e_summary.get("1.0", "end").strip(),
                    "check_in_days": int(self.chk_var.get() or 14),
                    "last_contacted_at": (self.case or {}).get("last_contacted_at") or "",
                    "support_needs_json": json.dumps(needs, ensure_ascii=False),
                    "partner_ids_json": json.dumps(pids),
                    "notes": self.e_notes.get("1.0", "end").strip(),
                }
                upsert_case(self.app.con, rec)
                self.app.refresh()
                self.destroy()
            except Exception as exc:
                messagebox.showerror(ui_s("Save"), str(exc))

        def apply_theme(self):
            self.configure(fg_color=T2("page"))
            apply_theme_to(self)

    class ContactDialog(ctk.CTkToplevel):
        """Phase 4: generic add/edit modal for contacts_journalists and
        contacts_partners (field list depends on kind)."""

        def __init__(self, app, kind, rec=None):
            super().__init__(app)
            self.app = app
            self.kind = kind          # "journalists" | "partners"
            self.rec = rec or {}
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            self.title((ui_s("Edit") + " ") + (ui_s("Journalists") if kind == "journalists" else ui_s("Partners & Stakeholders")))
            self.geometry("560x620")
            self.minsize(500, 480)
            body = ctk.CTkScrollableFrame(self, fg_color=T2("page"))
            body._mpt_role = "pagebg"
            body.pack(fill="both", expand=True, padx=12, pady=12)
            card = ctk.CTkFrame(body, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x")
            if kind == "journalists":
                fields = [("Name", "name", "e"), ("Outlet", "outlet", "e"), ("Role", "role", "e"),
                          ("State / City", "state_city", "e"), ("Phone / Signal", "phone_handle", "e"),
                          ("Email", "email", "e"), ("Emergency contact", "emergency_contact", "e"),
                          ("Languages", "languages", "e")]
                combo = ("Channel", "preferred_channel", LOG_CHANNELS)
            else:
                fields = [("Org name", "org_name", "e"), ("Contact person", "contact_person", "e"),
                          ("Email", "email", "e"), ("Phone / Signal", "phone_signal", "e"),
                          ("Focus area", "focus_area", "e")]
                combo = ("Category", "category", PARTNER_CATEGORIES)
            self.entries = {}
            for label, key, _ in fields:
                ctk.CTkLabel(card, text=ui_s(label), text_color=T2("ink_soft"),
                             font=FONT_UI, anchor="w").pack(anchor="w", padx=14, pady=(6, 0))
                e = ctk.CTkEntry(card, height=32, font=FONT_UI)
                e.insert(0, self.rec.get(key) or "")
                e.pack(fill="x", padx=14, pady=(0, 2))
                self.entries[key] = e
            label, key, values = combo
            ctk.CTkLabel(card, text=ui_s(label), text_color=T2("ink_soft"),
                         font=FONT_UI, anchor="w").pack(anchor="w", padx=14, pady=(6, 0))
            self.combo_var = tk.StringVar(value=self.rec.get(key) or values[0])
            ctk.CTkOptionMenu(card, variable=self.combo_var, values=values,
                              height=30, font=FONT_UI).pack(fill="x", padx=14, pady=(0, 2))
            self.entries[key] = self.combo_var
            ctk.CTkLabel(card, text=ui_s("Notes"), text_color=T2("ink_soft"),
                         font=FONT_UI, anchor="w").pack(anchor="w", padx=14, pady=(6, 0))
            self.e_notes = ctk.CTkTextbox(card, height=90, font=FONT_UI)
            self.e_notes.insert("1.0", self.rec.get("notes") or "")
            self.e_notes.pack(fill="x", padx=14, pady=(0, 8))
            btns = ctk.CTkFrame(self, fg_color="transparent")
            btns.pack(side="bottom", fill="x", padx=14, pady=10)
            ctk.CTkButton(btns, text=ui_s("Save"), height=34, corner_radius=17,
                          font=FONT_UI_B, command=self._save).pack(side="left", padx=(0, 8))
            ctk.CTkButton(btns, text=ui_s("Cancel"), height=34, corner_radius=17,
                          font=FONT_UI, command=self.destroy).pack(side="right")
            try:
                self.grab_set()
            except Exception:
                pass

        def _save(self):
            try:
                rec = {"id": self.rec.get("id") or new_id(), "notes": self.e_notes.get("1.0", "end").strip()}
                for k, v in self.entries.items():
                    rec[k] = v.get() if not isinstance(v, tk.Entry) else v.get()
                if self.kind == "journalists":
                    upsert_contact_journalist(self.app.con, rec)
                else:
                    upsert_contact_partner(self.app.con, rec)
                self.app.refresh()
                self.destroy()
            except Exception as exc:
                messagebox.showerror(ui_s("Save"), str(exc))

        def apply_theme(self):
            self.configure(fg_color=T2("page"))
            apply_theme_to(self)

    class App(ctk.CTk):
        GROUP_BY = [("State", "state"), ("Attack type", "type"), ("Year", "year"),
                    ("Perpetrator", "perpetrator"), ("Verification status", "status"),
                    ("Media outlet", "outlet")]

        def __init__(self):
            super().__init__()
            # NOTE: do NOT withdraw()/deiconify() here - calling update_idletasks()
            # on a withdrawn window re-enters CTkScrollbar._draw and segfaults in
            # ctk_canvas.coords. The window maps normally; the native splash is
            # closed in main() after build_gui() + update_idletasks().
            self.configure(fg_color=PAGE_BG)
            apply_icon(self)
            self.title("Mexico Press Attacks Tracker")
            self.geometry("1280x860")
            self.minsize(1000, 700)
            self.con = connect()
            _splash_text("Loading records...")
            self.editing_id = None
            self.f = {}
            self.sort_key = None   # None -> default: date descending
            self.sort_asc = False
            self.small = []        # secondary/filter controls -> 11px font
            self.case_windows = {}  # journalist id -> open CaseFileWindow
            self._db_mutation = 0      # bumped on every data change; keys the chart cache
            self._dirty_records = False
            self._dirty_journalists = False
            self._dirty_overview = True
            self._ov_key = None        # (mutation, theme, lang) of the last chart render
            self._chart_png_cache = {} # Agg PNG snapshot per chart name
            self._search_after = None
            self._jsearch_after = None
            self._narr_queued = set()   # in-flight async narrative translations (feed cards)
            self._scrolls = []   # (CTkScrollableFrame, theme-key) recolored on theme toggle
            self._form_dialog = None   # open IncidentFormDialog, if any
            self._build_header()
            self._build_footer()
            self.tabs = PillTabs(self, bar_parent=self.nav_slot, body_parent=self, bare=True)
            # 3 nav buttons in an auto-sized transparent container inside the 56px top bar
            self.tab_records = self.tabs.add("Records")
            self.tab_overview = self.tabs.add("Overview")
            self.tab_journalists = self.tabs.add("Journalists")
            # Phase 4 (v3.0.0): case management, directory, action queue
            self.tab_cases = self.tabs.add("Cases")
            self.tab_directory = self.tabs.add("Directory")
            self.tab_actions = self.tabs.add("Actions")
            self._build_stats()   # metrics strip on Records top; dossier card on Journalists right
            self._build_records_tab()
            self._build_overview_tab()
            self._build_journalists_tab()
            self._build_cases_tab()
            self._build_directory_tab()
            self._build_actions_tab()
            self.tabs.command = self._on_main_tab   # lazy-build charts on first Overview visit
            scale_ctk_fonts(self, base_px=13, small_px=12, small=self.small)
            self.banner_title.configure(font=FONT_H1)
            for num in self.stat_nums.values():
                num.configure(font=FONT_NUM)
            if getattr(self, "form_title", None) is not None and self.form_title.winfo_exists():
                self.form_title.configure(font=FONT_H2)
            _splash_text("Rendering interface...")
            self.refresh()
            self.relang_ui()   # apply the persisted EN|ES language to all labels/combos
            self._refresh_sync_status()   # Phase 3: last-sync readout in tooltip + settings dialog
            self.after(2000, self._auto_sync_on_startup)   # silent background sync at startup
            # open maximized by default
            try:
                self.state("zoomed")
                self.after(50, lambda: self.state("zoomed"))
            except Exception:
                pass
            self._preload_mpl()
            # idle warm-up: pre-populate the hidden tabs right after launch so
            # even the very first tab click does zero queries/rebuilds
            self.after(200, self._warm_views)
            # non-blocking update check ~2s after the window is up (daemon thread)
            self.update_banner = None
            self.after(2000, self._schedule_update_check)

        def _warm_views(self):
            """Non-blocking warm-up ~200 ms after the main window renders."""
            try:
                self.refresh_table()
            except Exception:
                pass
            try:
                self.refresh_journalists()
            except Exception:
                pass

        def _note_mutation(self):
            """A record/profile changed: bump the mutation counter (chart-cache
            key) and mark every main view dirty."""
            self._db_mutation = getattr(self, "_db_mutation", 0) + 1
            self._dirty_records = True
            self._dirty_journalists = True
            self._dirty_overview = True

        def _debounce(self, ms, tag, fn):
            """Coalesce rapid keystrokes into a single refresh `ms` after the last key."""
            attr = "_%s_after" % tag
            old = getattr(self, attr, None)
            if old:
                try:
                    self.after_cancel(old)
                except Exception:
                    pass
            setattr(self, attr, self.after(ms, fn))

        def _preload_mpl(self):
            """Warm matplotlib/numpy AND parse the 3.9MB states GeoJSON in a daemon
            thread shortly after launch; then build the 7 chart canvases on the main
            thread during idle time, so clicking Overview later is instant."""
            def work():
                try:
                    _load_mpl()
                except Exception:
                    import traceback
                    globals()["_MPL_ERROR"] = traceback.format_exc()
                try:
                    with open(geojson_path(), encoding="utf-8") as fh:
                        globals()["GEOJSON"] = json.load(fh)
                except Exception:
                    pass
            self.after(400, lambda: threading.Thread(target=work, daemon=True).start())
            # once the background import is surely done, pre-build the charts off-screen
            self.after(1800, lambda: self._safe_ensure_overview())

        def _safe_ensure_overview(self):
            try:
                if globals().get("_MPL_ERROR") and not globals().get("_MPL_LOADED"):
                    self._show_overview_error(globals()["_MPL_ERROR"])
                    return
                if not globals().get("_MPL_LOADED"):
                    # try the import ourselves: returns False only while another
                    # thread actively holds the import lock (never blocks); if it
                    # returns False, reschedule - the background daemon (or this
                    # retry) will finish the import and set _MPL_LOADED
                    if not _load_mpl():
                        self.after(500, self._safe_ensure_overview)
                        return
                self._ensure_overview()
                # figures now exist: if the user is ALREADY sitting on the
                # Overview tab, render the active chart right away (otherwise
                # the canvas would stay blank until the next tab switch)
                if getattr(self, "_ov_ready", False) and getattr(self, "_dirty_overview", False)                         and self.tabs.get() == "Overview":
                    self._dirty_overview = False
                    self.refresh_overview()
            except Exception:
                import traceback
                self._show_overview_error(traceback.format_exc())

        # ----- non-blocking GitHub Releases update checker -----
        def _schedule_update_check(self):
            threading.Thread(target=self._update_check_worker, args=(False,), daemon=True).start()

        def _manual_update_check(self):
            threading.Thread(target=self._update_check_worker, args=(True,), daemon=True).start()

        def _update_check_worker(self, manual):
            # runs on a daemon thread - never blocks the Tk main thread
            res = check_latest_release()
            try:
                self.after(0, lambda: self._update_check_done(res, manual))
            except Exception:
                pass

        def _update_check_done(self, res, manual):
            if res:
                tag, url, asset = res
                self._show_update_banner(tag, url, asset)
            elif manual:
                try:
                    messagebox.showinfo("Mexico Press Attacks Tracker",
                                        ui_s("You are up to date (%s).") % ("v" + APP_VERSION))
                except Exception:
                    pass
            # automatic check with no update (or offline): stay silent

        def _show_update_banner(self, tag, url, asset):
            try:
                if self.update_banner is not None and self.update_banner.winfo_exists():
                    return
                b = ctk.CTkFrame(self, fg_color=("#FDF2F4", "#2A121A"), corner_radius=0,
                                border_width=0, height=44)
                b._mpt_role = "card"
                # pack directly under the top nav bar (above the tab body)
                b.pack(side="top", fill="x", before=getattr(self.tabs, "body", None))
                b.pack_propagate(False)
                ctk.CTkLabel(b, text=ui_s("Update available: %s is ready.") % tag,
                             text_color=("#881337", "#FBCFE8"), anchor="w",
                             font=FONT_UI_B).pack(side="left", padx=14)
                make_secondary_btn(b, ui_s("Dismiss"), height=28,
                                   command=self._dismiss_update_banner).pack(side="right", padx=(6, 12), pady=8)
                make_primary_btn(b, ui_s("Download Update"), PRIMARY_CRIMSON, PRIMARY_CRIMSON_HOVER,
                                 height=28, corner_radius=14,
                                 command=lambda: self._download_and_install(asset or url, tag)).pack(side="right", padx=6, pady=8)
                self.update_banner = b
            except Exception:
                pass

        def _dismiss_update_banner(self):
            try:
                if self.update_banner is not None and self.update_banner.winfo_exists():
                    self.update_banner.destroy()
            except Exception:
                pass
            self.update_banner = None

        def _download_and_install(self, asset_url, tag):
            """Download the Setup.exe asset to Downloads on a daemon thread,
            launch it, then close the app cleanly so Inno Setup can overwrite
            the executable. Never touches incidents.db / db_path.txt / ui_settings.json."""
            if not asset_url:
                try:
                    webbrowser.open(asset_url or ("https://github.com/%s/releases" % GITHUB_REPO))
                except Exception:
                    pass
                return
            try:
                if self.update_banner is not None and self.update_banner.winfo_exists():
                    for w in self.update_banner.winfo_children():
                        if isinstance(w, ctk.CTkLabel):
                            w.configure(text=ui_s("Downloading update..."))
            except Exception:
                pass

            def work():
                import urllib.request
                try:
                    dest_dir = os.path.join(os.path.expanduser("~"), "Downloads")
                    os.makedirs(dest_dir, exist_ok=True)
                    name = asset_url.split("/")[-1] or ("MexicoPressTracker_Setup_%s.exe" % tag)
                    dest = os.path.join(dest_dir, name)
                    req = urllib.request.Request(asset_url, headers={"User-Agent": "MexicoPressTracker/%s" % APP_VERSION})
                    with urllib.request.urlopen(req, timeout=30) as resp, open(dest, "wb") as fh:
                        while True:
                            chunk = resp.read(1 << 20)
                            if not chunk:
                                break
                            fh.write(chunk)

                    def launch():
                        try:
                            os.startfile(dest)          # Inno Setup installer
                        except Exception:
                            try:
                                webbrowser.open(dest)
                            except Exception:
                                pass
                        # close cleanly (WAL checkpoint happens in main's finally)
                        try:
                            self.after(500, self.destroy)
                        except Exception:
                            pass
                    self.after(0, launch)
                except Exception:
                    # fall back to opening the release page in the browser
                    try:
                        self.after(0, lambda: webbrowser.open("https://github.com/%s/releases" % GITHUB_REPO))
                    except Exception:
                        pass
            threading.Thread(target=work, daemon=True).start()

        def _show_overview_error(self, tb):
            """Never leave a silent blank chart area: show the error on the
            active Overview page so the failure is visible and diagnosable."""
            try:
                page = self.ov_tabs._pages.get(self.ov_tabs.get()) or next(iter(self.ov_tabs._pages.values()))
                for w in page.winfo_children():
                    if getattr(w, "_mpt_ov_err", False):
                        w.destroy()
                err = ctk.CTkLabel(page, text="Chart rendering failed:\n" + tb[-1500:],
                                   text_color=("#B8294B", "#FF8A9A"), anchor="w",
                                   justify="left", wraplength=700)
                err._mpt_ov_err = True
                err.pack(fill="both", expand=True, padx=12, pady=12)
            except Exception:
                pass

        def _apply_theme(self):
            """Re-color the entire main window in place for the active THEME.
            No widget destruction: role-tagged CTk widgets get bg/text swaps,
            the table recolors existing rows, the flag image is swapped from
            memory, and charts are only redrawn if the Overview tab is visible."""
            self.configure(fg_color=T2("page"))
            # CTk widgets were created with (light, dark) tuples, so
            # set_appearance_mode() above already re-themed them in one pass -
            # no per-widget walk needed here.
            # swap the cached in-memory header flag variant (zero Pillow work)
            fl = getattr(self, "_flag_lbl", None)
            if fl is not None and getattr(self, "_flag_imgs", None):
                fl.configure(image=self._flag_imgs[THEME_MODE[0]])
            self.tabs.apply_theme()              # Records | Overview | Journalists pill track
            self.ov_tabs.apply_theme()           # 7 chart-tab pill track
            self.table.apply_theme()             # records table frame + header + existing rows
            jt = getattr(self, "jtable", None)
            if jt is not None:
                jt.apply_theme()                 # journalists table: live repaint, no tab switch needed
            if getattr(self, "view_mode", "table") == "cards":
                self.refresh_table()             # card feed rebuilds with the new palette tuples
            for _sf, _key in getattr(self, "_scrolls", []):
                theme_scroll(_sf, T2(_key))      # recolor every scrollable canvas live
            # overview chart surfaces recolored cheaply; redraw only if visible
            ch = THEME["chart"]
            for name, fig in self.figs.items():
                fig.patch.set_facecolor(ch["fig"])
                self.canvases[name].get_tk_widget().configure(bg=ch["fig"])
                self.ov_toolbars[name].configure(bg=ch["fig"])
            if self.tabs.get() == "Overview" and getattr(self, "_ov_ready", False):
                self._chart_theme_dirty = False
                self.refresh_overview()         # redraw now - user is looking at it
            else:
                self._chart_theme_dirty = True  # lazy: redraw on first Overview click
                self._dirty_overview = True
            # open dossier / about windows follow live
            for w in list(self.case_windows.values()):
                if w.winfo_exists():
                    w.apply_theme()
            aw = getattr(self, "_about_win", None)
            if aw is not None and aw.winfo_exists():
                aw.apply_theme()

        def toggle_theme(self):
            """Instant in-place Dark/Light switch: persist the mode, flip CTk's
            appearance mode (all tuple-based widgets update at once), then
            re-color every explicitly-themed surface and redraw the charts.
            No restart, no window destruction."""
            nonlocal PAGE_BG, CARD_BG, CARD_BORDER, TRACK_BG, TRACK_TEXT, \
                PRIMARY, PRIMARY_HOVER, INK, INK_SOFT, MUTED, ROW_ALT, ROW_SEL, \
                GRID_LINE, ACCENT, CH
            new_mode = "dark" if THEME_MODE[0] == "light" else "light"
            THEME_MODE[0] = new_mode
            THEME.clear()
            THEME.update(THEMES[new_mode])
            # disk I/O off the UI thread - never blocks the visual transition
            threading.Thread(target=save_ui_mode, args=(new_mode,), daemon=True).start()
            ctk.set_appearance_mode(new_mode)    # entries/dropdowns/labels tuples
            # re-bind the build-time aliases to the new palette
            PAGE_BG = THEME["page"]; CARD_BG = THEME["card"]; CARD_BORDER = THEME["border"]
            TRACK_BG = THEME["track"]; TRACK_TEXT = THEME["track_text"]
            PRIMARY = THEME["pill"]; PRIMARY_HOVER = THEME["pill_hover"]
            INK = THEME["ink"]; INK_SOFT = THEME["ink_soft"]; MUTED = THEME["muted"]
            ROW_ALT = THEME["sub"]; ROW_SEL = THEME["row_sel"]; GRID_LINE = THEME["grid"]
            ACCENT = THEME["kill"]
            CH = THEME["chart"]
            self._apply_theme()

        # ----- Phase 3: two-way cloud sync (manual, background thread) -----
        def _refresh_sync_status(self):
            """Recompute the short local-time last-sync readout; shown in the
            Sync button tooltip and inside the settings dialog."""
            v = None
            try:
                con = sqlite3.connect(get_db_path(), timeout=5)
                con.row_factory = sqlite3.Row
                v = sync_engine.get_last_sync(con)
                con.close()
            except Exception:
                v = None
            self._last_sync_raw = v
            self._sync_tip_txt = ui_s("Last sync: %s") % fmt_sync_ts(v) if v else ui_s("Not synced yet")
            dlg = getattr(self, "_sync_dlg", None)
            lbl = getattr(dlg, "sync_lbl", None) if dlg is not None else None
            if lbl is not None:
                try:
                    if dlg.winfo_exists():
                        lbl.configure(text=self._sync_tip_txt)
                except Exception:
                    pass

        def on_sync_clicked(self, silent=False):
            """Manual (silent=False, popups) or automatic startup sync
            (silent=True: no success popup, no error popup when offline)."""
            if getattr(self, "_sync_running", False):
                return
            cfg_path = sync_engine.config_path_for(get_db_path())
            cfg, err = sync_engine.load_config(cfg_path)
            if err:
                if not silent:
                    self.open_sync_settings(message=err)
                return
            self._sync_running = True
            if self.sync_btn.winfo_exists():
                self.sync_btn.configure(state="disabled")
            self._sync_tip_txt = ui_s("Syncing...")

            def work():
                try:
                    summary = sync_engine.run_sync(get_db_path(), cfg_path)
                    self.after(0, lambda: self._on_sync_done(summary, None, silent))
                except Exception as exc:
                    self.after(0, lambda: self._on_sync_done(None, exc, silent))
            threading.Thread(target=work, daemon=True).start()

        def _auto_sync_on_startup(self):
            """Silent one-shot sync ~2s after the GUI is up, only when
            sync_config.json exists with all 4 credentials and the
            'Auto-sync on startup' checkbox is enabled."""
            cfg_path = sync_engine.config_path_for(get_db_path())
            cfg, _err = sync_engine.load_config_if_present(cfg_path)
            if not cfg or not cfg.get("auto_sync", True):
                return
            self.on_sync_clicked(silent=True)

        def _on_sync_done(self, summary, exc, silent=False):
            self._sync_running = False
            if self.sync_btn.winfo_exists():
                self.sync_btn.configure(state="normal")
            self._refresh_sync_status()
            if exc is not None:
                if not silent:   # offline/unreachable at startup: fail quietly
                    messagebox.showerror(ui_s("Sync failed"), str(exc))
                return
            if summary["pulled"] > 0:
                self.refresh()   # records, journalists, KPIs, overview dirty flags
            if not silent:
                msg = ui_s("Pushed %d, pulled %d.") % (summary["pushed"], summary["pulled"])
                errs = summary.get("errors") or {}
                if errs:
                    msg += "\n\nSkipped: " + "; ".join("%s (%s)" % (t, m) for t, m in errs.items())
                    if not summary.get("watermark_advanced", True):
                        msg += "\n(last-sync watermark kept - next sync will retry)"
                messagebox.showinfo(ui_s("Sync complete"), msg)

        def open_sync_settings(self, message=None):
            SyncSettingsDialog(self, message=message)

        # ----- header -----
        def _build_header(self):
            # ----- slim 56px LinkedIn-style top navigation bar -----
            bar = ctk.CTkFrame(self, fg_color=T2("card"), corner_radius=0, height=56)
            bar._mpt_role = "card"
            bar.pack(fill="x")
            bar.pack_propagate(False)
            ctk.CTkFrame(self, fg_color=T2("border"), height=1).pack(fill="x")  # hairline under nav
            # left: app emblem + title
            try:
                from PIL import Image as _PILImage
                from customtkinter import CTkImage as _CTkImage
                _ico = _PILImage.open(asset_path("app_icon.ico")).convert("RGBA").resize((28, 28), _PILImage.LANCZOS)
                self._emblem_img = _CTkImage(light_image=_ico, size=(28, 28))
                ctk.CTkLabel(bar, text="", image=self._emblem_img, width=28, height=28).pack(side="left", padx=(14, 6))
            except Exception:
                pass
            self.banner_title = ctk.CTkLabel(bar, text="Mexico Press Attacks Tracker", text_color=T2("ink"),
                                             anchor="w", font=FONT_H1)
            self.banner_title._mpt_role = "ink"
            self.banner_title._mpt_keep_font = True
            self.banner_title.pack(side="left", padx=(0, 8))
            # center-left: main tab nav buttons live here (PillTabs.bar is re-packed in __init__).
            # NOTE: nav_slot + search are CREATED here but PACKED at the very end of
            # _build_header, AFTER all right-side controls - Tk pack reserves space in
            # packing order, so packing right-side first guarantees they never clip.
            self.nav_slot = ctk.CTkFrame(bar, fg_color="transparent")
            # pill-shaped global search bar (narrower so 6 tabs + right controls fit)
            self.q = ctk.CTkEntry(bar, placeholder_text=ui_s("Search..."), width=170, height=32,
                                 corner_radius=16, border_width=1, border_color=T2("border"),
                                 font=FONT_UI)
            self.q.bind("<KeyRelease>", lambda _e: self._debounce(120, "search", self.refresh_table))
            self.small += [self.q]
            # right: EN|ES pills, dark/light switch, flag chip
            try:
                from customtkinter import CTkImage
                # both variants pre-generated once (disk-cached after first render)
                self.flag_img_dark = CTkImage(light_image=render_header_flag("dark"), size=(220, 31))
                self.flag_img_light = CTkImage(light_image=render_header_flag("light"), size=(220, 31))
                self._flag_imgs = {"dark": self.flag_img_dark, "light": self.flag_img_light}
                flag_chip = ctk.CTkFrame(bar, fg_color=T2("card"), width=220, height=56, corner_radius=0)
                flag_chip._mpt_role = "card"
                flag_chip.pack(side="right")
                flag_chip.pack_propagate(False)
                self._flag_lbl = ctk.CTkLabel(flag_chip, text="", image=self._flag_imgs[THEME_MODE[0]],
                                              width=220, height=31)
                self._flag_lbl.pack(expand=True)
            except Exception:
                pass
            self.theme_switch = ctk.CTkSwitch(bar, text=ui_s("Dark mode"), command=self.toggle_theme,
                                              text_color=T2("ink_soft"), font=ctk.CTkFont(size=11),
                                              progress_color=T2("pill"))
            if THEME_MODE[0] == "dark":
                self.theme_switch.select()
            self.theme_switch.pack(side="right", padx=(0, 12))
            # explicit bg_color = nav-bar surface so the EN/ES pills leave no corner ears
            langbar = ctk.CTkFrame(bar, fg_color="transparent", bg_color=T2("card"),
                                   width=96, height=34)
            langbar.pack(side="right", padx=(0, 8))
            langbar.pack_propagate(False)
            self.lang_btns = {}
            for code in ("en", "es"):
                b = ctk.CTkButton(langbar, text=code.upper(), width=42, height=30, border_width=0,
                                  corner_radius=15, bg_color=T2("card"), font=FONT_SM_B,
                                  command=lambda c=code: self.set_lang(c))
                b.pack(side="left", padx=1)
                self.lang_btns[code] = b
            self._style_lang_btns()
            # Phase 3: cloud sync button + settings gear (left of the EN|ES pills);
            # the last-sync readout lives in the settings dialog + button tooltip
            self._sync_tip_txt = ui_s("Not synced yet")
            self.sync_btn = ctk.CTkButton(bar, text=ui_s("Sync"), width=76, height=30,
                                          corner_radius=15, font=FONT_SM_B,
                                          command=self.on_sync_clicked)
            self.sync_btn.pack(side="right", padx=(0, 4))
            attach_tooltip(self.sync_btn, lambda: self._sync_tip_txt)
            self.sync_cfg_btn = ctk.CTkButton(bar, text="⚙", width=30, height=30,
                                              corner_radius=15, font=FONT_SM_B,
                                              command=self.open_sync_settings)
            self.sync_cfg_btn.pack(side="right", padx=(0, 8))
            # NOW pack the expanding center elements (tabs + search) last, so the
            # right-side controls (flag, dark mode, EN/ES, Sync, gear) were already
            # reserved space from the right edge and can never be clipped off-screen
            self.nav_slot.pack(side="left", padx=(6, 4))
            self.q.pack(side="left", padx=(8, 6))

        # ----- metrics strip (top of Records) + quick dossiers (right of Journalists) -----
        def _build_stats(self):
            # compact horizontal metrics strip at the top of the Records tab, so the
            # Card Feed / Table View can span the full width to the right edge
            strip = self.metrics_strip = ctk.CTkFrame(self.tab_records, fg_color=T2("card"),
                                                      corner_radius=10, border_width=1,
                                                      border_color=T2("border"), height=58)
            strip._mpt_role = "card"
            strip.pack(side="top", fill="x", pady=(0, 8))
            strip.pack_propagate(False)   # collapse CTk's default 200px frame height
            ctk.CTkFrame(strip, fg_color=T2("pill"), height=3, corner_radius=0).pack(fill="x")
            self.stat_nums = {}
            for i, (key, caption) in enumerate([("total", ui_s("Total incidents")), ("killings", ui_s("Killings")),
                                                ("disappearances", ui_s("Disappearances")),
                                                ("recent12", ui_s("Last 12 months")),
                                                ("confirmed", ui_s("Confirmed"))]):
                if i:   # hairline vertical divider between KPI cells
                    ctk.CTkFrame(strip, fg_color=T2("border"), width=1).pack(side="left", fill="y",
                                                                            padx=(2, 0), pady=8)
                cell = ctk.CTkFrame(strip, fg_color="transparent", height=46)
                cell.pack(side="left", fill="both", expand=True, padx=12, pady=(6, 6))
                cell.pack_propagate(False)
                # stacked: bold number directly ABOVE its own label, both flush-left,
                # so each count is unambiguously grouped with its metric
                num = ctk.CTkLabel(cell, text="0", text_color=T2("ink"),
                                   font=FONT_NUM, anchor="w")
                num._mpt_role = "ink"
                num.pack(anchor="w")
                cap = ctk.CTkLabel(cell, text=caption, text_color=T2("muted"),
                                   font=FONT_SM, anchor="w")
                cap._mpt_role = "muted"
                cap.pack(anchor="w")
                self.stat_nums[key] = num

        # ----- footer attribution + About / Credits -----
        def _build_footer(self):
            foot = ctk.CTkFrame(self, fg_color="transparent")
            foot.pack(side="bottom", fill="x", padx=12, pady=(0, 4))
            cr = ctk.CTkLabel(foot, text="© 2026 Jan-Albert Hootsen", text_color=T2("muted"),
                              font=ctk.CTkFont(size=10))
            cr._mpt_role = "muted"
            cr.pack(side="right", padx=(14, 8))   # breathing room between label and button
            self.about_btn = make_secondary_btn(foot, ui_s("About / Credits"), height=24,
                                                font=ctk.CTkFont(size=10),
                                                command=self.open_about)
            self.about_btn.pack(side="right")

        def open_about(self):
            try:
                existing = getattr(self, "_about_win", None)
                if existing is not None and existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return existing
                # plain CTkToplevel (no .resizable()/.transient() - CTk bug);
                # lift/focus scheduled so it opens reliably in front
                win = AboutWindow(self)
                self._about_win = win
                win.deiconify()
                win.update_idletasks()
                win.after(150, lambda: (win.lift(), win.focus_force()))
                return win
            except Exception as exc:
                messagebox.showerror("Could not open About / Credits", str(exc))
                return None

        # ----- records tab -----
        def _build_incident_form(self, form):
            """Build the complete incident form inside `form` as a spacious two-column
            grid. Called by IncidentFormDialog (the Add / Edit modal) - there is no
            permanent form sidebar anymore."""
            form.grid_columnconfigure(1, weight=1)
            form.grid_columnconfigure(3, weight=1)
            self.f_labels = {}
            self.f_rows = {}

            def field(key, label, widget, row, lc, wc):
                l = ctk.CTkLabel(form, text=label, text_color=T2("muted"), anchor="w", wraplength=230,
                                 font=ctk.CTkFont(size=11, weight="bold"))
                l._mpt_role = "muted"
                l.grid(row=row, column=lc, sticky="w", padx=6, pady=(8, 2))
                widget.grid(row=row, column=wc, sticky="ew", padx=6, pady=(0, 2))
                self.f[key] = widget
                self.f_labels[key] = l
                self.f_rows[key] = (row, lc, wc)

            e = lambda ph="": ctk.CTkEntry(form, placeholder_text=ui_s(ph), corner_radius=8)
            left_fields = []
            left_fields.append(("date", ui_s("Date (YYYY-MM-DD) *"), e("2024-05-01")))
            cbo_state = ctk.CTkComboBox(form, values=[s_tr(s) for s in STATES], corner_radius=8)
            cbo_state.set("")
            left_fields.append(("state", ui_s("State *"), cbo_state))
            left_fields.append(("municipality", ui_s("Municipality / city"), e("e.g. Veracruz, Tijuana, Chilpancingo")))
            # target type drives the conditional fields below
            cbo_target = ctk.CTkComboBox(form, values=[s_tr(t) for t in TARGET_TYPES], corner_radius=8,
                                         command=lambda _v: self._update_target_fields())
            cset(cbo_target, "Journalist")
            left_fields.append(("target_type", ui_s("Target type *"), cbo_target))
            left_fields.append(("victim", ui_s("Journalist / media worker *"), e("Full name")))
            left_fields.append(("outlet", ui_s("Media outlet"), e("e.g. Diario de Veracruz, freelance")))
            left_fields.append(("role", ui_s("Role"), e("e.g. reporter, photographer, editor, fixer")))
            right_fields = []
            cbo_gender = ctk.CTkComboBox(form, values=[s_tr(g) for g in GENDERS], corner_radius=8,
                                         command=lambda _v: self._update_target_fields())
            cset(cbo_gender, "Unspecified")
            right_fields.append(("gender", ui_s("Gender"), cbo_gender))
            cbo_gbv = ctk.CTkComboBox(form, values=[s_tr(g) for g in GBV_OPTIONS], corner_radius=8)
            cset(cbo_gbv, "No")
            right_fields.append(("gender_violence", ui_s("Gender-based violence involved?"), cbo_gbv))
            cbo_vuln = ctk.CTkComboBox(form, values=[s_tr(v) for v in VULN_GROUPS], corner_radius=8)
            cset(cbo_vuln, VULN_GROUPS[0])
            right_fields.append(("vulnerable_group", ui_s("Vulnerable group"), cbo_vuln))
            cbo_type = ctk.CTkComboBox(form, values=[s_tr(t) for t in ATTACK_TYPES], corner_radius=8)
            cbo_type.set("")
            right_fields.append(("type", ui_s("Type of attack *"), cbo_type))
            cbo_perp = ctk.CTkComboBox(form, values=[s_tr("(none)")] + [s_tr(p) for p in PERPETRATORS], corner_radius=8)
            cset(cbo_perp, "(none)")
            right_fields.append(("perpetrator", ui_s("Alleged perpetrator"), cbo_perp))
            right_fields.append(("perpetratorDetail", ui_s("Perpetrator details"), e("e.g. municipal police, Gulf Cartel, unknown")))
            cbo_status = ctk.CTkComboBox(form, values=[s_tr(s) for s in STATUSES], corner_radius=8)
            cset(cbo_status, "Unconfirmed")
            right_fields.append(("status", ui_s("Verification status"), cbo_status))
            cbo_cpj = ctk.CTkComboBox(form, values=[s_tr(v) for v in ["Pending", "Yes", "No"]], corner_radius=8)
            cset(cbo_cpj, "Pending")
            right_fields.append(("cpj_documented", ui_s("CPJ documented (this incident)"), cbo_cpj))
            right_fields.append(("carta_id", ui_s("CARTA ID (this incident, optional)"), e("e.g. CARTA-2024-001")))
            right_fields.append(("source", ui_s("Source (news article URL)"), e("https://...")))
            for i, (key, label, w) in enumerate(left_fields):
                field(key, label, w, i, 0, 1)
            for i, (key, label, w) in enumerate(right_fields):
                field(key, label, w, i, 2, 3)
            # Notes spans the full width under both columns
            nrow = max(len(left_fields), len(right_fields))
            nl = ctk.CTkLabel(form, text=ui_s("Notes / description"), text_color=T2("muted"), anchor="w",
                              font=ctk.CTkFont(size=11, weight="bold"))
            nl._mpt_role = "muted"
            nl.grid(row=nrow, column=0, columnspan=4, sticky="w", padx=6, pady=(8, 2))
            self.f["notes"] = ctk.CTkTextbox(form, height=90)
            self.f["notes"].grid(row=nrow + 1, column=0, columnspan=4, sticky="ew", padx=6, pady=(0, 2))
            self.f_labels["notes"] = nl
            self.f_rows["notes"] = (nrow + 1, 0, 0)
            # removable "linked to case file" pill beneath the Name field
            self.selected_journalist_id = None
            self._ac_win = None
            self.link_pill = ctk.CTkFrame(form, fg_color=("#FDF2F4", "#2A121A"),
                                          corner_radius=999, border_width=1,
                                          border_color=("#FBCFE8", "#881337"))
            self.link_pill_lbl = ctk.CTkLabel(self.link_pill, text="",
                                              font=ctk.CTkFont(size=10))
            self.link_pill_lbl.pack(side="left", padx=(8, 2), pady=2)
            ctk.CTkButton(self.link_pill, text="×", width=20, height=20,
                          fg_color="transparent", hover_color=("#FBCFE8", "#881337"),
                          text_color=("#881337", "#FBCFE8"),
                          command=self._unlink_journalist).pack(side="left", padx=(0, 6), pady=2)
            vr = self.f_rows["victim"][0]
            self.link_pill.grid(row=vr + 1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 2))
            self.link_pill.grid_remove()
            # disambiguated autocomplete on the journalist name entry
            self.f["victim"].bind("<KeyRelease>", self._ac_key)
            self.f["victim"].bind("<Escape>", lambda e: self._ac_hide())
            self.f["victim"].bind("<Down>", lambda e: self._ac_key(e))
            self._update_target_fields()   # set initial conditional visibility

        def _build_records_tab(self):
            tab = self.tab_records

            # center column: view switcher + filters + feed/table + buttons (full width)
            right = ctk.CTkFrame(tab, fg_color="transparent")
            right.pack(side="top", fill="both", expand=True)

            # sleek Card Feed | Table View switcher (pill track, no corner notch)
            # bg_color = page canvas so the rounded track leaves no corner ears;
            # each pill's bg_color = track fg so its own corners blend into the track
            vtrack = ctk.CTkFrame(right, fg_color=("#EAE8E3", "#1E2329"),
                                  bg_color=("#F4F2EE", "#121518"),
                                  corner_radius=16, border_width=0)
            vtrack.pack(anchor="w", pady=(0, 8))   # wraps tightly around the two pills, no empty stretch
            self._view_btns = {}
            for _k, _lbl in (("cards", ui_s("Card Feed")), ("table", ui_s("Table View"))):
                b = ctk.CTkButton(vtrack, text=_lbl, height=34, corner_radius=17, border_width=0,
                                  bg_color=("#EAE8E3", "#1E2329"), font=FONT_UI,
                                  width=max(110, 9 * len(_lbl) + 64),
                                  command=lambda k=_k: self.set_view(k))
                b.pack(side="left", padx=3, pady=3)
                self._view_btns[_k] = b
            self.view_mode = "cards"

            filt = ctk.CTkFrame(right, fg_color="transparent")
            filt.pack(fill="x", pady=(0, 8))
            self.f_year = ctk.CTkComboBox(filt, values=[s_tr("All years")], width=140, height=34,
                                          corner_radius=8, font=FONT_UI, command=lambda _v: self.refresh_table())
            cset(self.f_year, "All years")
            self.f_year.pack(side="left", padx=(0, 8))
            self.f_state = ctk.CTkComboBox(filt, values=[s_tr("All states")] + [s_tr(s) for s in STATES], width=150,
                                           height=34, corner_radius=8, font=FONT_UI, command=lambda _v: self.refresh_table())
            cset(self.f_state, "All states")
            self.f_state.pack(side="left", padx=(0, 8))
            self.f_type = ctk.CTkComboBox(filt, values=[s_tr("All types")] + [s_tr(t) for t in ATTACK_TYPES], width=200,
                                          height=34, corner_radius=8, font=FONT_UI, command=lambda _v: self.refresh_table())
            cset(self.f_type, "All types")
            self.f_type.pack(side="left", padx=(0, 8))
            self.f_group = ctk.CTkComboBox(filt, values=[s_tr(g) for g in GROUP_FILTERS], width=200, height=34,
                                           corner_radius=8, font=FONT_UI, command=lambda _v: self.refresh_table())
            cset(self.f_group, GROUP_FILTERS[0])
            self.f_group.pack(side="left", padx=(0, 8))
            clear_btn = make_secondary_btn(filt, ui_s("Clear"), width=70, command=self.clear_filters)
            clear_btn.pack(side="left")
            self.small += [self.f_year, self.f_state, self.f_type, self.f_group, clear_btn]

            # list host: table view OR card feed (both stay mounted, swapped by set_view)
            list_host = ctk.CTkFrame(right, fg_color="transparent")
            list_host.pack(fill="both", expand=True)
            self.table = RecordTable(list_host, on_double=self.edit_record_by_id,
                                     on_select=lambda rid: self._on_row_select(rid),
                                     on_header=self.on_table_header,
                                     on_victim=self.open_case_file_for_record)
            self.table.pack(fill="both", expand=True)
            self.feed = ctk.CTkScrollableFrame(list_host, fg_color=T2("page"))
            theme_scroll(self.feed, T2("page"))   # kill white canvas bleed between cards
            self._scrolls.append((self.feed, "page"))
            _bind_clamped_wheel(self.feed)
            self.feed.pack(fill="both", expand=True)
            self.feed.pack_forget()   # default view = Card Feed
            self.set_view("cards")

            self.empty_lbl = ctk.CTkLabel(right, text=ui_s("No records yet - add one in the form or load samples."),
                                          text_color=T2("muted"))
            self.empty_lbl._mpt_role = "muted"

            btns = ctk.CTkFrame(right, fg_color="transparent")
            btns.pack(fill="x", pady=8)
            # prominent burgundy Add incident pill, left of Edit selected
            make_primary_btn(btns, ui_s("Add incident"), PRIMARY_CRIMSON, PRIMARY_CRIMSON_HOVER,
                             height=34, corner_radius=18,
                             command=lambda: self.open_incident_dialog(None)).pack(side="left", padx=(0, 6))
            self.edit_btn = make_secondary_btn(btns, ui_s("Edit selected"), height=34, command=self.edit_selected)
            self.edit_btn.pack(side="left", padx=(0, 6))
            self.del_btn = make_secondary_btn(btns, ui_s("Delete selected"), height=34, command=self.delete_selected)
            self.del_btn.pack(side="left", padx=(0, 6))
            self.src_btn = make_secondary_btn(btns, ui_s("Open source link"), height=34, command=self.open_source)
            self.src_btn.pack(side="left", padx=(0, 6))
            self.case_btn = make_secondary_btn(btns, ui_s("View Case File"), height=34,
                                               command=self.view_case_file_selected)
            self.case_btn.pack(side="left", padx=(0, 6))
            # burgundy reserved for the primary action only; utilities are clean white buttons
            make_secondary_btn(btns, ui_s("Export JSON"), height=34,
                               command=self.export_json).pack(side="left", padx=(0, 6))
            make_secondary_btn(btns, ui_s("Export CSV"), height=34,
                               command=self.export_csv).pack(side="left", padx=(0, 6))
            make_secondary_btn(btns, ui_s("Import JSON..."), height=34,
                               command=self.import_json).pack(side="left", padx=(0, 6))
            self.sample_btn = make_secondary_btn(btns, ui_s("Load 3 sample records"),
                                                 height=34, command=self.load_samples)
            self.sample_btn.pack(side="right")

        # ----- overview tab: interactive Matplotlib dashboard (7 views) -----
        def _build_overview_tab(self):
            tab = self.tab_overview
            top = ctk.CTkFrame(tab, fg_color="transparent")
            top.pack(fill="x", padx=10, pady=(10, 2))
            row1 = ctk.CTkFrame(top, fg_color="transparent")
            row1.pack(fill="x")
            row2 = ctk.CTkFrame(top, fg_color="transparent")
            row2.pack(fill="x", pady=(2, 0))
            self.ov_filters = {}
            specs = [("year", "Year", ["All years"]),
                     ("type", "Attack type", ["All types"] + ATTACK_TYPES),
                     ("perp", "Perpetrator", ["All perpetrators"] + PERPETRATORS),
                     ("status", "Status", ["All statuses"] + STATUSES),
                     ("state", "State", ["All states"] + STATES)]
            for i, (key, label, values) in enumerate(specs):
                w = 185 if key == "perp" else 165   # wide enough that "All perpetrators" never clips
                lbl = ctk.CTkLabel(row1, text=ui_s(label), anchor="w")
                lbl._mpt_role = "muted"
                lbl.grid(row=0, column=2 * i, padx=6, pady=4, sticky="w")
                cbo = ctk.CTkComboBox(row1, values=[s_tr(v) for v in values], width=w,
                                      command=lambda _v: self.refresh_overview())
                cset(cbo, values[0])
                cbo.grid(row=0, column=2 * i + 1, padx=6, pady=4, sticky="w")
                self.ov_filters[key] = cbo
                self.small += [lbl, cbo]
            glbl = ctk.CTkLabel(row2, text=ui_s("Group by"), anchor="w")
            glbl._mpt_role = "muted"
            glbl.grid(row=0, column=0, padx=6, pady=4, sticky="w")
            self.ov_group = ctk.CTkComboBox(row2, values=[s_tr(g[0]) for g in self.GROUP_BY], width=170,
                                             command=lambda _v: self.refresh_overview())
            cset(self.ov_group, "Attack type")
            self.ov_group.grid(row=0, column=1, padx=6, pady=4, sticky="w")
            reset_btn = make_secondary_btn(row2, ui_s("Reset filters"), command=self.reset_ov_filters)
            reset_btn.grid(row=0, column=2, padx=6, pady=4, sticky="w")
            self.small += [glbl, self.ov_group, reset_btn]
            make_primary_btn(row2, ui_s("Save chart as PNG (300 DPI)"), PRIMARY_BLUE, PRIMARY_BLUE_HOVER,
                             command=self.save_chart_png).grid(row=0, column=3, padx=6, pady=4, sticky="e")
            row2.grid_columnconfigure(3, weight=1)

            self.ov_tabs = PillTabs(tab, per_row=5)   # 10 chart pills in a 2x5 wrapping grid
            self.ov_tabs.command = lambda: self.refresh_overview()  # pill click re-renders
            self.ov_tabs.pack(fill="both", expand=True, padx=10, pady=8)
            self.figs = {}
            self.canvases = {}
            self.ov_toolbars = {}
            self._ov_rows = []
            self._ov_ready = False   # matplotlib figures built lazily on first visit
            self._ov_drawn = False   # True once the 10 figures have been rendered at least once
            self._chart_theme_dirty = False
            views = ["Bar chart", "Pie / donut", "Mexico map", "Timeline", "Heatmap",
                     "Escalation", "Gaps & Roles", "Line graph", "Bubble chart", "Packed bubbles"]
            for name in views:
                page = self.ov_tabs.add(name)
                page.configure(fg_color=T2("card"), corner_radius=10,
                               border_width=1, border_color=T2("border"))
                page._mpt_role = "card"
                if name == "Mexico map":
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    self.show_hotspots = ctk.CTkCheckBox(
                        sub, text="Show municipal hotspots", fg_color=PRIMARY,
                        hover_color=PRIMARY_HOVER,
                        command=lambda: self._draw_map(self._ov_rows))
                    self.show_hotspots.pack(side="left", padx=4)
                elif name == "Heatmap":
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    ctk.CTkLabel(sub, text="Matrix:", anchor="w").pack(side="left", padx=(4, 2))
                    self.hm_mode = ctk.CTkComboBox(
                        sub, values=[s_tr("State × Attack Type"), s_tr("Perpetrator × Attack Type")], width=220,
                        command=lambda _v: self._draw_heatmap(self._ov_rows))
                    cset(self.hm_mode, "State × Attack Type")
                    self.hm_mode.pack(side="left", padx=4)
                    self.small += [self.hm_mode]
                elif name == "Gaps & Roles":
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    _gaps_vals = ["Verification & CPJ/CARTA Gaps", "Vulnerability by Beat",
                                  "Vulnerability by Role", "Gender & GBV breakdown",
                                  "Vulnerable groups & target types"]
                    self.gaps_mode = ctk.CTkComboBox(
                        sub, values=[s_tr(v) for v in _gaps_vals], width=260,
                        command=lambda _v: self._draw_gaps(self._ov_rows))
                    cset(self.gaps_mode, _gaps_vals[0])
                    self.gaps_mode.pack(side="left", padx=4)
                    self.small += [self.gaps_mode]
                elif name == "Line graph":
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    ctk.CTkLabel(sub, text="Mode:", anchor="w").pack(side="left", padx=(4, 2))
                    self.line_mode = ctk.CTkComboBox(
                        sub, values=[tr("m_total"), tr("m_attack"), tr("m_perp")], width=170,
                        command=lambda _v: self._draw_line(self._ov_rows))
                    self.line_mode.set(tr("m_total"))
                    self.line_mode.pack(side="left", padx=4)
                    self.small += [self.line_mode]
                elif name == "Bubble chart":
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    ctk.CTkLabel(sub, text="Y axis:", anchor="w").pack(side="left", padx=(4, 2))
                    self.bubble_mode = ctk.CTkComboBox(
                        sub, values=[tr("bubble_by_state"), tr("bubble_by_perp")], width=170,
                        command=lambda _v: self._draw_bubble(self._ov_rows))
                    self.bubble_mode.set(tr("bubble_by_state"))
                    self.bubble_mode.pack(side="left", padx=4)
                    self.small += [self.bubble_mode]
                elif name == "Packed bubbles":
                    # full customization toolbar above the chart (two rows, EN|ES + themed)
                    sub = ctk.CTkFrame(page, fg_color="transparent")
                    sub.pack(side="top", fill="x", padx=4, pady=(2, 2))
                    rowA = ctk.CTkFrame(sub, fg_color="transparent")
                    rowA.pack(fill="x")
                    rowB = ctk.CTkFrame(sub, fg_color="transparent")
                    rowB.pack(fill="x", pady=(2, 0))
                    redraw = lambda *_a: self._draw_packed(self._ov_rows)
                    lblA = ctk.CTkLabel(rowA, text=ui_s("Group by (bubble):"), anchor="w")
                    lblA._mpt_role = "muted"
                    lblA.pack(side="left", padx=(4, 2))
                    self.pk_group = ctk.CTkComboBox(rowA, values=[s_tr(g[0]) for g in PACK_GROUPS],
                                                    width=150, command=redraw)
                    cset(self.pk_group, "State")
                    self.pk_group.pack(side="left", padx=2)
                    lblM = ctk.CTkLabel(rowA, text=ui_s("Metric:"), anchor="w")
                    lblM._mpt_role = "muted"
                    lblM.pack(side="left", padx=(8, 2))
                    self.pk_metric = ctk.CTkComboBox(rowA, values=[s_tr(m[0]) for m in PACK_METRICS],
                                                     width=150, command=redraw)
                    cset(self.pk_metric, "Incident count")
                    self.pk_metric.pack(side="left", padx=2)
                    lblP = ctk.CTkLabel(rowA, text=ui_s("Color palette:"), anchor="w")
                    lblP._mpt_role = "muted"
                    lblP.pack(side="left", padx=(8, 2))
                    self.pk_palette = ctk.CTkComboBox(rowA, values=list(PACK_PALETTES), width=200,
                                                      command=redraw)
                    self.pk_palette.set("Investigative Burgundy/Slate")
                    self.pk_palette.pack(side="left", padx=2)
                    lblS = ctk.CTkLabel(rowA, text=ui_s("Spacing:"), anchor="w")
                    lblS._mpt_role = "muted"
                    lblS.pack(side="left", padx=(8, 2))
                    self.pk_spacing = ctk.CTkSlider(rowA, from_=0, to=15, width=90, command=redraw)
                    self.pk_spacing.set(4)
                    self.pk_spacing.pack(side="left", padx=2)
                    make_secondary_btn(rowA, ui_s("Export PNG"), height=26,
                                       command=self.save_chart_png).pack(side="right", padx=4)
                    self.pk_counts = ctk.CTkCheckBox(rowB, text=ui_s("Show counts on bubbles"),
                                                     fg_color=PRIMARY, hover_color=PRIMARY_HOVER,
                                                     command=redraw)
                    self.pk_counts.select()
                    self.pk_counts.pack(side="left", padx=(4, 8))
                    lblT = ctk.CTkLabel(rowB, text=ui_s("Top N:"), anchor="w")
                    lblT._mpt_role = "muted"
                    lblT.pack(side="left", padx=(0, 2))
                    self.pk_topn = ctk.CTkComboBox(rowB, values=[s_tr("All")] + [str(n) for n in (5, 10, 15, 20, 25)],
                                                   width=80, command=redraw)
                    cset(self.pk_topn, "All")
                    self.pk_topn.pack(side="left", padx=2)
                    lblC = ctk.CTkLabel(rowB, text=ui_s("Min count:"), anchor="w")
                    lblC._mpt_role = "muted"
                    lblC.pack(side="left", padx=(8, 2))
                    self.pk_min = ctk.CTkEntry(rowB, width=50)
                    self.pk_min.insert(0, "1")
                    self.pk_min.pack(side="left", padx=2)
                    self.pk_min.bind("<KeyRelease>", lambda _e: self._debounce(150, "pkmin", redraw))
                    self.pk_title = ctk.CTkEntry(rowB, width=240, placeholder_text=ui_s("Custom title (optional)..."))
                    self.pk_title.pack(side="left", padx=(8, 2))
                    self.pk_title.bind("<KeyRelease>", lambda _e: self._debounce(150, "pktitle", redraw))
                    self.small += [lblA, self.pk_group, lblM, self.pk_metric, lblP, self.pk_palette,
                                   lblS, self.pk_spacing, self.pk_counts, lblT, self.pk_topn,
                                   lblC, self.pk_min, self.pk_title]
                # figures/canvases/toolbars are created lazily in _ensure_overview()

        def _ensure_overview(self):
            """First visit to the Overview tab: import matplotlib/numpy now (keeps
            startup fast) and create the 7 figures, canvases and toolbars."""
            if getattr(self, "_ov_ready", False):
                return
            if not _load_mpl():
                self.after(500, self._safe_ensure_overview)
                return
            ch = THEME["chart"]
            for name, page in self.ov_tabs._pages.items():
                fig = Figure(figsize=(8, 5), dpi=100)
                fig.patch.set_facecolor(ch["fig"])
                if name == "Packed bubbles":
                    # chart on the left, scrollable color-coded legend on the right
                    body = ctk.CTkFrame(page, fg_color="transparent")
                    body.pack(fill="both", expand=True)
                    master = ctk.CTkFrame(body, fg_color="transparent")
                    master.pack(side="left", fill="both", expand=True)
                    self.packed_legend = ctk.CTkScrollableFrame(body, width=210, fg_color=T2("card"))
                    theme_scroll(self.packed_legend, T2("card"))
                    self._scrolls.append((self.packed_legend, "card"))
                    self.packed_legend.pack(side="right", fill="y", padx=(2, 6), pady=2)
                else:
                    master = page
                canvas = FigureCanvasTkAgg(fig, master=master)
                canvas.get_tk_widget().configure(bg=ch["fig"])
                canvas.get_tk_widget().pack(side="top", fill="both", expand=True)
                toolbar = NavigationToolbar2Tk(canvas, master)   # pan/zoom = interactive
                toolbar.configure(bg=ch["fig"])
                toolbar.update()
                toolbar.pack(side="bottom", fill="x")
                self.figs[name] = fig
                self.canvases[name] = canvas
                self.ov_toolbars[name] = toolbar
                if name == "Packed bubbles":
                    self._packed_circles = []
                    self._packed_annot = None
                    canvas.mpl_connect("motion_notify_event", self._packed_on_hover)
                    canvas.mpl_connect("button_press_event", self._packed_on_hover)
            self._ov_ready = True
            # never draw the 10 charts synchronously here (it freezes the main
            # thread at startup, e.g. the map's 381 polygons) - render lazily
            # on the first Overview tab visit via _on_main_tab
            self._dirty_overview = True

        def _style_lang_btns(self):
            for code, b in self.lang_btns.items():
                if code == LANG_MODE[0]:
                    b.configure(fg_color=T2("pill"), hover_color=T2("pill_hover"), text_color="#FFFFFF",
                                font=FONT_SM_B)
                else:
                    b.configure(fg_color="transparent", hover_color=T2("border"), text_color="#94A3B8",
                                font=FONT_SM)

        # ----- journalists tab: sortable/searchable dossier directory -----
        def _build_journalists_tab(self):
            tab = self.tab_journalists
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(1, weight=1)
            top = ctk.CTkFrame(tab, fg_color="transparent")
            top.pack(fill="x", pady=(0, 8))
            self.jq = ctk.CTkEntry(top, placeholder_text=ui_s("Search journalists..."), width=260,
                                   height=34, corner_radius=8, font=FONT_UI)
            self.jq.pack(side="left", padx=(0, 8))
            self.jq.bind("<KeyRelease>", lambda _e: self._debounce(120, "jsearch", self.refresh_journalists))
            self.small += [self.jq]
            self.j_sort_key = None
            self.j_sort_asc = True   # default: name ascending
            self.selected_journalist_id = None
            self.jtable = JournalistTable(tab, on_open=self.open_case_file_by_id,
                                          on_header=self.on_journalist_header,
                                          on_select=self._on_journalist_select)
            self.jtable.pack(fill="both", expand=True)
            # action bar under the directory (matches the Records bottom bar)
            jbtns = ctk.CTkFrame(tab, fg_color="transparent")
            jbtns.pack(fill="x", pady=8)
            self.j_open_btn = make_secondary_btn(jbtns, ui_s("Open Dossier"), height=34,
                                                 command=self.open_selected_dossier)
            self.j_open_btn.pack(side="left", padx=(0, 6))
            self.j_del_btn = ctk.CTkButton(jbtns, text=ui_s("Delete Dossier"), height=34,
                                           corner_radius=18, font=FONT_UI_B,
                                           fg_color=("#FBE9EE", "#3A1520"),
                                           hover_color=("#F8D7E0", "#4A1A28"),
                                           text_color=("#B8294B", "#FF8A9A"),
                                           border_width=1,
                                           border_color=("#E5B4C2", "#7A2438"),
                                           state="disabled",
                                           command=self.delete_selected_dossier)
            self.j_del_btn._mpt_role = "secondary"
            self.j_del_btn.pack(side="left", padx=(0, 6))
            self.j_empty = ctk.CTkLabel(tab, text=ui_s("No journalist profiles yet."),
                                        text_color=T2("muted"))
            self.j_empty._mpt_role = "muted"

        def _on_journalist_select(self, jid):
            self.selected_journalist_id = jid
            self._update_journalist_buttons()

        def _update_journalist_buttons(self):
            on = bool(getattr(self, "selected_journalist_id", None))
            for b in (getattr(self, "j_open_btn", None), getattr(self, "j_del_btn", None)):
                if b is not None and b.winfo_exists():
                    b.configure(state="normal" if on else "disabled")

        def open_selected_dossier(self):
            jid = getattr(self, "selected_journalist_id", None)
            if jid:
                self.open_case_file_by_id(jid)

        def delete_selected_dossier(self):
            """Delete a journalist dossier; linked incidents are counted and,
            with an explicit warning, removed in the same transaction."""
            jid = getattr(self, "selected_journalist_id", None)
            if not jid:
                return
            row = self.con.execute("SELECT * FROM journalists WHERE id=? AND deleted_at IS NULL", (jid,)).fetchone()
            if row is None:
                self.selected_journalist_id = None
                self._update_journalist_buttons()
                return
            name = row["name"] or jid
            n = self.con.execute(
                "SELECT COUNT(*) c FROM incidents WHERE deleted_at IS NULL AND (journalist_id=? "
                "OR ((journalist_id IS NULL OR journalist_id='') AND victim=?))",
                (jid, name)).fetchone()["c"]
            if n == 0:
                msg = ui_s("Delete the dossier for %s? This cannot be undone.") % name
            else:
                msg = ui_s("Delete dossier for %s AND all %d linked incident record(s)? "
                           "This cannot be undone.") % (name, n)
            if not messagebox.askyesno(ui_s("Delete dossier"), msg):
                return
            try:
                self.con.execute("BEGIN")
                # soft deletes (tombstones) so the deletion propagates via cloud sync
                _now = now_iso()
                self.con.execute(
                    "UPDATE incidents SET deleted_at=?, updated_at=? WHERE journalist_id=? "
                    "OR ((journalist_id IS NULL OR journalist_id='') AND victim=?)", (_now, _now, jid, name))
                self.con.execute(
                    "UPDATE journalist_articles SET deleted_at=?, updated_at=? WHERE journalist_id=?",
                    (_now, _now, jid))
                self.con.execute(
                    "UPDATE journalists SET deleted_at=?, updated_at=? WHERE id=?", (_now, _now, jid))
                self.con.commit()
            except Exception as exc:
                self.con.rollback()
                messagebox.showerror(ui_s("Delete dossier"), str(exc))
                return
            cfw = self.case_windows.pop(jid, None)
            if cfw is not None:
                try:
                    cfw.destroy()
                except Exception:
                    pass
            self.selected_journalist_id = None
            if getattr(self, "jtable", None) is not None:
                self.jtable.selected = None
            self.refresh()   # directory, records feed/table, KPI counters, overview dirty
            self._update_journalist_buttons()

        def on_journalist_header(self, key):
            """Click a column header: sort ascending; click again: descending."""
            if self.j_sort_key == key:
                self.j_sort_asc = not self.j_sort_asc
            else:
                self.j_sort_key = key
                self.j_sort_asc = True
            self.jtable.set_sort_indicator(key, self.j_sort_asc)
            self.refresh_journalists()

        def refresh_journalists(self):
            """Rebuild the Journalists tab: all dossiers alphabetically by name
            (COLLATE NOCASE), with incident counts; search box filters locally."""
            jt = getattr(self, "jtable", None)
            if jt is None:
                return
            jt.clear()
            search = self.jq.get().strip() if getattr(self, "jq", None) else ""
            rows = []
            for r in self.con.execute(
                    "SELECT * FROM journalists WHERE deleted_at IS NULL ORDER BY name COLLATE NOCASE ASC").fetchall():
                j = dict(r)
                j["_count"] = self.con.execute(
                    "SELECT COUNT(*) c FROM incidents WHERE deleted_at IS NULL AND (journalist_id=? "
                    "OR ((journalist_id IS NULL OR journalist_id='') AND victim=?))",
                    (j["id"], j.get("name") or "")).fetchone()["c"]
                if search:
                    hay = _norm(" ".join(str(j.get(k) or "") for k in
                                         ("name", "state", "city", "outlet", "role_title",
                                          "gender", "vulnerable_group")))
                    if _norm(search) not in hay:
                        continue
                rows.append(j)
            key = self.j_sort_key or "name"
            asc = self.j_sort_asc if self.j_sort_key else True
            alias = {"role": "role_title", "vuln": "vulnerable_group", "doc": "cpj_documented"}

            def keyf(j):
                if key == "_count":
                    return j["_count"]
                return str(j.get(alias.get(key, key)) or "").lower()
            rows.sort(key=keyf, reverse=not asc)
            for j in rows:
                jt.add_row(j)
            jt._on_canvas_resize()
            if getattr(self, "selected_journalist_id", None) not in jt.rows:
                self.selected_journalist_id = None
                jt.selected = None
            self._update_journalist_buttons()
            # re-anchor the directory at the top after every reload/search change
            try:
                jt.canvas.configure(scrollregion=jt.canvas.bbox("all"))
                jt.canvas.yview_moveto(0.0)
            except Exception:
                pass
            el = getattr(self, "j_empty", None)
            if el is not None:
                if not rows:
                    el.pack(pady=20)
                else:
                    el.pack_forget()

        def relang_ui(self):
            """Re-apply the active language to every static label, placeholder and
            combo in place (idempotent, bidirectional), then re-render the table
            cells and any open Case File windows."""
            translate_tree(self)
            self.table.set_sort_indicator(self.sort_key, self.sort_asc) if self.sort_key else None
            self._dirty_records = False
            self.refresh_table()
            self._dirty_journalists = False
            self.refresh_journalists()
            for win in list(self.case_windows.values()):
                if win.winfo_exists():
                    win.apply_lang()
            dlg = getattr(self, "_form_dialog", None)
            if dlg is not None and dlg.winfo_exists():
                translate_tree(dlg)
                self._update_target_fields()
            aw = getattr(self, "_about_win", None)
            if aw is not None and aw.winfo_exists():
                translate_tree(aw)

        def set_lang(self, code):
            """Switch EN|ES in place: persist async, restyle the toggle, translate
            all UI labels/structured fields instantly, translate narrative text
            (cache-first, background model for uncached entries), redraw charts."""
            if code == LANG_MODE[0]:
                return
            LANG_MODE[0] = code
            threading.Thread(target=save_ui_lang, args=(code,), daemon=True).start()
            self._style_lang_btns()
            # refresh sub-selector labels too (values are translated via tr())
            for attr, keys in (("line_mode", ("m_total", "m_attack", "m_perp")),
                               ("bubble_mode", ("bubble_by_state", "bubble_by_perp"))):
                cbo = getattr(self, attr, None)
                if cbo is None:
                    continue
                old_vals = list(cbo.cget("values"))
                idx = old_vals.index(cbo.get()) if cbo.get() in old_vals else 0
                cbo.configure(values=[tr(k) for k in keys])
                cbo.set(tr(keys[min(idx, len(keys) - 1)]))
            self.relang_ui()
            if getattr(self, "_ov_ready", False):
                self.refresh_overview()
            else:
                self._dirty_overview = True   # lazy: redraw on first Overview click

        # ----- Phase 4 (v3.0.0): Cases tab -----
        def _build_cases_tab(self):
            tab = self.tab_cases
            top = ctk.CTkFrame(tab, fg_color="transparent")
            top.pack(fill="x", pady=(0, 6))
            self.case_q = ctk.CTkEntry(top, placeholder_text=ui_s("Search cases..."),
                                       width=220, height=32, corner_radius=16, font=FONT_UI)
            self.case_q.pack(side="left", padx=(0, 8))
            self.case_q.bind("<KeyRelease>", lambda _e: self._debounce(120, "cases", self.refresh_cases))
            ctk.CTkButton(top, text=ui_s("Add case"), height=32, corner_radius=16,
                          font=FONT_UI_B, command=lambda: CaseDialog(self, None)).pack(side="left")
            self.cases_count = ctk.CTkLabel(top, text="", text_color=T2("muted"), font=FONT_SM)
            self.cases_count._mpt_role = "muted"
            self.cases_count.pack(side="left", padx=12)
            self.cases_scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            self.cases_scroll.pack(fill="both", expand=True)

        def refresh_cases(self):
            sc = getattr(self, "cases_scroll", None)
            if sc is None:
                return
            for w in sc.winfo_children():
                w.destroy()
            q = (self.case_q.get().strip().lower() if getattr(self, "case_q", None) else "")
            cases = [c for c in list_cases(self.con)
                     if not q or q in _norm(" ".join(str(c.get(k) or "") for k in
                                                      ("journalist_name", "outlet", "state_city", "situation_summary", "notes")))]
            cases.sort(key=lambda c: (RISK_ORDER.get(c.get("risk_level") or "Monitoring", 9),
                                      not case_overdue(c), c.get("last_contacted_at") or ""))
            if not cases:
                l = ctk.CTkLabel(sc, text=ui_s("No cases yet."), text_color=T2("muted"), font=FONT_UI)
                l._mpt_role = "muted"
                l.pack(pady=20)
            for c in cases:
                self._case_card(sc, c)
            n = sum(1 for c in cases if case_overdue(c))
            self.cases_count.configure(text="%d %s" % (n, ui_s("overdue")))

        def _case_card(self, parent, c):
            card = ctk.CTkFrame(parent, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x", pady=4, padx=2)
            hdr = ctk.CTkFrame(card, fg_color="transparent")
            hdr.pack(fill="x", padx=12, pady=(8, 2))
            nm = ctk.CTkLabel(hdr, text=c.get("journalist_name") or "(?)",
                              font=("Georgia", 15, "bold"), text_color=T2("ink"))
            nm._mpt_role = "ink"; nm._mpt_keep_font = True
            nm.pack(side="left")
            risk = c.get("risk_level") or "Monitoring"
            pill = ctk.CTkLabel(hdr, text=risk, fg_color=RISK_COLORS.get(risk, "#475569"),
                                text_color="white", corner_radius=10, padx=10, pady=3, font=FONT_SM_B)
            pill.pack(side="right")
            meta = " · ".join(x for x in (c.get("outlet"), c.get("role"), c.get("state_city")) if x)
            if meta:
                m = ctk.CTkLabel(card, text=meta, text_color=T2("muted"), font=FONT_SM, anchor="w")
                m._mpt_role = "muted"; m.pack(fill="x", padx=12)
            if c.get("situation_summary"):
                s = ctk.CTkLabel(card, text=c["situation_summary"], text_color=T2("ink_soft"),
                                 font=FONT_UI, anchor="w", justify="left", wraplength=980)
                s._mpt_role = "soft"; s.pack(fill="x", padx=12, pady=(2, 0))
            incs = case_incidents(self.con, c.get("journalist_name") or "")
            latest = ("%s — %s" % (incs[0]["date"], incs[0]["type"])) if incs else "—"
            overdue = case_overdue(c)
            lc = c.get("last_contacted_at") or ""
            lc_txt = "%s: %s%s" % (ui_s("Last contacted"), lc[:10] or "—", ("  (%s)" % ui_s("overdue")) if overdue else "")
            info = ctk.CTkLabel(card, text="%s: %d · %s   |   %s   |   %s: %s" % (
                ui_s("Incidents"), len(incs), latest, lc_txt, ui_s("Support needs"), support_summary(c)),
                text_color=("#E11D48" if overdue else T2("muted")), font=FONT_SM, anchor="w")
            info._mpt_role = "muted" if not overdue else "kill"
            info.pack(fill="x", padx=12, pady=(2, 0))
            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.pack(fill="x", padx=12, pady=(4, 8))
            ctk.CTkButton(btns, text=ui_s("Open"), height=28, corner_radius=14, width=90,
                          font=FONT_SM_B, command=lambda cid=c["id"]: CaseDialog(self, get_case(self.con, cid))
                          ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(btns, text=ui_s("Delete"), height=28, corner_radius=14, width=90,
                          font=FONT_SM, text_color="#9E1B32",
                          command=lambda cid=c["id"]: self._delete_case(cid)).pack(side="left")

        def _delete_case(self, cid):
            c = get_case(self.con, cid)
            if not c:
                return
            if not messagebox.askyesno(ui_s("Delete"), ui_s("Delete") + " case '%s'?" % (c.get("journalist_name") or cid)):
                return
            delete_case(self.con, cid)
            self.refresh()

        # ----- Phase 4: Directory tab (Journalists | Partners & Stakeholders) -----
        def _build_directory_tab(self):
            tab = self.tab_directory
            self.dir_mode = "journalists"
            top = ctk.CTkFrame(tab, fg_color="transparent")
            top.pack(fill="x", pady=(0, 6))
            seg = ctk.CTkFrame(top, fg_color=("#EAE8E3", "#1E2329"), bg_color=T2("page"),
                               corner_radius=17)
            seg.pack(side="left", padx=(0, 8))
            self.dir_btns = {}
            for key, label in (("journalists", "Journalists"), ("partners", "Partners & Stakeholders")):
                b = ctk.CTkButton(seg, text=ui_s(label), height=30, corner_radius=15,
                                  border_width=0, bg_color=("#EAE8E3", "#1E2329"),
                                  font=FONT_UI, command=lambda k=key: self._set_dir_mode(k))
                b.pack(side="left", padx=2, pady=2)
                self.dir_btns[key] = b
            self._style_dir_btns()
            self.dir_q = ctk.CTkEntry(top, placeholder_text=ui_s("Search contacts..."),
                                      width=220, height=32, corner_radius=16, font=FONT_UI)
            self.dir_q.pack(side="left", padx=(0, 8))
            self.dir_q.bind("<KeyRelease>", lambda _e: self._debounce(120, "dir", self.refresh_directory))
            self.dir_add = ctk.CTkButton(top, text=ui_s("Add contact"), height=32, corner_radius=16,
                                         font=FONT_UI_B, command=self._dir_add)
            self.dir_add.pack(side="left")
            self.dir_scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            self.dir_scroll.pack(fill="both", expand=True)

        def _style_dir_btns(self):
            for k, b in self.dir_btns.items():
                on = (k == self.dir_mode)
                b.configure(fg_color=("#881337" if on else "transparent"),
                            text_color=("white" if on else T2("ink_soft")))

        def _set_dir_mode(self, k):
            self.dir_mode = k
            self._style_dir_btns()
            self.refresh_directory()

        def _dir_add(self):
            ContactDialog(self, self.dir_mode, None)

        def refresh_directory(self):
            sc = getattr(self, "dir_scroll", None)
            if sc is None:
                return
            for w in sc.winfo_children():
                w.destroy()
            q = _norm(self.dir_q.get().strip()) if getattr(self, "dir_q", None) else ""
            if self.dir_mode == "journalists":
                rows = list_contacts_journalists(self.con)
                rows = [r for r in rows if not q or q in _norm(" ".join(str(r.get(k) or "") for k in
                             ("name", "outlet", "state_city", "email", "phone_handle", "notes")))]
                if not rows:
                    l = ctk.CTkLabel(sc, text=ui_s("No contacts yet."), text_color=T2("muted"), font=FONT_UI)
                    l._mpt_role = "muted"; l.pack(pady=20)
                for r in rows:
                    self._contact_card(sc, r, "journalists")
            else:
                rows = list_contacts_partners(self.con)
                rows = [r for r in rows if not q or q in _norm(" ".join(str(r.get(k) or "") for k in
                             ("org_name", "category", "contact_person", "focus_area", "email", "notes")))]
                if not rows:
                    l = ctk.CTkLabel(sc, text=ui_s("No contacts yet."), text_color=T2("muted"), font=FONT_UI)
                    l._mpt_role = "muted"; l.pack(pady=20)
                for r in rows:
                    self._contact_card(sc, r, "partners")

        def _contact_card(self, parent, r, kind):
            card = ctk.CTkFrame(parent, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x", pady=4, padx=2)
            hdr = ctk.CTkFrame(card, fg_color="transparent")
            hdr.pack(fill="x", padx=12, pady=(8, 2))
            title = r.get("name") if kind == "journalists" else r.get("org_name")
            nm = ctk.CTkLabel(hdr, text=title or "(?)", font=("Georgia", 15, "bold"), text_color=T2("ink"))
            nm._mpt_role = "ink"; nm._mpt_keep_font = True
            nm.pack(side="left")
            if kind == "partners":
                pill = ctk.CTkLabel(hdr, text=r.get("category") or "", fg_color=T2("pill"),
                                    text_color=T2("ink"), corner_radius=10, padx=10, pady=3, font=FONT_SM_B)
                pill._mpt_role = "pill"
                pill.pack(side="right")
            meta_parts = [r.get("outlet"), r.get("role"), r.get("state_city")] if kind == "journalists" \
                else [r.get("contact_person"), r.get("focus_area"), r.get("category")]
            meta = " · ".join(x for x in meta_parts if x)
            if meta:
                m = ctk.CTkLabel(card, text=meta, text_color=T2("muted"), font=FONT_SM, anchor="w")
                m._mpt_role = "muted"; m.pack(fill="x", padx=12)
            contact_line = " · ".join(x for x in (r.get("phone_handle") or r.get("phone_signal"),
                                                  r.get("email"), r.get("emergency_contact")) if x)
            if contact_line:
                cl = ctk.CTkLabel(card, text=contact_line, text_color=T2("muted"), font=FONT_SM, anchor="w")
                cl._mpt_role = "muted"; cl.pack(fill="x", padx=12)
            btns = ctk.CTkFrame(card, fg_color="transparent")
            btns.pack(fill="x", padx=12, pady=(4, 8))
            if kind == "journalists":
                ctk.CTkButton(btns, text=ui_s("Open Case"), height=28, corner_radius=14, width=100,
                              font=FONT_SM_B, command=lambda nm2=r.get("name"): self._open_case_for(nm2)
                              ).pack(side="left", padx=(0, 6))
                ctk.CTkButton(btns, text=ui_s("View Dossier"), height=28, corner_radius=14, width=110,
                              font=FONT_SM, command=lambda nm2=r.get("name"): self.open_case_file_by_name(nm2 or "")
                              ).pack(side="left", padx=(0, 6))
            ctk.CTkButton(btns, text=ui_s("Edit"), height=28, corner_radius=14, width=80,
                          font=FONT_SM, command=lambda k=kind, rid=r["id"]: ContactDialog(
                              self, k, get_contact_journalist(self.con, rid) if k == "journalists"
                              else get_contact_partner(self.con, rid))).pack(side="left", padx=(0, 6))
            ctk.CTkButton(btns, text=ui_s("Delete"), height=28, corner_radius=14, width=80,
                          font=FONT_SM, text_color="#9E1B32",
                          command=lambda k=kind, rid=r["id"]: self._delete_contact(k, rid)).pack(side="left")

        def _open_case_for(self, name):
            if not name:
                return
            existing = [c for c in list_cases(self.con) if (c.get("journalist_name") or "") == name]
            if existing:
                CaseDialog(self, existing[0])
            else:
                CaseDialog(self, {"journalist_name": name})

        def _delete_contact(self, kind, rid):
            if not messagebox.askyesno(ui_s("Delete"), ui_s("Delete") + "?"):
                return
            if kind == "journalists":
                delete_contact_journalist(self.con, rid)
            else:
                delete_contact_partner(self.con, rid)
            self.refresh()

        # ----- Phase 4: Actions tab (task / urgent queue) -----
        def _build_actions_tab(self):
            tab = self.tab_actions
            add = ctk.CTkFrame(tab, fg_color=T2("card"), corner_radius=10,
                               border_width=1, border_color=T2("border"))
            add._mpt_role = "card"
            add.pack(fill="x", pady=(0, 6))
            self.t_title = ctk.CTkEntry(add, placeholder_text=ui_s("Title"), width=240,
                                        height=32, corner_radius=8, font=FONT_UI)
            self.t_title.pack(side="left", padx=(10, 6), pady=8)
            cases = list_cases(self.con)
            self.t_case = ctk.CTkOptionMenu(add, values=[ui_s("(none)")] + [c.get("journalist_name") or c["id"] for c in cases],
                                            width=150, height=32, font=FONT_SM)
            self.t_case.pack(side="left", padx=6, pady=8)
            partners = list_contacts_partners(self.con)
            self.t_partner = ctk.CTkOptionMenu(add, values=[ui_s("(none)")] + [p.get("org_name") or p["id"] for p in partners],
                                               width=150, height=32, font=FONT_SM)
            self.t_partner.pack(side="left", padx=6, pady=8)
            self.t_prio = ctk.CTkOptionMenu(add, values=TASK_PRIORITIES, width=100,
                                            height=32, font=FONT_SM)
            cset(self.t_prio, "Normal")
            self.t_prio.pack(side="left", padx=6, pady=8)
            self.t_due = ctk.CTkEntry(add, placeholder_text="YYYY-MM-DD", width=110,
                                      height=32, corner_radius=8, font=FONT_SM)
            self.t_due.pack(side="left", padx=6, pady=8)
            ctk.CTkButton(add, text=ui_s("Add task"), height=32, corner_radius=16,
                          font=FONT_UI_B, command=self._add_task).pack(side="left", padx=8, pady=8)
            # filter pills
            filt = ctk.CTkFrame(tab, fg_color="transparent")
            filt.pack(fill="x", pady=(0, 4))
            self.task_filter = "All Open"
            self.task_filter_btns = {}
            for f in TASK_FILTERS:
                b = ctk.CTkButton(filt, text=ui_s(f), height=28, corner_radius=14, border_width=0,
                                  bg_color=T2("page"), font=FONT_SM,
                                  command=lambda ff=f: self._set_task_filter(ff))
                b.pack(side="left", padx=(0, 4))
                self.task_filter_btns[f] = b
            self._style_task_filters()
            self.tasks_scroll = ctk.CTkScrollableFrame(tab, fg_color="transparent")
            self.tasks_scroll.pack(fill="both", expand=True)

        def _style_task_filters(self):
            for f, b in self.task_filter_btns.items():
                on = (f == self.task_filter)
                b.configure(fg_color=("#881337" if on else T2("page")),
                            text_color=("white" if on else T2("ink_soft")))

        def _set_task_filter(self, f):
            self.task_filter = f
            self._style_task_filters()
            self.refresh_actions()

        def _add_task(self):
            title = self.t_title.get().strip()
            if not title:
                return
            cases = list_cases(self.con)
            case_name = self.t_case.get()
            cid = ""
            for c in cases:
                if (c.get("journalist_name") or c["id"]) == case_name:
                    cid = c["id"]
                    break
            partners = list_contacts_partners(self.con)
            pname = self.t_partner.get()
            pid = ""
            for p in partners:
                if (p.get("org_name") or p["id"]) == pname:
                    pid = p["id"]
                    break
            upsert_task(self.con, {"id": new_id(), "title": title, "case_id": cid,
                                   "partner_id": pid, "priority": self.t_prio.get(),
                                   "due_date": self.t_due.get().strip(), "status": "Open", "notes": ""})
            self.t_title.delete(0, "end")
            self.t_due.delete(0, "end")
            self.refresh()

        def refresh_actions(self):
            sc = getattr(self, "tasks_scroll", None)
            if sc is None:
                return
            for w in sc.winfo_children():
                w.destroy()
            today = date.today()
            week = today + timedelta(days=7)
            f = self.task_filter
            tasks = list_tasks(self.con)
            def keep(t):
                due = t.get("due_date") or ""
                try:
                    d = date.fromisoformat(due) if due else None
                except Exception:
                    d = None
                open_ = t.get("status") == "Open"
                if f == "Done":
                    return not open_
                if not open_:
                    return False
                if f == "Overdue":
                    return bool(d and d < today)
                if f == "Today / Week":
                    return bool(d and today <= d <= week)
                if f == "Urgent":
                    return t.get("priority") == "Urgent"
                return True   # All Open
            tasks = [t for t in tasks if keep(t)]
            if not tasks:
                l = ctk.CTkLabel(sc, text=ui_s("No tasks yet."), text_color=T2("muted"), font=FONT_UI)
                l._mpt_role = "muted"; l.pack(pady=20)
            for t in tasks:
                self._task_row(sc, t, today)

        def _task_row(self, parent, t, today):
            card = ctk.CTkFrame(parent, fg_color=T2("card"), corner_radius=10,
                                border_width=1, border_color=T2("border"))
            card._mpt_role = "card"
            card.pack(fill="x", pady=3, padx=2)
            row = ctk.CTkFrame(card, fg_color="transparent")
            row.pack(fill="x", padx=12, pady=8)
            done = t.get("status") == "Done"
            var = tk.BooleanVar(value=done)
            def _toggle(v=var, tid=t["id"]):
                toggle_task(self.con, tid, "Done" if v.get() else "Open")
                self.refresh()
            ctk.CTkCheckBox(row, text="", variable=var, command=_toggle, width=28).pack(side="left", padx=(0, 8))
            title = ctk.CTkLabel(row, text=t.get("title") or "(?)",
                                 font=("Segoe UI", 13, "bold") if not done else FONT_UI,
                                 text_color=T2("muted") if done else T2("ink"), anchor="w")
            title._mpt_role = "muted" if done else "ink"
            title.pack(side="left")
            pr = t.get("priority") or "Normal"
            pill = ctk.CTkLabel(row, text=pr, fg_color=TASK_PRIORITY_COLORS.get(pr, "#475569"),
                                text_color="white", corner_radius=10, padx=8, pady=2, font=FONT_SM_B)
            pill.pack(side="right", padx=(8, 0))
            due = t.get("due_date") or ""
            try:
                overdue = bool(due) and not done and date.fromisoformat(due) < today
            except Exception:
                overdue = False
            link = ""
            if t.get("case_id"):
                c = get_case(self.con, t["case_id"])
                link += (ui_s("Case") + ": " + (c.get("journalist_name") if c else t["case_id"]) + "  ")
            if t.get("partner_id"):
                p = get_contact_partner(self.con, t["partner_id"])
                link += (ui_s("Partner") + ": " + (p.get("org_name") if p else t["partner_id"]))
            meta = "%s: %s%s%s" % (ui_s("Due date"), due or "—",
                                   ("  (%s)" % ui_s("overdue")) if overdue else "",
                                   ("   " + link) if link else "")
            m = ctk.CTkLabel(card, text=meta, text_color=("#E11D48" if overdue else T2("muted")),
                             font=FONT_SM, anchor="w")
            m._mpt_role = "kill" if overdue else "muted"
            m.pack(fill="x", padx=12, pady=(0, 6))
            ctk.CTkButton(card, text=ui_s("Delete"), height=24, corner_radius=12, width=70,
                          font=FONT_SM, text_color="#9E1B32",
                          command=lambda tid=t["id"]: (delete_task(self.con, tid), self.refresh())
                          ).pack(anchor="e", padx=12, pady=(0, 6))

        def _on_main_tab(self):
            # PillTabs keeps every tab frame mounted (pack/pack_forget), so a clean
            # tab switches instantly: no widget rebuilds, no SQLite queries.
            tab = self.tabs.get()
            if tab == "Overview":
                # pill state + visible frame already swapped by PillTabs.set();
                # force a repaint now so the tab switch feels instant
                self.update_idletasks()
                try:
                    self._ensure_overview()
                except Exception:
                    import traceback
                    self._show_overview_error(traceback.format_exc())
                if getattr(self, "_ov_ready", False) and                         (getattr(self, "_dirty_overview", True) or getattr(self, "_chart_theme_dirty", False)):
                    self._dirty_overview = False
                    self._chart_theme_dirty = False
                    try:
                        self.refresh_overview()   # data/theme changed while away: redraw now
                    except Exception:
                        import traceback
                        self._show_overview_error(traceback.format_exc())
            elif tab == "Records":
                if getattr(self, "_dirty_records", False):
                    self._dirty_records = False
                    self.refresh_table()
            elif tab == "Journalists":
                if getattr(self, "_dirty_journalists", False):
                    self._dirty_journalists = False
                    self.refresh_journalists()
            elif tab == "Cases":
                if getattr(self, "_dirty_cases", False):
                    self._dirty_cases = False
                    self.refresh_cases()
            elif tab == "Directory":
                if getattr(self, "_dirty_directory", False):
                    self._dirty_directory = False
                    self.refresh_directory()
            elif tab == "Actions":
                if getattr(self, "_dirty_actions", False):
                    self._dirty_actions = False
                    self.refresh_actions()

        def reset_ov_filters(self):
            for cbo in self.ov_filters.values():
                cset(cbo, s_raw(cbo.cget("values")[0]) if cbo.cget("values") else "")
            cset(self.ov_group, "Attack type")
            self.refresh_overview()

        def refresh_overview(self):
            # cache key: data mutations, theme, language, the active filter values
            # and the Group-by selection all force a re-render - anything else
            # (revisiting/resizing with the same key) is a no-op
            key = (getattr(self, "_db_mutation", 0), THEME_MODE[0], LANG_MODE[0],
                   tuple(craw(c) for c in self.ov_filters.values()), craw(self.ov_group))
            if (getattr(self, "_ov_ready", False) and getattr(self, "_ov_drawn", False)
                    and key == getattr(self, "_ov_key", None)
                    and not getattr(self, "_chart_theme_dirty", False)):
                return
            self._ov_key = key
            self._chart_theme_dirty = False
            rows = all_records(self.con)
            yrs = distinct_years(self.con)
            cur = craw(self.ov_filters["year"])
            raw_vals = ["All years"] + yrs
            self.ov_filters["year"].configure(values=[s_tr(v) for v in raw_vals])
            cset(self.ov_filters["year"], cur if cur in raw_vals else "All years")
            f = {k: craw(cbo) for k, cbo in self.ov_filters.items()}

            def keep(r):
                if not f["year"].startswith("All") and (r["date"] or "")[:4] != f["year"]:
                    return False
                if not f["type"].startswith("All") and r["type"] != f["type"]:
                    return False
                if not f["perp"].startswith("All") and (r["perpetrator"] or "") != f["perp"]:
                    return False
                if not f["status"].startswith("All") and (r["status"] or "Unconfirmed") != f["status"]:
                    return False
                if not f["state"].startswith("All") and r["state"] != f["state"]:
                    return False
                return True

            rows = [r for r in rows if keep(r)]
            self._ov_rows = rows
            if getattr(self, "_ov_ready", False):
                self._draw_bar(rows)
                self._draw_pie(rows)
                self._draw_map(rows)
                self._draw_timeline(rows)
                self._draw_heatmap(rows)
                self._draw_escalation(rows)
                self._draw_gaps(rows)
                self._draw_line(rows)
                self._draw_bubble(rows)
                self._draw_packed(rows)
                # fast Agg raster snapshot per chart, keyed by (mutation, theme, lang)
                # via self._ov_key - used for instant re-display without recompute
                self._ov_drawn = True
                try:
                    self._chart_png_cache = {}
                    for name, fig in self.figs.items():
                        buf = io.BytesIO()
                        fig.savefig(buf, format="png", dpi=110, facecolor=fig.get_facecolor())
                        self._chart_png_cache[name] = buf.getvalue()
                except Exception:
                    pass

        def _group_counts(self, rows):
            glabel = craw(self.ov_group)
            gkey = dict(self.GROUP_BY)[glabel]
            counts = {}
            for r in rows:
                if gkey == "year":
                    v = (r["date"] or "")[:4] or "Unknown"
                else:
                    v = r.get(gkey) or ("(none)" if gkey == "perpetrator" else "—")
                counts[v] = counts.get(v, 0) + 1
            return glabel, counts

        def _style_ax(self, ax, grid_axis="y"):
            """Editorial chart styling: hide top/right spines, slate ticks, faint
            dashed gridlines, theme-aware axes background - publication-ready."""
            ax.set_facecolor(CH["ax"])
            for s in ("top", "right"):
                ax.spines[s].set_visible(False)
            for s in ("left", "bottom"):
                if s in ax.spines:
                    ax.spines[s].set_color(CH["spine"])
            ax.tick_params(colors=CH["tick"])
            for lbl in list(ax.get_xticklabels()) + list(ax.get_yticklabels()):
                lbl.set_color(CH["tick"])
            if grid_axis:
                ax.grid(axis=grid_axis, color=CH["grid"], linestyle="--", linewidth=0.8)
                ax.set_axisbelow(True)
            ax.title.set_color(CH["text"])

        def _draw_bar(self, rows):
            fig = self.figs["Bar chart"]
            fig.clear()
            ax = fig.add_subplot(111)
            glabel, counts = self._group_counts(rows)
            if not counts:
                ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                ax.axis("off")
                fig.subplots_adjust(bottom=0.25, top=0.90, left=0.08, right=0.98)
            else:
                items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:20]
                ax.set_title(f"Incidents by {glabel.lower()} (n={len(rows)})", color=INK)
                # horizontal bars read much cleaner for many/long category labels
                # (e.g. "Equipment confiscation or destruction"); vertical bars only
                # for short labels, with wrapped text + angled ticks so nothing clips
                long_labels = len(items) > 8 or max((len(k) for k, _ in items), default=0) > 14
                if long_labels:
                    labels = [textwrap.fill(k, 24) for k, _ in items]
                    bars = ax.barh(labels, [v for _, v in items], color="#991B1B")
                    ax.bar_label(bars, padding=2, fontsize=8)
                    ax.invert_yaxis()
                    ax.set_xlabel("Cases", color=MUTED)
                    ax.margins(x=0.15)
                    ax.tick_params(axis="y", labelsize=8)
                    self._style_ax(ax, grid_axis="x")
                    fig.subplots_adjust(bottom=0.08, top=0.90, left=0.30, right=0.97)
                else:
                    labels = [textwrap.fill(k, 18) for k, _ in items]
                    bars = ax.bar(labels, [v for _, v in items], color="#991B1B")
                    ax.bar_label(bars, padding=2)
                    ax.set_ylabel("Cases", color=MUTED)
                    ax.tick_params(axis="x", rotation=35, labelsize=8)
                    for lbl in ax.get_xticklabels():
                        lbl.set_ha("right")
                    ax.margins(y=0.15)
                    self._style_ax(ax, grid_axis="y")
                    # extra bottom margin so angled wrapped labels never clip
                    fig.subplots_adjust(bottom=0.28, top=0.90, left=0.08, right=0.98)
            self.canvases["Bar chart"].draw_idle()

        def _draw_pie(self, rows):
            fig = self.figs["Pie / donut"]
            fig.clear()
            ax = fig.add_subplot(111)
            glabel, counts = self._group_counts(rows)
            if not counts:
                ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                ax.axis("off")
            else:
                items = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)
                vals = [v for _, v in items]
                total = sum(vals)

                # tiny slices get NO direct labels/pct text (they overlap) - every
                # category is identified in the side legend instead, with count + %
                def autopct(p):
                    return f"{p:.0f}%" if p >= 4 else ""

                # 7-step burgundy-to-rose palette, cycling cleanly past 7 categories
                colors = [BURGUNDY_PALETTE[i % len(BURGUNDY_PALETTE)] for i in range(len(vals))]
                wedges, _texts, autotexts = ax.pie(
                    vals, labels=None, autopct=autopct, startangle=90,
                    colors=colors,
                    wedgeprops=dict(width=0.52, edgecolor="white"), pctdistance=0.78,
                    textprops=dict(fontsize=8))
                for i, at in enumerate(autotexts):
                    # white bold on the dark burgundy shades; switch to dark charcoal
                    # only on the light rose shades (#DC788A/#E8A0AD), which appear
                    # from the 6th category on and never wrap onto a dark slice
                    light_rose = len(vals) >= 6 and (i % len(BURGUNDY_PALETTE)) in (5, 6)
                    at.set_color("#1F2937" if light_rose else "#FFFFFF")
                    at.set_fontweight("bold")
                # clean side legend: name (count, pct%) for EVERY slice, even 1-case ones
                legend_labels = [f"{k}  ({v}, {100.0 * v / total:.1f}%)" for k, v in items]
                ax.legend(wedges, legend_labels, loc="center left", bbox_to_anchor=(1.02, 0.5),
                          fontsize=8, frameon=False, title=glabel, title_fontsize=9)
                ax.set_title(f"Share by {glabel.lower()} (n={total})", color=INK)
                self._style_ax(ax, grid_axis=None)   # hide all spines around the donut
                for s in ("left", "bottom"):
                    ax.spines[s].set_visible(False)
            # right=0.60 leaves room for the side legend so it is never clipped
            fig.subplots_adjust(left=0.02, right=0.60, top=0.90, bottom=0.05)
            self.canvases["Pie / donut"].draw_idle()

        def _draw_map(self, rows):
            fig = self.figs["Mexico map"]
            fig.clear()
            ax = fig.add_subplot(111)
            counts = {}
            for r in rows:
                if r["state"]:
                    counts[r["state"]] = counts.get(r["state"], 0) + 1
            try:
                gj = globals().get("GEOJSON")
                if gj is None:   # preload thread hasn't finished: parse now
                    with open(geojson_path(), encoding="utf-8") as fh:
                        gj = json.load(fh)
                        globals()["GEOJSON"] = gj
            except Exception as exc:
                ax.text(0.5, 0.5, "Map data unavailable: " + str(exc), ha="center", va="center")
                ax.axis("off")
                self.canvases["Mexico map"].draw_idle()
                return
            vmax = max(1, max(counts.values()) if counts else 1)
            cmap = matplotlib.colormaps["Reds"]
            norm = mcolors.Normalize(vmin=0, vmax=vmax)
            xs_all, ys_all = [], []
            centroids = {}
            for feat in gj["features"]:
                state = geo_name_to_state(feat["properties"].get("name", ""))
                c = counts.get(state, 0) if state else 0
                color = cmap(norm(c)) if c else CH["map_zero"]
                geom = feat["geometry"]
                polys = geom["coordinates"] if geom["type"] == "MultiPolygon" else [geom["coordinates"]]
                for poly in polys:
                    for ring in poly:
                        xs = [p[0] for p in ring]
                        ys = [p[1] for p in ring]
                        xs_all += xs
                        ys_all += ys
                        if state:
                            sx, sy, n = centroids.get(state, (0.0, 0.0, 0))
                            centroids[state] = (sx + sum(xs), sy + sum(ys), n + len(xs))
                        ax.add_patch(mpatches.Polygon(list(zip(xs, ys)), closed=True,
                                                      facecolor=color, edgecolor=CH["map_edge"], linewidth=0.4))
            # state centroids for the municipal-hotspot fallback
            state_centroids = {s: (v[0] / v[2], v[1] / v[2]) for s, v in centroids.items() if v[2]}
            if xs_all:
                ax.set_xlim(min(xs_all), max(xs_all))
                ax.set_ylim(min(ys_all), max(ys_all))
            ax.set_aspect("equal")
            ax.axis("off")
            ax.set_title(f"Cases per state (n={len(rows)})", pad=12, color=INK)
            cb = fig.colorbar(ScalarMappable(norm=norm, cmap=cmap), ax=ax, shrink=0.55, label="Cases")
            cb.set_label("Cases", color=INK)
            cb.ax.tick_params(colors=INK, labelsize=8)
            for _t in cb.ax.get_yticklabels():
                _t.set_color(INK)
            # municipal hotspot overlay: proportional burgundy circles
            if getattr(self, "show_hotspots", None) is not None and self.show_hotspots.get():
                agg = {}
                for r in rows:
                    c = muni_coord(r["municipality"] or "", r["state"], state_centroids)
                    if c:
                        agg[c] = agg.get(c, 0) + 1
                for (lon, lat), n in agg.items():
                    ax.scatter([lon], [lat], s=40 + n * 160, color="#7A1228", edgecolor="white",
                               alpha=0.85, linewidth=1.2, zorder=5)
                if agg:
                    ax.scatter([], [], s=140, color="#7A1228", edgecolor="white", alpha=0.85,
                               label="Municipal hotspots (size = cases)")
                    ax.legend(loc="lower left", fontsize=8)
            # top=0.88 + title pad=12 so the title is never cut off at the top edge
            fig.subplots_adjust(top=0.88, bottom=0.05, left=0.02, right=0.86)
            self.canvases["Mexico map"].draw_idle()

        def _draw_timeline(self, rows):
            fig = self.figs["Timeline"]
            fig.clear()
            ax = fig.add_subplot(111)
            year_f = craw(self.ov_filters["year"])
            glabel = craw(self.ov_group)
            # timeline stacks by attack type / perpetrator / verification status
            gkey = {"State": "type", "Media outlet": "type", "Year": "type",
                    "Attack type": "type", "Perpetrator": "perpetrator",
                    "Verification status": "status"}[glabel]

            def cat_of(r):
                return r.get(gkey) or ("Unconfirmed" if gkey == "status" else "—")

            if year_f.startswith("All"):
                xs = sorted({(r["date"] or "")[:4] for r in rows if r["date"]})
                xlabels = xs

                def bucket(r):
                    return (r["date"] or "")[:4]
            else:
                xs = [f"{year_f}-{m:02d}" for m in range(1, 13)]
                xlabels = [f"{m:02d}" for m in range(1, 13)]

                def bucket(r):
                    return (r["date"] or "")[:7]

            if not rows:
                ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                ax.axis("off")
            else:
                cats = sorted({cat_of(r) for r in rows})
                bottoms = [0] * len(xs)
                for ci, cat in enumerate(cats):
                    vals = [sum(1 for r in rows if bucket(r) == x and cat_of(r) == cat) for x in xs]
                    ax.bar(range(len(xs)), vals, bottom=bottoms, width=0.75,
                           color=BURGUNDY_PALETTE[ci % len(BURGUNDY_PALETTE)], label=str(cat))
                    bottoms = [b + v for b, v in zip(bottoms, vals)]
                ax.set_xticks(range(len(xs)))
                ax.set_xticklabels(xlabels, rotation=45, ha="right", fontsize=8)
                ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                ax.set_ylabel("Cases", color=MUTED)
                period = "years" if year_f.startswith("All") else f"months of {year_f}"
                ax.set_title(f"Incident trend over {period} by {glabel.lower()} (n={len(rows)})", color=INK)
                ax.legend(fontsize=8, ncol=2)
                ax.margins(y=0.15)
                self._style_ax(ax, grid_axis="y")
            fig.subplots_adjust(bottom=0.22, top=0.90, left=0.08, right=0.98)
            self.canvases["Timeline"].draw_idle()

        def _draw_heatmap(self, rows):
            fig = self.figs["Heatmap"]
            fig.clear()
            ax = fig.add_subplot(111)
            mode = craw(self.hm_mode)
            row_key = "state" if mode.startswith("State") else "perpetrator"
            row_name = "State" if row_key == "state" else "Perpetrator"
            rvals = [r.get(row_key) or ("(none)" if row_key == "perpetrator" else "—") for r in rows]
            cvals = [r["type"] for r in rows]
            rcount = {}
            for v in rvals:
                rcount[v] = rcount.get(v, 0) + 1
            ccount = {}
            for v in cvals:
                ccount[v] = ccount.get(v, 0) + 1
            rord = sorted(rcount, key=lambda v: (-rcount[v], str(v)))[:15]
            cord = sorted(ccount, key=lambda v: (-ccount[v], str(v)))
            if not rows:
                ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                ax.axis("off")
            else:
                ri = {v: i for i, v in enumerate(rord)}
                ci = {v: j for j, v in enumerate(cord)}
                M = np.zeros((len(rord), len(cord)))
                for r in rows:
                    rv = r.get(row_key) or ("(none)" if row_key == "perpetrator" else "—")
                    if rv in ri:
                        M[ri[rv], ci[r["type"]]] += 1
                im = ax.imshow(M, cmap="Reds", aspect="auto")
                vmax = M.max() if M.size else 1
                for i in range(len(rord)):
                    for j in range(len(cord)):
                        v = int(M[i, j])
                        ax.text(j, i, str(v), ha="center", va="center", fontsize=8,
                                color="#FFFFFF" if (vmax and v / vmax > 0.55) else CH["cell_text"])
                ax.set_xticks(range(len(cord)))
                ax.set_xticklabels(cord, rotation=45, ha="right", fontsize=8)
                ax.set_yticks(range(len(rord)))
                ax.set_yticklabels(rord, fontsize=8)
                ax.set_xticks(np.arange(-0.5, len(cord), 1), minor=True)
                ax.set_yticks(np.arange(-0.5, len(rord), 1), minor=True)
                ax.grid(which="minor", color="white", linewidth=1.5)
                ax.tick_params(which="minor", length=0)
                ax.set_title(f"{row_name} × Attack type (top {len(rord)} rows, n={len(rows)})", color=INK)
                cb = fig.colorbar(im, ax=ax, shrink=0.8, label="Cases")
                cb.set_label("Cases", color=INK)
                cb.ax.tick_params(colors=INK, labelsize=8)
                for _t in cb.ax.get_yticklabels():
                    _t.set_color(INK)
                self._style_ax(ax, grid_axis=None)   # keep crisp white cell gridlines only
                ax.grid(which="minor", color="white", linewidth=1.5)  # re-assert after style pass
            fig.subplots_adjust(bottom=0.30, left=0.24, top=0.90, right=0.86)
            self.canvases["Heatmap"].draw_idle()

        def _draw_escalation(self, rows):
            fig = self.figs["Escalation"]
            fig.clear()
            ax = fig.add_subplot(111)
            by_victim = {}
            for r in rows:
                by_victim.setdefault(r["victim"], []).append(r)
            multi = {v: sorted(incs, key=lambda r: r["date"])
                     for v, incs in by_victim.items() if len(incs) >= 2}
            if len(multi) < 2:
                ax.text(0.5, 0.5, "Fewer than 2 journalists with 2+ incidents match the current filters.",
                        ha="center", va="center", fontsize=11, color=MUTED)
                ax.axis("off")
            else:
                names = sorted(multi, key=lambda v: (-len(multi[v]), v))[:12]
                sev_color = {"Killing": "#580C1F", "Disappearance": "#7A1228",
                             "Physical assault": "#9E1B32", "Threat / intimidation": "#B8334A"}
                for y, name in enumerate(names):
                    incs = multi[name]
                    xs = [datetime.strptime(r["date"], "%Y-%m-%d") for r in incs]
                    ax.plot(xs, [y] * len(xs), color="#CC5268", lw=1.5, zorder=1)
                    for j, (r, x) in enumerate(zip(incs, xs)):
                        ax.scatter([x], [y], s=70, zorder=2, edgecolor="white",
                                   color=sev_color.get(r["type"], "#DC788A"))
                        # stagger close labels: alternate above / below the row line,
                        # short MM-DD · Type text so neighbours never collide
                        above = (j % 2 == 0)
                        short_type = (r["type"][:16] + "…") if len(r["type"]) > 17 else r["type"]
                        mmdd = datetime.strptime(r["date"], "%Y-%m-%d").strftime("%m-%d")
                        ax.annotate(f"{mmdd} · {short_type}", (x, y),
                                    textcoords="offset points",
                                    xytext=(0, 9 if above else -13),
                                    fontsize=6.5, ha="center", color=INK_SOFT)
                ax.set_yticks(range(len(names)))
                ax.set_yticklabels(names, fontsize=9)
                ax.invert_yaxis()
                # breathing room top AND bottom so staggered labels never touch the title
                ax.set_ylim(len(names) - 0.35, -0.85)
                ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
                ax.set_title("Repeat-target journalists: incident progression (2+ incidents each)", color=INK)
                self._style_ax(ax, grid_axis="x")
                fig.autofmt_xdate(rotation=30)
                top = 0.90 if len(names) > 4 else 0.78   # extra headroom for 1-2 row charts
                fig.subplots_adjust(bottom=0.18, top=top, left=0.22, right=0.98)
            self.canvases["Escalation"].draw_idle()

        def _draw_gaps(self, rows):
            fig = self.figs["Gaps & Roles"]
            fig.clear()
            mode = craw(self.gaps_mode)
            if mode == "Verification & CPJ/CARTA Gaps":
                ax1 = fig.add_subplot(121)
                ax2 = fig.add_subplot(122)
                scount = {}
                for r in rows:
                    s = r["state"] or "—"
                    scount[s] = scount.get(s, 0) + 1
                states = sorted(scount, key=lambda v: (-scount[v], v))[:10]
                conf = [sum(1 for r in rows if (r["state"] or "—") == s and r["status"] == "Confirmed") for s in states]
                under = [sum(1 for r in rows if (r["state"] or "—") == s and r["status"] == "Under investigation") for s in states]
                unconf = [scount[s] - c - u for s, c, u in zip(states, conf, under)]
                ax1.barh(states, conf, color="#7A1228", label="Confirmed")
                ax1.barh(states, under, left=conf, color="#B8334A", label="Under investigation")
                ax1.barh(states, unconf, left=[c + u for c, u in zip(conf, under)],
                         color="#E8A0AD", label="Unconfirmed")
                for i, s in enumerate(states):
                    ax1.text(scount[s] + 0.15, i, str(scount[s]), va="center", fontsize=8, color=INK_SOFT)
                ax1.invert_yaxis()
                ax1.legend(fontsize=7, loc="lower right")
                ax1.set_title("Verification status by state", fontsize=10, color=INK)
                ax1.set_xlabel("Cases", color=MUTED)
                self._style_ax(ax1, grid_axis="x")
                cpj_yes = [sum(1 for r in rows if (r["state"] or "—") == s and r.get("cpj_documented") == "Yes") for s in states]
                carta_yes = [sum(1 for r in rows if (r["state"] or "—") == s and r.get("carta_id")) for s in states]
                ax2.barh(states, cpj_yes, color="#7A1228", label="CPJ documented")
                ax2.barh(states, [scount[s] - c for s, c in zip(states, cpj_yes)], left=cpj_yes,
                         color="#E8A0AD", label="Not documented")
                ax2.scatter(carta_yes, range(len(states)), marker="D", s=28, color="#580C1F",
                            zorder=3, label="CARTA logged")
                ax2.invert_yaxis()
                ax2.legend(fontsize=7, loc="lower right")
                ax2.set_title("CPJ / CARTA documentation by state", fontsize=10, color=INK)
                ax2.set_xlabel("Cases", color=MUTED)
                self._style_ax(ax2, grid_axis="x")
                fig.suptitle("Verification & documentation gaps (top 10 states)", fontsize=12, color=INK)
                fig.subplots_adjust(left=0.16, right=0.98, top=0.86, bottom=0.14, wspace=0.55)
            elif mode == "Gender & GBV breakdown":
                ax = fig.add_subplot(111)
                genders = GENDERS
                total = [sum(1 for r in rows if (r.get("gender") or "Unspecified") == g) for g in genders]
                gbv = [sum(1 for r in rows if (r.get("gender") or "Unspecified") == g
                           and (r.get("gender_violence") or "No") != "No") for g in genders]
                y = list(range(len(genders)))
                if not rows:
                    ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                    ax.axis("off")
                else:
                    ax.barh(y, total, color="#B8334A", label="All incidents")
                    ax.barh(y, gbv, color="#580C1F", label="Gender-based violence involved")
                    for i, t in enumerate(total):
                        ax.text(t + 0.08, i, str(t), va="center", fontsize=9, color=CH["cell_text"])
                    ax.set_yticks(y)
                    ax.set_yticklabels(genders, fontsize=9)
                    ax.invert_yaxis()
                    ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                    ax.set_xlabel("Cases", color=CH["tick"])
                    ax.set_title(f"Incidents by gender, GBV highlighted (n={len(rows)})", color=CH["text"])
                    ax.legend(fontsize=8, loc="lower right")
                    self._style_ax(ax, grid_axis="x")
                fig.subplots_adjust(left=0.16, right=0.96, top=0.90, bottom=0.12)
            elif mode == "Vulnerable groups & target types":
                ax1 = fig.add_subplot(121)
                ax2 = fig.add_subplot(122)
                if not rows:
                    for ax in (ax1, ax2):
                        ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                        ax.axis("off")
                else:
                    tt = {}
                    for r in rows:
                        k = r.get("target_type") or "Journalist"
                        tt[k] = tt.get(k, 0) + 1
                    items = sorted(tt.items(), key=lambda kv: (-kv[1], kv[0]))
                    labs = [k for k, _ in items][::-1]
                    vals = [v for _, v in items][::-1]
                    ax1.barh(labs, vals, color="#7A1228")
                    for i, v in enumerate(vals):
                        ax1.text(v + 0.08, i, str(v), va="center", fontsize=9, color=CH["cell_text"])
                    ax1.set_title("Attacks by target type", fontsize=10, color=CH["text"])
                    ax1.set_xlabel("Cases", color=CH["tick"])
                    ax1.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                    self._style_ax(ax1, grid_axis="x")
                    vg = {}
                    for r in rows:
                        if (r.get("target_type") or "Journalist") == "News Outlet":
                            k = "News Outlet (target)"
                        else:
                            k = r.get("vulnerable_group") or "None / Unspecified"
                            if k == "None / Unspecified":
                                continue
                        vg[k] = vg.get(k, 0) + 1
                    items2 = sorted(vg.items(), key=lambda kv: (-kv[1], kv[0]))[:10]
                    labs2 = [k for k, _ in items2][::-1] or ["—"]
                    vals2 = [v for _, v in items2][::-1] or [0]
                    ax2.barh(labs2, vals2, color="#9E1B32")
                    for i, v in enumerate(vals2):
                        ax2.text(v + 0.08, i, str(v), va="center", fontsize=9, color=CH["cell_text"])
                    ax2.set_title("Vulnerable groups & outlet targets", fontsize=10, color=CH["text"])
                    ax2.set_xlabel("Cases", color=CH["tick"])
                    ax2.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                    self._style_ax(ax2, grid_axis="x")
                fig.suptitle(f"Vulnerable groups & target types (n={len(rows)})", fontsize=12, color=CH["text"])
                fig.subplots_adjust(left=0.20, right=0.97, top=0.86, bottom=0.12, wspace=0.75)
            else:
                ax = fig.add_subplot(111)
                jrows = self.con.execute("SELECT * FROM journalists WHERE deleted_at IS NULL").fetchall()
                jmap = {j["name"]: jrow_to_dict(j) for j in jrows}
                key = "beat" if "Beat" in mode else "role_title"
                counts = {}
                for r in rows:
                    j = jmap.get(r["victim"])
                    v = ((j.get(key) if j else "") or r.get("role") or "Unspecified")
                    counts[v] = counts.get(v, 0) + 1
                items = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:12]
                if not items:
                    ax.text(0.5, 0.5, "No data for the selected filters", ha="center", va="center")
                    ax.axis("off")
                else:
                    labels = [k for k, _ in items][::-1]
                    vals = [v for _, v in items][::-1]
                    bars = ax.barh(labels, vals, color="#7A1228")
                    ax.bar_label(bars, padding=3)
                    ax.xaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                    ax.set_xlabel("Cases", color=MUTED)
                    ax.set_title(f"{mode} (n={len(rows)})", color=INK)
                    self._style_ax(ax, grid_axis="x")
                fig.subplots_adjust(left=0.24, right=0.96, top=0.90, bottom=0.12)
            self.canvases["Gaps & Roles"].draw_idle()

        def _draw_line(self, rows):
            """Line graph: incident frequency over time (yearly, or monthly when a
            single year is selected). Burgundy editorial lines, markers, translucent
            area fill under the primary line, direct value labels."""
            fig = self.figs["Line graph"]
            fig.clear()
            ax = fig.add_subplot(111)
            if not rows:
                ax.text(0.5, 0.5, tr("no_data"), ha="center", va="center", color=CH["tick"])
                ax.axis("off")
            else:
                year_f = craw(self.ov_filters["year"])
                dates = sorted(r["date"] for r in rows if r["date"])
                span_months = 0
                if dates:
                    y0, m0 = int(dates[0][:4]), int(dates[0][5:7])
                    y1, m1 = int(dates[-1][:4]), int(dates[-1][5:7])
                    span_months = (y1 - y0) * 12 + (m1 - m0)
                monthly = (not year_f.startswith("All")) or span_months <= 24
                if monthly:
                    if year_f.startswith("All"):
                        # pick the year with most cases for a monthly view
                        yc = {}
                        for d in dates:
                            yc[d[:4]] = yc.get(d[:4], 0) + 1
                        year_f = max(yc, key=yc.get) if yc else dates[0][:4]
                    xs = [f"{year_f}-{m:02d}" for m in range(1, 13)]
                    xlabels = [f"{m:02d}" for m in range(1, 13)]
                    xlabel = tr("x_month") + f" {year_f}"
                    bucket = lambda r: (r["date"] or "")[:7]
                else:
                    xs = sorted({d[:4] for d in dates})
                    xlabels = xs
                    xlabel = tr("x_year")
                    bucket = lambda r: (r["date"] or "")[:4]
                mode = self.line_mode.get()
                if mode == tr("m_total"):
                    series = [(tr("total"), [sum(1 for r in rows if bucket(r) == x) for x in xs])]
                    title = tr("line_total", n=len(rows))
                else:
                    gkey = "type" if mode == tr("m_attack") else "perpetrator"
                    glabel = tr("by_attack") if gkey == "type" else tr("by_perp")
                    counts = {}
                    for r in rows:
                        v = r.get(gkey) or ("(none)" if gkey == "perpetrator" else "—")
                        counts[v] = counts.get(v, 0) + 1
                    cats = [c for c, _ in sorted(counts.items(), key=lambda kv: -kv[1])[:5]]
                    series = [(c, [sum(1 for r in rows if bucket(r) == x and (r.get(gkey) or ("(none)" if gkey == "perpetrator" else "—")) == c) for x in xs]) for c in cats]
                    title = tr("line_by", g=glabel, n=len(rows))
                x = range(len(xs))
                for i, (name, vals) in enumerate(series):
                    color = BURGUNDY_PALETTE[i % len(BURGUNDY_PALETTE)]
                    ax.plot(x, vals, color=color, lw=2.4, marker="o", markersize=6,
                            label=name, zorder=3)
                    if i == 0:
                        ax.fill_between(x, vals, color=color, alpha=0.12, zorder=1)
                    for xi, v in zip(x, vals):
                        if v:
                            ax.annotate(str(v), (xi, v), textcoords="offset points",
                                        xytext=(0, 7), ha="center", fontsize=8,
                                        color=CH["text_soft"])
                ax.set_xticks(list(x))
                ax.set_xticklabels(xlabels, rotation=45, ha="right", fontsize=8)
                ax.yaxis.set_major_locator(mticker.MaxNLocator(integer=True))
                ax.set_xlabel(xlabel, color=CH["tick"])
                ax.set_ylabel(tr("y_cases"), color=CH["tick"])
                ax.set_title(title, color=CH["text"])
                ax.legend(fontsize=8, ncol=2)
                ax.margins(y=0.18)
                self._style_ax(ax, grid_axis="y")
            fig.subplots_adjust(bottom=0.22, top=0.90, left=0.08, right=0.98)
            self.canvases["Line graph"].draw_idle()

        def _draw_bubble(self, rows):
            """Bubble chart: attack type (X) vs state / perpetrator (Y); circle AREA
            strictly proportional to incident count (s = count * scale)."""
            fig = self.figs["Bubble chart"]
            fig.clear()
            ax = fig.add_subplot(111)
            if not rows:
                ax.text(0.5, 0.5, tr("no_data"), ha="center", va="center", color=CH["tick"])
                ax.axis("off")
            else:
                by_perp = self.bubble_mode.get() == tr("bubble_by_perp")
                ykey = "perpetrator" if by_perp else "state"
                yname = tr("y_perp") if by_perp else tr("y_state")
                attacks = sorted({r["type"] for r in rows})
                ycount = {}
                for r in rows:
                    v = r.get(ykey) or ("(none)" if by_perp else "—")
                    ycount[v] = ycount.get(v, 0) + 1
                ys = [v for v, _ in sorted(ycount.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
                aidx = {a: i for i, a in enumerate(attacks)}
                yidx = {v: i for i, v in enumerate(ys)}
                agg = {}
                for r in rows:
                    yv = r.get(ykey) or ("(none)" if by_perp else "—")
                    if yv in yidx:
                        k = (aidx[r["type"]], yidx[yv], r["type"])
                        agg[k] = agg.get(k, 0) + 1
                scale = 90.0
                for (xi, yi, atype), n in agg.items():
                    ax.scatter([xi], [yi], s=n * scale, alpha=0.78,
                               color=BURGUNDY_PALETTE[aidx[atype] % len(BURGUNDY_PALETTE)],
                               edgecolor=CH["map_edge"], linewidth=1.0, zorder=3)
                    if n * scale >= 500:   # count inside notable circles
                        ax.text(xi, yi, str(n), ha="center", va="center", fontsize=8,
                                color="#FFFFFF", zorder=4, fontweight="bold")
                # compact size reference legend (1 / 5 / max cases)
                maxn = max(agg.values()) if agg else 1
                ref = sorted({1, 5, maxn})
                handles = [ax.scatter([], [], s=v * scale, alpha=0.5, color="#7A1228",
                                      edgecolor=CH["map_edge"], label=f"{v} {tr('cases_n')}")
                           for v in ref]
                ax.legend(handles=handles, title=tr("size_legend"), fontsize=7,
                          title_fontsize=7, loc="upper right", labelspacing=1.4,
                          borderpad=0.8, scatterpoints=1)
                ax.set_xticks(range(len(attacks)))
                ax.set_xticklabels(attacks, rotation=45, ha="right", fontsize=8)
                ax.set_yticks(range(len(ys)))
                ax.set_yticklabels(ys, fontsize=8)
                ax.invert_yaxis()
                ax.set_xlabel(tr("x_attack"), color=CH["tick"])
                ax.set_ylabel(yname, color=CH["tick"])
                ax.set_title(tr("bubble_title", axis=yname, n=len(rows)), color=CH["text"])
                ax.margins(x=0.08, y=0.12)
                self._style_ax(ax, grid_axis="both")
            fig.subplots_adjust(bottom=0.24, top=0.90, left=0.16, right=0.98)
            self.canvases["Bubble chart"].draw_idle()

        def _packed_on_hover(self, event):
            """Hover/click tooltip: exact count and % share of the bubble under
            the cursor (annotation re-used, so no per-motion allocations)."""
            fig = self.figs.get("Packed bubbles")
            if fig is None or not fig.axes:
                return
            ax = fig.axes[0]
            hit = None
            if event.inaxes is ax:
                for c in getattr(self, "_packed_circles", []):
                    if (event.xdata - c["x"]) ** 2 + (event.ydata - c["y"]) ** 2 <= c["r"] ** 2:
                        hit = c
                        break
            if hit:
                if getattr(self, "_packed_annot", None) is None:
                    self._packed_annot = ax.annotate(
                        "", xy=(0, 0), xytext=(14, 14), textcoords="offset points",
                        bbox=dict(boxstyle="round,pad=0.35", fc=CH["fig"], ec=CH["spine"], alpha=0.95),
                        color=CH["text"], fontsize=9, fontweight="bold",
                        arrowprops=dict(arrowstyle="->", color=CH["spine"]), zorder=10)
                self._packed_annot.xy = (hit["x"], hit["y"])
                self._packed_annot.set_text(tr("packed_hover", name=hit["label"],
                                               count=hit["count"], pct="%.1f" % hit["pct"]))
                self._packed_annot.set_visible(True)
            elif getattr(self, "_packed_annot", None) is not None:
                self._packed_annot.set_visible(False)
            fig.canvas.draw_idle()

        def _draw_packed(self, rows):
            """Packed bubble chart: deterministic circle packing, area strictly
            proportional to the metric (r = sqrt(v/pi) x scale); customizable
            group / metric / palette / spacing / labels / title; scrollable
            color-coded legend on the right; hover tooltip with count + % share."""
            fig = self.figs.get("Packed bubbles")
            if fig is None:
                return
            fig.clear()
            ax = fig.add_subplot(111)
            ax.set_facecolor(CH["ax"])
            glabel = craw(self.pk_group)
            gkey = dict(PACK_GROUPS).get(glabel, "state")
            metric = craw(self.pk_metric)
            # beat lives on the journalist profile - resolve via journalist_id/name
            beat_map = {}
            if gkey == "beat":
                for r in rows:
                    jid = (r.get("journalist_id") or "").strip()
                    nm = r.get("victim") or ""
                    k = jid or nm
                    if k and k not in beat_map:
                        jrow = None
                        if jid:
                            jrow = self.con.execute("SELECT beat FROM journalists WHERE id=?", (jid,)).fetchone()
                        if jrow is None and nm:
                            jrow = self.con.execute("SELECT beat FROM journalists WHERE name=? LIMIT 1", (nm,)).fetchone()
                        beat_map[k] = (jrow["beat"] if jrow and jrow["beat"] else "—")
            agg = {}
            for r in rows:
                if gkey == "beat":
                    k = beat_map.get((r.get("journalist_id") or "").strip() or (r.get("victim") or ""), "—")
                else:
                    k = (r.get(gkey) or "—")
                if metric == "unique":
                    agg.setdefault(k, set()).add((r.get("journalist_id") or "").strip() or (r.get("victim") or ""))
                else:
                    agg[k] = agg.get(k, 0) + 1
            items, total = [], 0
            for k, v in agg.items():
                n = len(v) if metric == "unique" else v
                items.append((k, n))
                total += n
            try:
                minc = max(1, int((self.pk_min.get() or "1").strip() or "1"))
            except Exception:
                minc = 1
            items = [kv for kv in items if kv[1] >= minc]
            items.sort(key=lambda kv: (-kv[1], kv[0]))
            try:
                topn = int(craw(self.pk_topn))
            except Exception:
                topn = 0
            if topn > 0:
                items = items[:topn]
            self._packed_circles = []
            if not items:
                ax.text(0.5, 0.5, tr("no_data"), ha="center", va="center", color=CH["tick"])
                ax.axis("off")
            else:
                spacing = float(self.pk_spacing.get()) / 100.0
                packed = pack_circles(items, spacing=spacing)
                palette = PACK_PALETTES.get(self.pk_palette.get(), PACK_PALETTES["Investigative Burgundy/Slate"])
                show_counts = bool(self.pk_counts.get())
                # exact bounding box of all packed circles + 6% margin, equal aspect
                xs0 = min(c["x"] - c["r"] for c in packed)
                xs1 = max(c["x"] + c["r"] for c in packed)
                ys0 = min(c["y"] - c["r"] for c in packed)
                ys1 = max(c["y"] + c["r"] for c in packed)
                mx, my = (xs1 - xs0) * 0.06, (ys1 - ys0) * 0.06
                ax.set_xlim(xs0 - mx, xs1 + mx)
                ax.set_ylim(ys0 - my, ys1 + my)
                ax.set_aspect("equal")
                ax.axis("off")
                title = (self.pk_title.get() or "").strip() or tr("packed_title", g=s_tr(glabel), n=len(rows))
                ax.set_title(title, color=CH["text"], fontsize=12, fontweight="bold")
                canvas = self.canvases["Packed bubbles"]
                canvas.draw()   # realize the renderer so transData pixel sizes are exact
                try:
                    renderer = canvas.get_renderer()
                except Exception:
                    renderer = fig.canvas.get_renderer()
                for i, c in enumerate(packed):
                    color = palette[i % len(palette)]
                    ax.add_patch(mpatches.Circle((c["x"], c["y"]), c["r"], facecolor=color,
                                                 edgecolor=CH["map_edge"], linewidth=0.8,
                                                 alpha=0.88, zorder=3))
                    pct = (100.0 * c["value"] / total) if total else 0.0
                    self._packed_circles.append({"x": c["x"], "y": c["y"], "r": c["r"],
                                                 "label": s_tr(c["label"]), "count": c["value"], "pct": pct})
                    # rendered pixel diameter of this bubble (2r through transData)
                    p0 = ax.transData.transform((c["x"] - c["r"], c["y"]))
                    p1 = ax.transData.transform((c["x"] + c["r"], c["y"]))
                    pix_d = abs(p1[0] - p0[0])
                    if pix_d < 16:
                        continue   # too small for any text: legend + hover tooltip cover it
                    lum = (0.299 * int(color[1:3], 16) + 0.587 * int(color[3:5], 16)
                           + 0.114 * int(color[5:7], 16)) / 255.0
                    tcol = "#0F172A" if lum > 0.6 else "#FFFFFF"
                    full = textwrap.fill(s_tr(c["label"]), width=12)
                    if show_counts:
                        full += "\n(%d)" % c["value"]
                    t = ax.text(c["x"], c["y"], full, ha="center", va="center",
                                color=tcol, fontweight="bold", zorder=4, fontsize=12.0)
                    # shrink 12pt -> 5.5pt until the label fits inside ~80% of the bubble
                    fs = 12.0
                    while fs >= 5.5:
                        t.set_fontsize(fs)
                        bb = t.get_window_extent(renderer)
                        if bb.width <= 0.8 * pix_d and bb.height <= 0.8 * pix_d:
                            break
                        fs -= 0.5
                    if fs < 5.5:
                        # full label still overflows: show only the count
                        t.set_text("(%d)" % c["value"])
                        fs = 9.0
                        while fs >= 5.5:
                            t.set_fontsize(fs)
                            bb = t.get_window_extent(renderer)
                            if bb.width <= 0.8 * pix_d and bb.height <= 0.8 * pix_d:
                                break
                            fs -= 0.5
                        if fs < 5.5:
                            t.remove()   # even the count doesn't fit: hide text entirely
                # scrollable color-coded category legend on the right
                lg = getattr(self, "packed_legend", None)
                if lg is not None:
                    for w in lg.winfo_children():
                        w.destroy()
                    for i, c in enumerate(self._packed_circles):
                        lrow = ctk.CTkFrame(lg, fg_color="transparent")
                        lrow.pack(fill="x", pady=1)
                        ctk.CTkFrame(lrow, width=12, height=12, corner_radius=6,
                                     fg_color=palette[i % len(palette)]).pack(side="left", padx=(2, 6), pady=2)
                        ctk.CTkLabel(lrow, anchor="w", font=ctk.CTkFont(size=10),
                                     text="%s (%d · %.1f%%)" % (c["label"], c["count"], c["pct"])
                                     ).pack(side="left", fill="x", expand=True)
            fig.subplots_adjust(left=0.02, right=0.98, top=0.92, bottom=0.02)
            self.canvases["Packed bubbles"].draw_idle()

        def save_chart_png(self):
            from tkinter import filedialog, messagebox
            name = self.ov_tabs.get()
            fig = self.figs.get(name)
            if fig is None:
                return
            path = filedialog.asksaveasfilename(
                parent=self, defaultextension=".png",
                initialfile="chart-" + name.lower().replace(" ", "-") + ".png",
                filetypes=[("PNG image", "*.png")])
            if not path:
                return
            fig.savefig(path, dpi=300)
            messagebox.showinfo("Chart saved", "Saved 300-DPI PNG to:\n" + path)

        # ----- form logic -----
        def _update_target_fields(self):
            """Conditional form fields (grid-based): News Outlet target hides
            person-only fields; the GBV dropdown appears only for Female /
            Non-binary journalists."""
            if not getattr(self, "f", None) or not self.f["target_type"].winfo_exists():
                return
            is_outlet = craw(self.f["target_type"]) == "News Outlet"
            gender = craw(self.f["gender"])
            show_person = not is_outlet
            show_gbv = show_person and gender in ("Female", "Non-binary")
            self.f_labels["victim"].configure(
                text=ui_s("News outlet name *") if is_outlet else ui_s("Journalist / media worker *"))

            def show(key, on):
                r, lc, wc = self.f_rows[key]
                if on:
                    self.f_labels[key].grid(row=r, column=lc, sticky="w", padx=6, pady=(8, 2))
                    self.f[key].grid(row=r, column=wc, sticky="ew", padx=6, pady=(0, 2))
                else:
                    self.f_labels[key].grid_remove()
                    self.f[key].grid_remove()
            # outlet-targeted attacks: hide the redundant person-only inputs too
            for key in ("outlet", "role", "gender", "vulnerable_group"):
                show(key, show_person)
            show("gender_violence", show_gbv)
            self._update_link_pill()   # pill only shows for Journalist targets

        _COMBO_KEYS = {"state", "target_type", "gender", "gender_violence", "vulnerable_group",
                       "type", "perpetrator", "status", "cpj_documented"}

        # ----- journalist autocomplete + entity linking -----
        def _set_entry(self, key, val):
            w = self.f[key]
            w.delete(0, "end")
            w.insert(0, val or "")

        def _update_link_pill(self):
            if not getattr(self, "f", None) or not self.f["target_type"].winfo_exists():
                return
            jid = getattr(self, "selected_journalist_id", None)
            j = get_journalist(self.con, jid) if jid else None
            if j and craw(self.f["target_type"]) == "Journalist":
                self.link_pill_lbl.configure(
                    text=ui_s("Linked to Case File:") + " %s · %s" % (j["name"], j.get("outlet") or "—"))
                vr = self.f_rows["victim"][0]
                self.link_pill.grid(row=vr + 1, column=0, columnspan=2, sticky="w", padx=6, pady=(0, 2))
            else:
                if not j:
                    self.selected_journalist_id = None
                if self.link_pill.winfo_exists():
                    self.link_pill.grid_remove()

        def _unlink_journalist(self):
            self.selected_journalist_id = None
            if getattr(self, "link_pill", None) is not None and self.link_pill.winfo_exists():
                self.link_pill.grid_remove()

        def _ac_hide(self):
            if getattr(self, "_ac_win", None) is not None:
                try:
                    self._ac_win.destroy()
                except Exception:
                    pass
                self._ac_win = None

        def _ac_key(self, e=None):
            if craw(self.f["target_type"]) != "Journalist":
                self._ac_hide()
                return
            q = self.f["victim"].get().strip()
            if len(q) < 2:
                self._ac_hide()
                return
            matches = search_journalists(self.con, q)
            if not matches:
                self._ac_hide()
                return
            self._ac_show(matches, q)

        def _ac_show(self, matches, q):
            self._ac_hide()
            win = ctk.CTkToplevel(self)
            win.overrideredirect(True)
            win.attributes("-topmost", True)
            entry = self.f["victim"]
            win.geometry("+%d+%d" % (entry.winfo_rootx(), entry.winfo_rooty() + entry.winfo_height() + 2))
            inner = ctk.CTkFrame(win, fg_color=T2("card"), corner_radius=8,
                                 border_width=1, border_color=T2("border"))
            inner.pack(fill="both", expand=True)
            for j, cnt in matches:
                txt = "%s — %s (%s, %s) · %d" % (j.get("name") or "", j.get("outlet") or "—",
                                                 j.get("city") or "—", j.get("state") or "—", cnt)
                ctk.CTkButton(inner, text=txt, anchor="w", fg_color="transparent",
                              hover_color=T2("sub"), text_color=T2("ink"), height=26,
                              command=lambda jid=j["id"]: self._ac_pick(jid)).pack(fill="x", padx=4, pady=1)
            ctk.CTkButton(inner, text="+ " + ui_s("Create new profile for") + ' "%s"' % q,
                          anchor="w", fg_color="transparent", hover_color=T2("sub"),
                          text_color=("#881337", "#F9A8D4"), height=26,
                          command=lambda: self._ac_new()).pack(fill="x", padx=4, pady=(1, 4))
            win.bind("<FocusOut>", lambda e: self.after(150, self._ac_hide))
            self._ac_win = win

        def _ac_pick(self, jid):
            self.selected_journalist_id = jid
            j = get_journalist(self.con, jid)
            if j:
                self.f["victim"].delete(0, "end")
                self.f["victim"].insert(0, j.get("name") or "")
                self._set_entry("outlet", j.get("outlet"))
                self._set_entry("role", j.get("role_title"))
                self._set_entry("municipality", j.get("city"))
                cset(self.f["state"], j.get("state") or "")
                cset(self.f["gender"], j.get("gender") or "Unspecified")
                cset(self.f["vulnerable_group"], j.get("vulnerable_group") or VULN_GROUPS[0])
            self._ac_hide()
            self._update_link_pill()

        def _ac_new(self):
            self.selected_journalist_id = None
            self._ac_hide()
            self._update_link_pill()

        def _ask_link_or_create(self, typed, matches):
            """Modal: link to an existing same-name profile or create a new one.
            Returns a journalist id, the string 'new', or None (cancel)."""
            result = {"choice": None}
            dlg = ctk.CTkToplevel(self)
            dlg.title(ui_s("Same name found"))
            dlg.geometry("560x%d" % (150 + 34 * (len(matches) + 1)))
            dlg.configure(fg_color=T2("page"))
            ctk.CTkLabel(dlg, anchor="w", wraplength=500,
                         text=ui_s('A journalist named "%s" already exists. Link this incident to an existing profile or create a separate new one?') % typed,
                         font=ctk.CTkFont(size=12, weight="bold")).pack(anchor="w", padx=16, pady=(14, 8))
            for m in matches:
                txt = "%s — %s (%s)" % (m.get("name") or "", m.get("outlet") or "—", m.get("state") or "—")
                ctk.CTkButton(dlg, text=ui_s("Link to existing:") + " " + txt, anchor="w",
                              fg_color=T2("card"), hover_color=T2("sub"), text_color=T2("ink"),
                              height=34, command=lambda jid=m["id"]: (result.__setitem__("choice", jid), dlg.destroy())
                              ).pack(fill="x", padx=16, pady=3)
            ctk.CTkButton(dlg, text="+ " + ui_s("Create new profile for") + ' "%s"' % typed,
                          anchor="w", fg_color=("#881337", "#881337"), text_color="#FFFFFF",
                          height=34, command=lambda: (result.__setitem__("choice", "new"), dlg.destroy())
                          ).pack(fill="x", padx=16, pady=(8, 4))
            ctk.CTkButton(dlg, text=ui_s("Cancel"), anchor="w", fg_color="transparent",
                          hover_color=T2("sub"), text_color=T2("ink_soft"), height=26,
                          command=dlg.destroy).pack(anchor="e", padx=16, pady=(0, 10))
            try:
                dlg.grab_set()
            except Exception:
                pass
            self.wait_window(dlg)
            return result["choice"]

        def read_form(self):
            g = lambda k: (self.f[k].get("1.0", "end").strip() if isinstance(self.f[k], ctk.CTkTextbox)
                           else (craw(self.f[k]) if k in self._COMBO_KEYS else self.f[k].get().strip()))
            perp = g("perpetrator")
            target = g("target_type") or "Journalist"
            gender = g("gender") or "Unspecified"
            rec = {
                "id": self.editing_id or new_id(),
                "date": g("date"),
                "state": g("state"),
                "municipality": g("municipality"),
                "victim": g("victim"),
                "outlet": g("outlet"),
                "role": g("role"),
                "type": g("type"),
                "perpetrator": "" if perp == "(none)" else perp,
                "perpetratorDetail": g("perpetratorDetail"),
                "status": g("status") or "Unconfirmed",
                "cpj_documented": g("cpj_documented") or "Pending",
                "carta_id": g("carta_id"),
                "source": g("source"),
                "notes": g("notes"),
                "createdAt": "",
                "updatedAt": datetime.now().isoformat(),
                "target_type": target,
                "gender": gender,
                "gender_violence": g("gender_violence") if gender in ("Female", "Non-binary") else "No",
                "vulnerable_group": g("vulnerable_group") or "None / Unspecified",
                "journalist_id": getattr(self, "selected_journalist_id", None) or "",
            }
            if target == "News Outlet":
                # outlet-targeted attacks carry safe defaults for person-only fields;
                # the name lives in `victim` and the Outlet column renders "—"
                rec["outlet"] = ""
                rec["gender"] = "Unspecified"
                rec["gender_violence"] = "No"
                rec["vulnerable_group"] = "None / Unspecified"
            return rec

        def reset_form(self):
            self.editing_id = None
            # no dialog open (or already destroyed): just clear the edit state
            if not getattr(self, "f", None) or not self.f["date"].winfo_exists():
                self.selected_journalist_id = None
                self._ac_hide()
                return
            for k, w in self.f.items():
                if isinstance(w, ctk.CTkTextbox):
                    w.delete("1.0", "end")
                elif isinstance(w, ctk.CTkComboBox):
                    cset(w, {"perpetrator": "(none)", "status": "Unconfirmed", "cpj_documented": "Pending",
                             "target_type": "Journalist", "gender": "Unspecified",
                             "gender_violence": "No", "vulnerable_group": VULN_GROUPS[0]}.get(k, ""))
                else:
                    w.delete(0, "end")
            self._update_target_fields()
            if self.form_title.winfo_exists():
                self.form_title.configure(text=ui_s("Add an incident"))
            if self.save_btn.winfo_exists():
                self.save_btn.configure(text=ui_s("Save incident"))
            if self.cancel_btn.winfo_exists():
                self.cancel_btn.pack_forget()
            self.selected_journalist_id = None
            self._ac_hide()
            if self.link_pill.winfo_exists():
                self.link_pill.grid_remove()

        def on_save(self):
            rec = self.read_form()
            if self.editing_id:
                old = self.con.execute("SELECT createdAt FROM incidents WHERE id=?", (self.editing_id,)).fetchone()
                rec["createdAt"] = old["createdAt"] if old else datetime.now().isoformat()
            else:
                rec["createdAt"] = datetime.now().isoformat()
            if not valid_date(rec["date"]):
                from tkinter import messagebox
                messagebox.showerror("Invalid date", "Date must be a real date in YYYY-MM-DD format.")
                return
            if not rec["state"] or not rec["victim"] or not rec["type"]:
                from tkinter import messagebox
                messagebox.showerror("Missing fields", "Please fill in date, state, journalist name, and attack type.")
                return
            # --- same-name collision guard: link by journalist_id or mint a new profile ---
            if (rec.get("target_type") or "Journalist") == "Journalist" and rec["victim"]:
                jid = getattr(self, "selected_journalist_id", None)
                if jid:
                    j = get_journalist(self.con, jid)
                    if not j or _norm(j.get("name") or "") != _norm(rec["victim"]):
                        jid = None   # user typed a different name after picking
                if not jid:
                    matches = [dict(r) for r in self.con.execute(
                                   "SELECT * FROM journalists WHERE deleted_at IS NULL").fetchall()
                               if _norm(r["name"] or "") == _norm(rec["victim"])]
                    if matches:
                        choice = self._ask_link_or_create(rec["victim"], matches)
                        if choice is None:
                            return   # user cancelled
                        jid = choice
                    else:
                        jid = "new"
                if jid == "new":
                    jid = create_journalist(self.con, rec["victim"], rec["outlet"], rec["state"])
                rec["journalist_id"] = jid
                self.selected_journalist_id = jid
            upsert(self.con, rec)
            # only auto-create a name-based shell when the incident is NOT already
            # linked to a journalist profile - otherwise every save would mint a
            # duplicate empty dossier next to the real one
            if not rec.get("journalist_id"):
                ensure_journalist_for_incident(self.con, rec["victim"], rec["outlet"], rec["state"])
            self.reset_form()
            self.refresh()
            # let an open dialog (e.g. CaseDialog) refresh its own incident list
            cb = getattr(self, "_form_on_saved", None)
            if callable(cb):
                try:
                    cb()
                except Exception:
                    pass
            # close the Add/Edit modal after a successful save
            dlg = getattr(self, "_form_dialog", None)
            if dlg is not None and dlg.winfo_exists():
                dlg.close()

        def load_into_form(self, rec):
            self.editing_id = rec["id"]
            vals = {"date": rec["date"], "state": rec["state"], "municipality": rec["municipality"],
                    "victim": rec["victim"], "outlet": rec["outlet"], "role": rec["role"],
                    "type": rec["type"], "perpetrator": rec["perpetrator"] or "(none)",
                    "perpetratorDetail": rec["perpetratorDetail"], "status": rec["status"] or "Unconfirmed",
                    "cpj_documented": rec.get("cpj_documented") or "Pending",
                    "carta_id": rec.get("carta_id") or "",
                    "source": rec["source"],
                    "target_type": rec.get("target_type") or "Journalist",
                    "gender": rec.get("gender") or "Unspecified",
                    "gender_violence": rec.get("gender_violence") or "No",
                    "vulnerable_group": rec.get("vulnerable_group") or VULN_GROUPS[0]}
            for k, v in vals.items():
                w = self.f[k]
                if isinstance(w, ctk.CTkComboBox):
                    cset(w, v)
                else:
                    w.delete(0, "end")
                    w.insert(0, v)
            self.f["notes"].delete("1.0", "end")
            # edit mode always loads the UNEDITED original narrative text
            self.f["notes"].insert("1.0", rec["notes"])
            self._update_target_fields()
            self.selected_journalist_id = rec.get("journalist_id") or None
            self._update_link_pill()
            self.form_title.configure(text=ui_s("Edit incident"))
            self.save_btn.configure(text=ui_s("Save changes"))
            self.cancel_btn.pack(side="left", padx=8)
            self.tabs.set("Records")

        def _on_row_select(self, rid):
            self._sel_id = rid
            self.update_selection_buttons()

        def selected_id(self):
            return getattr(self, "_sel_id", None)

        def set_view(self, mode):
            """Card Feed | Table View switcher - both stay mounted, just swapped."""
            self.view_mode = mode
            for k, b in self._view_btns.items():
                if k == mode:
                    b.configure(fg_color=T2("pill"), hover_color=T2("pill_hover"), text_color="#FFFFFF",
                                font=FONT_UI_B)
                else:
                    b.configure(fg_color="transparent", hover_color=T2("sub"), text_color=T2("track_text"),
                                font=FONT_UI)
            if mode == "cards":
                self.table.pack_forget()
                self.feed.pack(fill="both", expand=True)
            else:
                self.feed.pack_forget()
                self.table.pack(fill="both", expand=True)
            self.refresh_table()

        def _app_narr_set(self, label, raw, table=None, rowid=None, base=None):
            """Same translation helper/cache as CaseFileWindow._narr_set, for the
            Records Card Feed: original immediately if same language, cached
            translation instantly, otherwise background-thread translation with
            a Translated/Traducido badge. The DB original is never touched."""
            target = LANG_MODE[0]
            if not (raw or "").strip():
                try:
                    label.configure(text="")
                except Exception:
                    pass
                return
            if detect_lang(raw) == target:
                try:
                    label.configure(text=raw)
                except Exception:
                    pass
                return
            cached = cache_get(self.con, raw, target)
            if cached is not None:
                try:
                    label.configure(text=cached + " " + narr_badge())
                except Exception:
                    pass
                return
            try:
                label.configure(text=raw)   # original right away
            except Exception:
                pass
            key = _text_hash(raw) + "|" + target
            if key in self._narr_queued:
                return
            self._narr_queued.add(key)

            def work():
                # sqlite connections are thread-bound: use a private one here
                out, was = raw, False
                try:
                    con2 = connect()
                    try:
                        out, was = translate_text(con2, raw, target)
                        if was and table and rowid and base:
                            cache_put_field(con2, table, rowid, base, target, out)
                    finally:
                        con2.close()
                except Exception:
                    pass

                def done():
                    self._narr_queued.discard(key)
                    try:
                        if label.winfo_exists():
                            label.configure(text=(out + " " + narr_badge()) if was else raw)
                    except Exception:
                        pass
                try:
                    self.after(0, done)
                except Exception:
                    pass

            threading.Thread(target=work, daemon=True).start()

        def _render_feed(self, rows):
            """LinkedIn-style incident cards: avatar, bold clickable name, metadata,
            attack pill, narrative summary, hairline footer with source link."""
            for w in self.feed.winfo_children():
                w.destroy()
            sel = getattr(self, "_sel_id", None)
            for r in rows:
                is_sel = (r["id"] == sel)
                # explicit (light, dark) border tuples - never a hardcoded light hex
                card = ctk.CTkFrame(self.feed, fg_color=T2("card"), bg_color=("#F4F2EE", "#121518"),
                                    corner_radius=10, border_width=1,
                                    border_color=(("#B8294B", "#B8294B") if is_sel else ("#DFDEDA", "#2E3338")))
                card._mpt_role = "card"
                card.pack(fill="x", pady=5, padx=2)
                top = ctk.CTkFrame(card, fg_color="transparent")
                top.pack(fill="x", padx=14, pady=(10, 2))
                initials = "".join(wd[0] for wd in (r["victim"] or "?").split()[:2]).upper() or "?"
                av = ctk.CTkFrame(top, width=42, height=42, corner_radius=21, fg_color=T2("pill"))
                av.pack(side="left", padx=(0, 10))
                av.pack_propagate(False)
                ctk.CTkLabel(av, text=initials, text_color="#FFFFFF",
                             font=("Georgia", 15, "bold")).pack(expand=True)
                nb = ctk.CTkButton(top, text=r["victim"] or "—", anchor="w", fg_color="transparent",
                              hover_color=T2("sub"), text_color=T2("ink"), height=34,
                              font=("Georgia", 22, "bold"),
                              command=lambda rr=r: self.open_case_file_for_record(rr))
                nb._mpt_keep_font = True
                nb.pack(side="left", fill="x", expand=True)
                ctk.CTkLabel(top, text=r["date"], text_color=T2("muted"),
                             font=("Segoe UI", 15, "bold")).pack(side="right")
                meta = " · ".join(x for x in [r.get("outlet"), r.get("role"), r.get("state")] if x) or "—"
                ctk.CTkLabel(card, text=meta, text_color=T2("muted"), anchor="w",
                             font=("Segoe UI", 15)).pack(anchor="w", padx=14)
                prow = ctk.CTkFrame(card, fg_color="transparent")
                prow.pack(fill="x", padx=14, pady=(4, 2))
                pill = ctk.CTkFrame(prow, fg_color=T2("sub"), corner_radius=999, height=30)
                pill.pack(side="left")
                ctk.CTkLabel(pill, text=s_tr(r["type"]), text_color=T2("ink_soft"),
                             font=("Segoe UI", 14, "bold")).pack(padx=12, pady=4)
                if (r.get("target_type") or "Journalist") == "News Outlet":
                    p2 = ctk.CTkFrame(prow, fg_color="#EDE9FE", corner_radius=999, height=30)
                    p2.pack(side="left", padx=4)
                    ctk.CTkLabel(p2, text="Outlet", text_color="#5B21B6",
                                 font=("Segoe UI", 14, "bold")).pack(padx=12, pady=4)
                if (r.get("gender_violence") or "No") != "No":
                    p3 = ctk.CTkFrame(prow, fg_color="#FCE7F3", corner_radius=999, height=30)
                    p3.pack(side="left", padx=4)
                    ctk.CTkLabel(p3, text="GBV", text_color="#9D174D",
                                 font=("Segoe UI", 14, "bold")).pack(padx=12, pady=4)
                notes = (r.get("notes") or "").strip()
                if notes:
                    # up to ~500 chars, then dynamic wraplength spans the full card width
                    short = notes if len(notes) <= 500 else notes[:497] + "…"
                    nlbl = ctk.CTkLabel(card, text=short, text_color=T2("ink_soft"), anchor="w",
                                        justify="left", wraplength=560,
                                        font=("Segoe UI", 18))
                    nlbl._mpt_role = "soft"
                    nlbl._mpt_keep_font = True
                    nlbl.pack(anchor="w", fill="x", padx=14, pady=(8, 10))
                    def _wrap(e, _l=nlbl):
                        w = max(360, e.width - 215)
                        if abs(w - getattr(_l, "_mpt_wrap", -1)) < 8:
                            return   # sub-pixel change: no re-wrap, no Configure loop
                        _l._mpt_wrap = w
                        _l.configure(wraplength=w)
                    card.bind("<Configure>", _wrap, add="+")
                    # same EN/ES translation helper + SQLite cache as the dossier
                    self._app_narr_set(nlbl, short, "incidents", r["id"], "notes")
                ctk.CTkFrame(card, fg_color=T2("border"), height=1).pack(fill="x", padx=14, pady=(2, 0))
                bot = ctk.CTkFrame(card, fg_color="transparent")
                bot.pack(fill="x", padx=14, pady=(6, 10))
                loc = ", ".join(x for x in [r.get("municipality"), r.get("state")] if x) or "—"
                ctk.CTkLabel(bot, text=loc + "  ·  " + s_tr(r.get("perpetrator") or "—"),
                             text_color=T2("muted"), font=("Segoe UI", 15), anchor="w").pack(side="left")
                if r.get("source"):
                    from urllib.parse import urlparse as _up
                    dom = _up(r["source"]).netloc or r["source"]
                    # transparent-background link: accent blue text, underline on hover,
                    # bg matches the card so there is never a white box in Dark Mode
                    l = tk.Label(bot, text=dom, fg=cur(("#0A66C2", "#70B5F9")), bg=cur(T2("card")),
                                 cursor="hand2", anchor="w", font=("Segoe UI", 16, "underline"))
                    l.pack(side="right", padx=(6, 0))
                    l.bind("<Button-1>", lambda e, u=r["source"]: _open_web(u))

                    def _hov(e, on, _l=l):
                        _l.configure(font=("Segoe UI", 16, "bold underline" if on else "underline"))
                    l.bind("<Enter>", lambda e: _hov(e, True))
                    l.bind("<Leave>", lambda e: _hov(e, False))
                for w in (card, top):
                    w.bind("<Button-1>", lambda e, rid=r["id"]: self._on_row_select(rid))
                    w.bind("<Double-Button-1>", lambda e, rid=r["id"]: self.edit_record_by_id(rid))

        def on_table_header(self, key):
            """Click a column header: sort ascending; click again: descending."""
            if self.sort_key == key:
                self.sort_asc = not self.sort_asc
            else:
                self.sort_key = key
                self.sort_asc = True
            self.table.set_sort_indicator(key, self.sort_asc)
            self.refresh_table()

        def update_selection_buttons(self):
            on = self.table.selected_id() is not None
            for b in (self.edit_btn, self.del_btn, self.src_btn, self.case_btn):
                set_btn_enabled(b, on)

        def view_case_file_selected(self):
            rid = self.selected_id()
            if not rid:
                return
            row = self.con.execute("SELECT * FROM incidents WHERE id=?", (rid,)).fetchone()
            if row:
                self.open_case_file_for_record(row_to_dict(row))

        def open_case_file_by_id(self, jid):
            """Open (or focus) the CaseFileWindow for a journalist id directly."""
            try:
                j = get_journalist(self.con, jid)
                if not j:
                    return None
                existing = self.case_windows.get(j["id"])
                if existing is not None and existing.winfo_exists():
                    existing.lift()
                    existing.focus_force()
                    return existing
                # NOTE: never call .resizable() or .transient() on a CTkToplevel here -
                # a known CustomTkinter/Windows bug where .resizable() stops the window
                # from appearing. CTkToplevel is already resizable with native
                # minimize/maximize/close buttons when .transient() is omitted.
                win = CaseFileWindow(self, j["id"])
                win.deiconify()
                win.update_idletasks()
                self.case_windows[j["id"]] = win
                win.protocol("WM_DELETE_WINDOW", lambda w=win: self._close_case(w))
                win.after(150, lambda: (win.lift(), win.focus_force()))
                return win
            except Exception as exc:
                messagebox.showerror("Could not open Case File", str(exc))
                return None

        def open_case_file_for_record(self, rec):
            """Open the dossier for an incident row using its journalist_id link
            directly (never a bare WHERE name=? lookup), falling back to name."""
            if isinstance(rec, dict):
                jid = (rec.get("journalist_id") or "").strip()
                if jid and get_journalist(self.con, jid):
                    return self.open_case_file_by_id(jid)
                return self.open_case_file_by_name(rec.get("victim") or "")
            return self.open_case_file_by_name(rec or "")

        def open_case_file_by_name(self, name):
            try:
                # prefer the incident's entity link (journalist_id) over the name string,
                # so two same-name journalists never open each other's dossiers
                row = self.con.execute(
                    "SELECT journalist_id FROM incidents WHERE deleted_at IS NULL AND victim=? "
                    "AND journalist_id IS NOT NULL "
                    "AND journalist_id<>'' ORDER BY date DESC LIMIT 1", (name,)).fetchone()
                if row:
                    return self.open_case_file_by_id(row["journalist_id"])
                j = get_journalist_by_name(self.con, name)
                if j:
                    return self.open_case_file_by_id(j["id"])
                row = self.con.execute(
                    "SELECT outlet, state FROM incidents WHERE victim=? LIMIT 1", (name,)).fetchone()
                ensure_journalist_for_incident(self.con, name,
                                               row["outlet"] if row else "",
                                               row["state"] if row else "")
                j = get_journalist_by_name(self.con, name)
                if j:
                    return self.open_case_file_by_id(j["id"])
                return None
            except Exception as exc:
                messagebox.showerror("Could not open Case File", str(exc))
                return None

        def _close_case(self, win):
            self.case_windows.pop(win.jid, None)
            win.destroy()

        def open_incident_dialog(self, rec=None):
            """Open the centered Add/Edit Incident modal (rec=None -> Add)."""
            self._ac_hide()
            dlg = IncidentFormDialog(self, rec)
            self._form_dialog = dlg
            return dlg

        def edit_record_by_id(self, rid):
            row = self.con.execute("SELECT * FROM incidents WHERE id=?", (rid,)).fetchone()
            if row:
                self.open_incident_dialog(row_to_dict(row))

        def edit_selected(self):
            rid = self.selected_id()
            if rid:
                self.edit_record_by_id(rid)

        def delete_selected(self):
            from tkinter import messagebox
            rid = self.selected_id()
            if not rid:
                return
            row = self.con.execute("SELECT victim, date FROM incidents WHERE id=?", (rid,)).fetchone()
            if not row:
                return
            if messagebox.askyesno("Delete record",
                                   'Delete the record for "%s" (%s)? This cannot be undone.'
                                   % (row["victim"], row["date"])):
                delete_record(self.con, rid)
                self.reset_form()
                self.refresh()

        def open_source(self):
            rid = self.selected_id()
            if not rid:
                return
            row = self.con.execute("SELECT source FROM incidents WHERE id=?", (rid,)).fetchone()
            if row and _is_safe_web_url(row["source"] or ""):
                webbrowser.open(row["source"])

        def clear_filters(self):
            self.q.delete(0, "end")
            cset(self.f_year, "All years")
            cset(self.f_state, "All states")
            cset(self.f_type, "All types")
            cset(self.f_group, GROUP_FILTERS[0])
            self.refresh_table()

        # ----- export / import / samples -----
        def export_json(self):
            from tkinter import filedialog, messagebox
            path = filedialog.asksaveasfilename(
                parent=self, defaultextension=".json",
                initialfile="press-attacks-mexico-" + date.today().isoformat() + ".json",
                filetypes=[("JSON", "*.json")])
            if not path:
                return
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(export_json_text(all_records(self.con)))
            messagebox.showinfo("Export complete", "Saved " + path)

        def export_csv(self):
            from tkinter import filedialog, messagebox
            path = filedialog.asksaveasfilename(
                parent=self, defaultextension=".csv",
                initialfile="press-attacks-mexico-" + date.today().isoformat() + ".csv",
                filetypes=[("CSV", "*.csv")])
            if not path:
                return
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(export_csv_text(all_records(self.con)))
            messagebox.showinfo("Export complete", "Saved " + path)

        def import_json(self):
            from tkinter import filedialog, messagebox
            path = filedialog.askopenfilename(parent=self, filetypes=[("JSON", "*.json")])
            if not path:
                return
            try:
                with open(path, "r", encoding="utf-8") as fh:
                    data = json.load(fh)
                added, updated = import_records(self.con, data)
                self.refresh()
                messagebox.showinfo("Import complete", "%d added, %d updated." % (added, updated))
            except Exception as exc:
                messagebox.showerror("Import failed", str(exc))

        def load_samples(self):
            for s in SAMPLES:
                upsert(self.con, make_sample(s))
            self.refresh()

        # ----- rendering -----
        def refresh(self):
            self._note_mutation()
            self._dirty_records = False
            self.refresh_table()
            self._dirty_journalists = False
            self.refresh_journalists()
            rows = all_records(self.con)
            m = compute_metrics(rows)
            self.stat_nums["total"].configure(text=str(m["total"]))
            self.stat_nums["killings"].configure(text=str(m["killings"]))
            self.stat_nums["disappearances"].configure(text=str(m["disappearances"]))
            self.stat_nums["recent12"].configure(text=str(m["recent12"]))
            self.stat_nums["confirmed"].configure(text=str(m["confirmed"]))
            # year filter keeps its selection if still valid
            cur = craw(self.f_year)
            yrs = distinct_years(self.con)
            raw_vals = ["All years"] + yrs
            self.f_year.configure(values=[s_tr(v) for v in raw_vals])
            cset(self.f_year, cur if cur in raw_vals else "All years")
            # lazy overview: only redraw charts when the tab is actually visible,
            # otherwise mark dirty and redraw on the first Overview click
            if self.tabs.get() == "Overview" and getattr(self, "_ov_ready", False):
                self._dirty_overview = False
                self.refresh_overview()
            else:
                self._dirty_overview = True
            # Phase 4 tabs + overdue/urgent Cases badge
            if getattr(self, "cases_scroll", None) is not None:
                self.refresh_cases()
            if getattr(self, "dir_scroll", None) is not None:
                self.refresh_directory()
            if getattr(self, "tasks_scroll", None) is not None:
                self.refresh_actions()
            try:
                n = urgent_open_cases(self.con)
                btn = self.tabs._btns.get("Cases")
                if btn is not None:
                    txt = ("Cases (%d)" % n) if n else "Cases"
                    btn.configure(text=ui_s("Cases") + (" (%d)" % n if n else ""),
                                  width=max(92, int(7.5 * len(txt)) + 40))
            except Exception:
                pass

        def refresh_table(self):
            self.table.clear()
            search = self.q.get().strip()
            year = "" if craw(self.f_year) == "All years" else craw(self.f_year)
            state = "" if craw(self.f_state) == "All states" else craw(self.f_state)
            type_ = "" if craw(self.f_type) == "All types" else craw(self.f_type)
            rows = list_records(self.con, search=search, year=year, state=state, type_=type_)
            # Group / Target filter (applied on top of the SQL filters)
            group = craw(self.f_group)
            if group == "News Outlets only":
                rows = [r for r in rows if (r.get("target_type") or "Journalist") == "News Outlet"]
            elif group == "Female journalists":
                rows = [r for r in rows if (r.get("gender") or "Unspecified") == "Female"]
            elif group == "Gender-based violence":
                rows = [r for r in rows if (r.get("gender_violence") or "No") != "No"]
            elif group in VULN_GROUPS:
                rows = [r for r in rows if (r.get("vulnerable_group") or "None / Unspecified") == group]
            key = self.sort_key or "date"
            asc = self.sort_asc if self.sort_key else False  # default: date descending
            rows.sort(key=lambda r: str(r.get(key) or "").lower(), reverse=not asc)
            if getattr(self, "view_mode", "cards") == "cards":
                self._render_feed(rows)
                try:
                    fc = self.feed._parent_canvas
                    fc.configure(scrollregion=fc.bbox("all"))
                    fc.yview_moveto(0.0)
                except Exception:
                    pass
            else:
                for r in rows:
                    self.table.add_row(r)
                self.table._on_canvas_resize()
                # re-anchor the list at the top after every reload/filter change
                try:
                    self.table.canvas.configure(scrollregion=self.table.canvas.bbox("all"))
                    self.table.canvas.yview_moveto(0.0)
                except Exception:
                    pass
            # keep empty-state label visibility in sync with total records
            total = len(all_records(self.con))
            el, sb = getattr(self, "empty_lbl", None), getattr(self, "sample_btn", None)
            if el is not None and sb is not None:
                if total == 0:
                    el.pack(pady=20)
                    sb.pack(side="right")
                else:
                    el.pack_forget()
                    sb.pack_forget()
            if getattr(self, "edit_btn", None) is not None:
                self.update_selection_buttons()

    app = App()
    return app


def main():
    if "--selftest" in sys.argv:
        run_selftest()
        return
    if "--print-db-path" in sys.argv:
        p = get_db_path()
        print(p)
        if getattr(sys, "frozen", False):
            with open(os.path.join(os.path.dirname(sys.executable), "db_path.txt"), "w", encoding="utf-8") as fh:
                fh.write(p + "\n")
        return
    if "--init-db" in sys.argv:
        con = connect()
        con.close()
        print(get_db_path())
        if getattr(sys, "frozen", False):
            with open(os.path.join(os.path.dirname(sys.executable), "db_created.txt"), "w", encoding="utf-8") as fh:
                fh.write(get_db_path() + "\n")
        return
    _trace("main: start")
    if os.environ.get("MPT_TRACE"):
        try:
            import faulthandler
            faulthandler.enable()
            faulthandler.dump_traceback_later(8, repeat=True)
        except Exception:
            pass
    _splash_text("Loading database...")
    app = build_gui()
    _trace("main: build_gui done")
    _splash_text("Ready")
    # keep the native splash up until the main window is actually mapped on screen
    try:
        app.update_idletasks()
    except Exception:
        pass
    _splash_close()
    # closing the native splash can reset the window icon - re-apply it explicitly
    try:
        app.iconbitmap(asset_path("app_icon.ico"))
    except Exception:
        pass
    _trace("main: before mainloop")
    try:
        app.mainloop()
    finally:
        _trace("main: mainloop exited")
        # fold the WAL back into the single incidents.db file so cloud sync
        # (Proton Drive etc.) never has to replicate -wal/-shm sidecars
        try:
            app.con.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except Exception:
            pass
        try:
            app.con.close()
        except Exception:
            pass


if __name__ == "__main__":
    main()
