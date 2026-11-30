"""
core/start_manager.py

Manages user-level home page data in data/user.db.
Tables: user_profile, pinned_projects, recent_projects, home_preferences
"""

import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine

# ── Paths ──────────────────────────────────────────────────────────────────────
def get_user_data_dir() -> str:
    """Per-user folder for the app's own files (user.db, profile.json).
    Always under AppData, even when the user picked a custom projects folder,
    and never inside the install folder, which is read-only for an
    all-users install. Resolved at call time so SafeChunkEngine is configured."""
    base_dir = Path(SafeChunkEngine.get_default_base_dir(ignore_custom=True)).parent
    data_dir = os.path.join(base_dir, "data")
    os.makedirs(data_dir, exist_ok=True)
    return data_dir


def get_user_db_path() -> str:
    """Path of the per-user SQLite file shared by start_manager, the WPI
    library and the custom material store (each uses its own tables).
    Checked on first use: a damaged file is renamed and a new one created; a
    folder that cannot be written gives a temporary file for this session.
    Either way the app starts, and db_problem says what happened."""
    try:
        wanted = os.path.join(get_user_data_dir(), "user.db")
    except OSError as e:
        wanted = None
        error = e
    if wanted in _checked:
        return _checked[wanted]
    if wanted is not None:
        try:
            _checked[wanted] = _open_checked(wanted)
            return _checked[wanted]
        except sqlite3.DatabaseError as e:
            error = e
            if not isinstance(e, sqlite3.OperationalError):   # damaged, not locked or read-only
                try:
                    moved = _move_aside(wanted)
                    _checked[wanted] = _open_checked(wanted)
                    _report_problem(
                        f"Your saved settings file was damaged and could not be read, so a new "
                        f"one was started. Pinned and recent projects, custom materials and WPI "
                        f"profiles were reset; your projects are not affected. The old file was "
                        f"kept as {os.path.basename(moved)}.", e)
                    return _checked[wanted]
                except (OSError, sqlite3.Error) as e2:
                    error = e2
    temp = _temp_db()
    _checked[wanted] = temp
    _report_problem(
        "The app cannot write to its data folder, so nothing you change this session "
        "will be saved, including new projects. Close the app and check that the disk "
        "is not full and that your user folder is not read-only.", error)
    return temp


# The checked database for each wanted path: the path itself, or a temporary
# file when it could not be used. Keyed by path so a changed folder is checked too.
_checked: dict = {}

# What went wrong with the user database this session, in words for the Home
# page banner; None when it is fine.
db_problem: str | None = None


def _quick_check(c: sqlite3.Connection) -> None:
    """Raise sqlite3.DatabaseError, on one line, if the file is damaged."""
    rows = [r[0] for r in c.execute("PRAGMA quick_check").fetchall()]
    if rows != ["ok"]:
        first = " ".join(str(rows[0]).split()) if rows else "no result"
        more = f" (and {len(rows) - 1} more)" if len(rows) > 1 else ""
        raise sqlite3.DatabaseError(f"quick_check: {first}{more}")


def _open_checked(path: str) -> str:
    """Check the database at *path* is not damaged, then create any missing
    tables. Returns *path*; raises sqlite3.DatabaseError.

    The first check opens the file read-only and ignores its journal files,
    so a damaged file is kept exactly as it was. Only when that check fails
    and journal files are present is it opened normally, which lets sqlite
    finish an interrupted save before checking again."""
    if os.path.isfile(path) and os.path.getsize(path) > 0:
        uri = Path(os.path.abspath(path)).as_uri() + "?mode=ro&immutable=1"
        c = sqlite3.connect(uri, uri=True)
        try:
            _quick_check(c)
        except sqlite3.DatabaseError:
            if not any(os.path.exists(path + x) for x in ("-journal", "-wal")):
                raise
            c.close()
            # sqlite may delete journal files it can't use; keep their bytes
            # so they can be put back and moved aside with a damaged file
            sides = {}
            for x in ("-journal", "-wal", "-shm"):
                try:
                    with open(path + x, "rb") as f:
                        sides[x] = f.read()
                except OSError:
                    pass
            try:
                c = sqlite3.connect(path)
                _quick_check(c)
            except sqlite3.DatabaseError:
                c.close()
                for x, data in sides.items():
                    if not os.path.exists(path + x):
                        try:
                            with open(path + x, "wb") as f:
                                f.write(data)
                        except OSError:
                            pass
                raise
        finally:
            c.close()
    c = sqlite3.connect(path)
    try:
        with c:
            _create_tables(c)
    finally:
        c.close()
    return path


