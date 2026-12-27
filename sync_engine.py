"""Phase 3: two-way "Sync with Cloud" bridge between the local SQLite database
and the Supabase (PostgreSQL) backend shared with the mobile PWA.

Design notes:
- Pure standard library (urllib.request + json) so PyInstaller bundles it with
  ZERO new dependencies and the .exe does not grow.
- Credentials live in sync_config.json NEXT TO incidents.db (gitignored,
  chmod 600). Nothing is hardcoded here.
- Auth: Supabase Auth email/password -> JWT (required by the strict RLS
  policies: only authenticated users may read/write).
- Sync: last-write-wins per primary key, gated by a last_sync_at watermark
  stored in the local sync_meta table. Tombstones (soft deletes) travel as
  ordinary rows with deleted_at set, so deletions propagate both ways.
- All network work happens on a caller-provided background thread; this
  module never touches Tkinter.
"""

import json
import os
import sqlite3
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

# All synced tables and their primary keys (translation_cache is composite).
# Phase 4 (v3.0.0) adds case management / directory / action-queue tables.
TABLES = ["journalists", "incidents", "journalist_articles", "translation_cache",
          "support_cases", "case_logs", "contacts_journalists", "contacts_partners", "tasks"]
PKS = {
    "journalists": ("id",),
    "incidents": ("id",),
    "journalist_articles": ("id",),
    "translation_cache": ("source_hash", "target_lang"),
    "support_cases": ("id",),
    "case_logs": ("id",),
    "contacts_journalists": ("id",),
    "contacts_partners": ("id",),
    "tasks": ("id",),
}
CONFIG_KEYS = ("SUPABASE_URL", "SUPABASE_ANON_KEY", "SUPABASE_EMAIL", "SUPABASE_PASSWORD")