def _move_aside(path: str) -> str:
    """Rename a damaged database to user.db.broken-<date>, with its journal
    files, so it can still be recovered. Returns the new name."""
    stamp = datetime.now().strftime("%Y-%m-%d")
    target = f"{path}.broken-{stamp}"
    if os.path.exists(target):
        target = f"{path}.broken-{datetime.now().strftime('%Y-%m-%d-%H%M%S')}"
    os.replace(path, target)
    for extra in ("-journal", "-wal", "-shm"):
        if os.path.exists(path + extra):
            try:
                os.replace(path + extra, target + extra)
            except OSError:
                pass
    return target


def _temp_db() -> str:
    """An empty database in the system temp folder, for this session only."""
    import atexit
    import tempfile
    fd, path = tempfile.mkstemp(prefix="3psLCCA-user-", suffix=".db")
    os.close(fd)
    _open_checked(path)

    def remove():
        try:
            os.remove(path)
        except OSError:
            pass
    atexit.register(remove)
    return path


def _report_problem(message: str, error) -> None:
    """Keep *message* for the Home banner and write one line to the session
    log. No traceback: the launcher would count it as a crash and ask the
    user to report it again on the next start."""
    global db_problem
    db_problem = message
    print(f"WARNING: user database: {type(error).__name__}: {error}. {message}",
          file=sys.stderr, flush=True)


def get_agency_profiles_path() -> str:
    """Path of the per-user JSON file holding saved agency profiles."""
    return os.path.join(get_user_data_dir(), "profile.json")


def _get_db_path() -> str:
    return get_user_db_path()


_RECENT_LIMIT = 15


def _now() -> str:
    return datetime.now().isoformat()


def _conn() -> sqlite3.Connection:
    path = _get_db_path()
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    return c


def _ensure_tables():
    """Create any missing tables (kept for callers; get_user_db_path already
    does this when it first checks the file)."""
    c = _conn()
    try:
        with c:
            _create_tables(c)
    finally:
        c.close()


def _create_tables(c: sqlite3.Connection):
    c.executescript("""
        CREATE TABLE IF NOT EXISTS user_profile (
            id          INTEGER PRIMARY KEY DEFAULT 1,
            display_name TEXT NOT NULL DEFAULT '',
            created_at  TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS pinned_projects (
            project_id  TEXT PRIMARY KEY,
            pinned_at   TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS recent_projects (
            project_id      TEXT PRIMARY KEY,
            last_opened_at  TEXT NOT NULL DEFAULT (datetime('now')),
            open_count      INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS home_preferences (
            key         TEXT PRIMARY KEY,
            value       TEXT,
            updated_at  TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS comparison_history (
            id              INTEGER PRIMARY KEY AUTOINCREMENT,
            compared_at     TEXT NOT NULL DEFAULT (datetime('now')),
            label           TEXT NOT NULL,
            project_ids     TEXT NOT NULL,
            project_names   TEXT NOT NULL,
            analysis_period INTEGER NOT NULL DEFAULT 0
        );
    """)
    # ── Schema migration: add is_starred (safe on existing installs) ──
    existing_cols = {
        row[1]
        for row in c.execute("PRAGMA table_info(comparison_history)")
    }
    if "is_starred" not in existing_cols:
        c.execute(
            "ALTER TABLE comparison_history "
            "ADD COLUMN is_starred INTEGER NOT NULL DEFAULT 0"
        )
    if "currency_settings" not in existing_cols:
        c.execute(
            "ALTER TABLE comparison_history "
            "ADD COLUMN currency_settings TEXT"
        )


# ── Bootstrap ──────────────────────────────────────────────────────────────────

# Nothing runs at import: get_user_db_path() checks the file on first use,
# so a damaged or unwritable database can no longer stop the app starting.


# ── User profile ──────────────────────────────────────────────────────────────

def get_profile() -> dict:
    with _conn() as c:
        row = c.execute("SELECT * FROM user_profile WHERE id = 1").fetchone()
        if row:
            return dict(row)
        return {}


def is_first_launch() -> bool:
    return not bool(get_profile())


def set_name(name: str):
    now = _now()
    with _conn() as c:
        c.execute("""
            INSERT INTO user_profile (id, display_name, created_at, updated_at)
            VALUES (1, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET display_name = excluded.display_name,
                                          updated_at   = excluded.updated_at
        """, (name.strip(), now, now))


# ── Recent projects ────────────────────────────────────────────────────────────

def record_open(project_id: str):
    now = _now()
    with _conn() as c:
        c.execute("""
            INSERT INTO recent_projects (project_id, last_opened_at, open_count)
            VALUES (?, ?, 1)
            ON CONFLICT(project_id) DO UPDATE
                SET last_opened_at = excluded.last_opened_at,
                    open_count     = open_count + 1
        """, (project_id, now))
        # Prune to RECENT_LIMIT
        c.execute("""
            DELETE FROM recent_projects WHERE project_id NOT IN (
                SELECT project_id FROM recent_projects
                ORDER BY last_opened_at DESC LIMIT ?
            )
        """, (_RECENT_LIMIT,))