def now_iso():
    """ISO-8601 UTC timestamp with milliseconds, e.g. 2026-12-23T20:31:00.123Z."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def config_path_for(db_path):
    """sync_config.json lives next to incidents.db (gitignored, never committed)."""
    return os.path.join(os.path.dirname(os.path.abspath(db_path)), "sync_config.json")


def load_config(path):
    """Returns (cfg_dict, None) or (None, error_message). Reads with utf-8-sig.
    cfg_dict includes the 4 credentials plus "auto_sync" (bool, default True)."""
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            cfg = json.load(fh)
    except FileNotFoundError:
        return None, "No sync_config.json yet - use the sync settings dialog to enter your Supabase credentials."
    except Exception as exc:
        return None, "Could not read %s: %s" % (path, exc)
    missing = [k for k in CONFIG_KEYS if not (cfg.get(k) or "").strip()]
    if missing:
        return None, "Missing in sync_config.json: %s" % ", ".join(missing)
    out = {k: (cfg.get(k) or "").strip() for k in CONFIG_KEYS}
    out["auto_sync"] = bool(cfg.get("auto_sync", True))
    return out, None


def load_config_if_present(path):
    """Like load_config but returns (None, None) when the file is absent or
    incomplete - used by the silent startup auto-sync check."""
    cfg, err = load_config(path)
    if err:
        return None, None
    return cfg, None


def save_config(path, values):
    """Persist credentials (+ optional flags like auto_sync) to
    sync_config.json (0600 where supported). Extra keys are preserved."""
    old = {}
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            old = json.load(fh)
    except Exception:
        pass
    out = dict(old)
    for k in CONFIG_KEYS:
        out[k] = (values.get(k) or "").strip()
    if "auto_sync" in values:
        out["auto_sync"] = bool(values.get("auto_sync"))
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(out, fh, indent=2)
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o600)
    except Exception:
        pass


# --------------------------------------------------------------------------
# Minimal Supabase REST/Auth client over urllib (no third-party deps)
# --------------------------------------------------------------------------
def _request(url, method="GET", apikey="", token=None, payload=None, prefer=None, timeout=30):
    headers = {"Accept": "application/json", "apikey": apikey or ""}
    if token:
        headers["Authorization"] = "Bearer " + token
    data = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if prefer:
        headers["Prefer"] = prefer
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        body = resp.read()
    return json.loads(body.decode("utf-8")) if body else None


def authenticate(cfg):
    """Email/password sign-in -> access_token (JWT) required by RLS."""
    url = cfg["SUPABASE_URL"].rstrip("/") + "/auth/v1/token?grant_type=password"
    out = _request(url, method="POST", apikey=cfg["SUPABASE_ANON_KEY"],
                   payload={"email": cfg["SUPABASE_EMAIL"], "password": cfg["SUPABASE_PASSWORD"]})
    token = (out or {}).get("access_token")
    if not token:
        raise RuntimeError("Supabase auth failed: no access_token in response")
    return token


def rest_select_all(cfg, token, table, since=None):
    """GET /rest/v1/<table>?select=*  (optionally updated_at=gt.<since>)."""
    q = {"select": "*"}
    if since:
        q["updated_at"] = "gt." + since
    url = "%s/rest/v1/%s?%s" % (cfg["SUPABASE_URL"].rstrip("/"), table, urllib.parse.urlencode(q))
    rows = _request(url, apikey=cfg["SUPABASE_ANON_KEY"], token=token, timeout=60)
    return rows or []


def rest_upsert(cfg, token, table, rows):
    """POST /rest/v1/<table> with merge-duplicates (upsert on the PK)."""
    if not rows:
        return
    url = cfg["SUPABASE_URL"].rstrip("/") + "/rest/v1/" + table
    _request(url, method="POST", apikey=cfg["SUPABASE_ANON_KEY"], token=token,
             payload=rows, prefer="resolution=merge-duplicates,return=minimal", timeout=60)


# --------------------------------------------------------------------------
# Timestamp comparison (ISO-8601; falls back to lexicographic)
# --------------------------------------------------------------------------
def _parse_ts(v):
    if not v:
        return None
    try:
        dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)   # naive (legacy local) -> treat as UTC
        return dt
    except Exception:
        return None


def is_newer(a, b):
    """True when timestamp a is strictly newer than b."""
    da, db = _parse_ts(a), _parse_ts(b)
    if da is not None and db is not None:
        return da > db
    return str(a or "") > str(b or "")


def _pk_of(row, table):
    return tuple(row.get(k) for k in PKS[table])


# --------------------------------------------------------------------------
# Local SQLite helpers
# --------------------------------------------------------------------------
def get_last_sync(con):
    try:
        r = con.execute("SELECT v FROM sync_meta WHERE k='last_sync_at'").fetchone()
        return r["v"] if r else None
    except sqlite3.OperationalError:
        return None


def set_last_sync(con, value):
    con.execute("INSERT OR REPLACE INTO sync_meta (k, v) VALUES ('last_sync_at', ?)", (value,))
    con.commit()


def local_rows(con, table, since):
    cols = [r[1] for r in con.execute("PRAGMA table_info(%s)" % table).fetchall()]
    if since:
        rows = con.execute(
            "SELECT * FROM %s WHERE updated_at IS NOT NULL AND updated_at > ?" % table,
            (since,)).fetchall()
    else:
        rows = con.execute("SELECT * FROM %s" % table).fetchall()
    return [dict(r) for r in rows], cols


def local_write(con, table, row):
    """INSERT OR REPLACE a full row (all columns present in the remote dict)."""
    cols = [k for k in row.keys()]
    placeholders = ",".join("?" for _ in cols)
    con.execute(
        "INSERT OR REPLACE INTO %s (%s) VALUES (%s)" % (table, ",".join('"%s"' % c for c in cols), placeholders),
        tuple(row.get(c) for c in cols))


# --------------------------------------------------------------------------
# Per-table last-write-wins merge
# --------------------------------------------------------------------------
def sync_table(con, cfg, token, table, since):
    """Returns dict(pushed, pulled, skipped)."""
    remote = rest_select_all(cfg, token, table, since=since)
    local, _cols = local_rows(con, table, since)
    rmap = {_pk_of(r, table): r for r in remote}
    lmap = {_pk_of(r, table): r for r in local}

    to_push = []
    pulled = 0
    for pk, rrow in rmap.items():
        lrow = lmap.get(pk)
        if lrow is None or is_newer(rrow.get("updated_at"), lrow.get("updated_at")):
            # remote only, or remote newer -> take remote
            local_write(con, table, rrow)
            pulled += 1
    for pk, lrow in lmap.items():
        rrow = rmap.get(pk)
        if rrow is None or is_newer(lrow.get("updated_at"), rrow.get("updated_at")):
            # local only, or local newer -> push local
            lrow.setdefault("updated_at", now_iso())
            if not lrow.get("updated_at"):
                lrow["updated_at"] = now_iso()
            to_push.append(lrow)

    pushed = 0
    for i in range(0, len(to_push), 200):
        chunk = to_push[i:i + 200]
        rest_upsert(cfg, token, table, chunk)
        pushed += len(chunk)
    con.commit()
    return {"pushed": pushed, "pulled": pulled}


def run_sync(db_path, cfg_path, log=print):
    """Full two-way sync. Returns a summary dict. Raises on fatal errors.
    Must be called from a background thread (it performs network I/O)."""
    cfg, err = load_config(cfg_path)
    if err:
        raise RuntimeError(err)
    token = authenticate(cfg)
    con = sqlite3.connect(db_path, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.execute("PRAGMA busy_timeout=10000;")
        since = get_last_sync(con)
        sync_started = now_iso()          # watermark captured BEFORE pulling, so
        # anything changed during the sync is picked up next time
        per_table = {}
        errors = {}
        total_pushed = total_pulled = 0
        for table in TABLES:
            try:
                res = sync_table(con, cfg, token, table, since)
                per_table[table] = res
                total_pushed += res["pushed"]
                total_pulled += res["pulled"]
                log("[sync] %-22s pushed=%d pulled=%d" % (table, res["pushed"], res["pulled"]))
            except Exception as exc:
                # Graceful per-table failure: e.g. a Phase-4 table not yet created
                # in Supabase (404) must not crash the core incidents/journalists sync.
                msg = str(exc)
                if "404" in msg or "PGRST" in msg or "does not exist" in msg or "Not Found" in msg:
                    msg = ("table '%s' not found in Supabase (run supabase_schema.sql) - skipped"
                           % table)
                errors[table] = msg
                log("[sync] %-22s SKIPPED: %s" % (table, msg))
        # Advance the watermark ONLY when every table synced cleanly. If any
        # table was skipped (e.g. 404 before its SQL ran in Supabase), the
        # watermark must stay at the last fully-successful sync - otherwise rows
        # whose updated_at falls between the old watermark and now would be
        # filtered out by "updated_at > last_sync_at" and never pushed.
        if errors:
            log("[sync] errors present - keeping last_sync_at=%s" % (since or "(none)"))
        else:
            set_last_sync(con, sync_started)
        return {
            "ok": not errors,
            "pushed": total_pushed,
            "pulled": total_pulled,
            "per_table": per_table,
            "errors": errors,
            "last_sync_at": sync_started if not errors else since,
            "watermark_advanced": not errors,
            "first_sync": since is None,
        }
    finally:
        con.close()