def get_recent(limit: int = _RECENT_LIMIT) -> list[dict]:
    with _conn() as c:
        rows = c.execute("""
            SELECT project_id, last_opened_at, open_count
            FROM recent_projects
            ORDER BY last_opened_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]


# ── Pinned projects ────────────────────────────────────────────────────────────

def pin(project_id: str):
    with _conn() as c:
        c.execute("""
            INSERT OR IGNORE INTO pinned_projects (project_id, pinned_at)
            VALUES (?, ?)
        """, (project_id, _now()))


def unpin(project_id: str):
    with _conn() as c:
        c.execute("DELETE FROM pinned_projects WHERE project_id = ?", (project_id,))


def is_pinned(project_id: str) -> bool:
    with _conn() as c:
        row = c.execute(
            "SELECT 1 FROM pinned_projects WHERE project_id = ?", (project_id,)
        ).fetchone()
        return row is not None


def get_pinned() -> list[str]:
    with _conn() as c:
        rows = c.execute(
            "SELECT project_id FROM pinned_projects ORDER BY pinned_at DESC"
        ).fetchall()
        return [r["project_id"] for r in rows]


# ── Home preferences ───────────────────────────────────────────────────────────

def get_pref(key: str, default: str = "") -> str:
    with _conn() as c:
        row = c.execute(
            "SELECT value FROM home_preferences WHERE key = ?", (key,)
        ).fetchone()
        return row["value"] if row else default


def set_pref(key: str, value: str):
    with _conn() as c:
        c.execute("""
            INSERT INTO home_preferences (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value,
                                           updated_at = excluded.updated_at
        """, (key, value, _now()))


# ── Comparison history ─────────────────────────────────────────────────────────

def add_comparison(label: str, project_ids: list, project_names: list,
                   analysis_period: int = 0) -> int:
    """Record a confirmed comparison group. Returns the new row id."""
    with _conn() as c:
        cur = c.execute("""
            INSERT INTO comparison_history
                (compared_at, label, project_ids, project_names, analysis_period)
            VALUES (?, ?, ?, ?, ?)
        """, (_now(), label,
              json.dumps(project_ids), json.dumps(project_names),
              analysis_period))
        return cur.lastrowid


def get_comparison_history(limit: int = 100) -> list[dict]:
    """Return comparison history rows newest-first, with decoded JSON fields."""
    with _conn() as c:
        rows = c.execute("""
            SELECT id, compared_at, label, project_ids, project_names, analysis_period,
                   is_starred, currency_settings
            FROM comparison_history
            ORDER BY compared_at DESC
            LIMIT ?
        """, (limit,)).fetchall()
    result = []
    for row in rows:
        d = dict(row)
        d["project_ids"]   = json.loads(d["project_ids"])
        d["project_names"] = json.loads(d["project_names"])
        raw = d.get("currency_settings")
        try:
            d["currency_settings"] = json.loads(raw) if raw else None
        except ValueError:
            d["currency_settings"] = None
        result.append(d)
    return result


def set_comparison_currency(history_id: int, settings: dict | None):
    """Store (or clear) the currency-conversion settings of a history row."""
    with _conn() as c:
        c.execute(
            "UPDATE comparison_history SET currency_settings = ? WHERE id = ?",
            (json.dumps(settings) if settings else None, history_id),
        )


def delete_comparison(history_id: int):
    """Remove a comparison history row by id."""
    with _conn() as c:
        c.execute("DELETE FROM comparison_history WHERE id = ?", (history_id,))


def delete_all_comparisons():
    """Clear the entire comparison history table."""
    with _conn() as c:
        c.execute("DELETE FROM comparison_history")


def get_comparison_count() -> int:
    """Return the total number of saved comparison history rows."""
    with _conn() as c:
        row = c.execute("SELECT COUNT(*) FROM comparison_history").fetchone()
        return row[0] if row else 0


def star_comparison(history_id: int, starred: bool):
    """Set or clear the starred flag on a history row."""
    with _conn() as c:
        c.execute(
            "UPDATE comparison_history SET is_starred = ? WHERE id = ?",
            (1 if starred else 0, history_id),
        )


def rename_comparison(history_id: int, label: str):
    """Rename a comparison history entry."""
    with _conn() as c:
        c.execute(
            "UPDATE comparison_history SET label = ? WHERE id = ?",
            (label.strip(), history_id),
        )