"""Black-box tests for the user database check in start_manager.

Written from the spec only: get_user_db_path() checks user.db on first use,
moves a damaged file aside, falls back to a temporary database when the
folder cannot be used, and records what happened in sm.db_problem.
"""
import datetime
import os
import re
import sqlite3
import subprocess
import sys
import tempfile

import pytest

import three_ps_lcca_gui.core.start_manager as sm

REQUIRED_TABLES = {"user_profile", "pinned_projects", "recent_projects",
                   "home_preferences", "compare_history"}
WARN_PREFIX = "WARNING: user database:"
TODAY = datetime.date.today().strftime("%Y-%m-%d")


# ── fixtures / helpers ───────────────────────────────────────────────────────

@pytest.fixture
def data_dir(tmp_path):
    d = tmp_path / "data"
    d.mkdir()
    return d


@pytest.fixture(autouse=True)
def _isolate(monkeypatch, data_dir):
    monkeypatch.setattr(sm, "_checked", {})
    monkeypatch.setattr(sm, "db_problem", None)
    monkeypatch.setattr(sm, "get_user_data_dir", lambda: str(data_dir))
    temp_before = set(os.listdir(tempfile.gettempdir()))
    yield
    sm._checked.clear()
    sm.db_problem = None
    # Remove temp databases this test created.
    tmp = tempfile.gettempdir()
    for name in set(os.listdir(tmp)) - temp_before:
        p = os.path.join(tmp, name)
        if os.path.isfile(p) and ("db" in name.lower()):
            try:
                os.remove(p)
            except OSError:
                pass


def tables(path):
    con = sqlite3.connect(path)
    try:
        return {r[0] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
    finally:
        con.close()


def quick_check(path):
    con = sqlite3.connect(path)
    try:
        return con.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        con.close()


def warnings(text):
    return [l for l in text.splitlines() if l.startswith(WARN_PREFIX)]


def assert_one_clean_warning(capfd):
    err = capfd.readouterr().err
    assert len(warnings(err)) == 1, err
    assert "Traceback (most recent call last):" not in err
    return err


def is_in_tempdir(path):
    tmp = os.path.normcase(os.path.realpath(tempfile.gettempdir()))
    p = os.path.normcase(os.path.realpath(path))
    return os.path.commonpath([tmp, p]) == tmp


def make_big_db(path, rows=2000):
    con = sqlite3.connect(path)
    con.execute("PRAGMA page_size=4096")
    con.execute("CREATE TABLE big (id INTEGER PRIMARY KEY, txt TEXT)")
    con.executemany("INSERT INTO big (txt) VALUES (?)",
                    [("x" * 200 + str(i),) for i in range(rows)])
    con.execute("CREATE INDEX big_txt ON big(txt)")
    con.commit()
    con.close()


def corrupt_middle(path):
    size = os.path.getsize(path)
    assert size > 4096 * 20
    with open(path, "r+b") as f:
        f.seek(4096 * 3)
        f.write(b"\xde\xad\xbe\xef" * (4096 * 8 // 4))


def assert_temp_fallback(path, data_dir):
    assert is_in_tempdir(path), path
    assert os.path.normcase(os.path.dirname(os.path.abspath(path))) != \
        os.path.normcase(str(data_dir))
    assert REQUIRED_TABLES <= tables(path)
    assert quick_check(path) == "ok"
    assert sm.db_problem
    low = sm.db_problem.lower()
    assert "sav" in low and "session" in low, sm.db_problem


# ── 1. missing / healthy ─────────────────────────────────────────────────────

def test_missing_file_creates_db_with_tables(data_dir, capfd):
    path = sm.get_user_db_path()
    assert os.path.normcase(os.path.abspath(path)) == \
        os.path.normcase(str(data_dir / "user.db"))
    assert os.path.isfile(path)
    assert REQUIRED_TABLES <= tables(path)
    assert sm.db_problem is None
    assert warnings(capfd.readouterr().err) == []


def test_comparison_history_columns(data_dir):
    path = sm.get_user_db_path()
    con = sqlite3.connect(path)
    cols = {r[1] for r in con.execute("PRAGMA table_info(compare_history)")}
    con.close()
    assert {"is_starred", "currency_settings"} <= cols


def test_old_comparison_table_is_ignored(data_dir):
    """A user.db from before has comparison_history with required names and a
    title holding them: a new comparison still saves, and History lists only
    the new one."""
    con = sqlite3.connect(data_dir / "user.db")
    con.execute("""CREATE TABLE comparison_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, compared_at TEXT NOT NULL,
        label TEXT NOT NULL, project_ids TEXT NOT NULL,
        project_names TEXT NOT NULL, analysis_period INTEGER NOT NULL)""")
    con.execute("INSERT INTO comparison_history VALUES "
                "(1, '2026-01-01', 'Old A · Old B', '[\"a\",\"b\"]', '[\"Old A\",\"Old B\"]', 0)")
    con.commit()
    con.close()

    hid = sm.add_comparison(["c", "d"], 0)
    hist = sm.get_comparison_history()
    assert [(h["id"], h["project_ids"], h["label"]) for h in hist] == \
        [(hid, ["c", "d"], "")]


def test_healthy_db_keeps_rows_and_gets_tables(data_dir, capfd):
    db = data_dir / "user.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE keepme (v TEXT)")
    con.execute("INSERT INTO keepme VALUES ('hello')")
    con.commit()
    con.close()

    path = sm.get_user_db_path()
    assert os.path.normcase(path) == os.path.normcase(str(db))
    assert sm.db_problem is None
    assert REQUIRED_TABLES <= tables(path)
    con = sqlite3.connect(path)
    assert con.execute("SELECT v FROM keepme").fetchall() == [("hello",)]
    con.close()
    assert not [n for n in os.listdir(data_dir) if "broken" in n]
    assert warnings(capfd.readouterr().err) == []


def test_healthy_db_keeps_app_data_across_restart(data_dir):
    sm.get_user_db_path()
    sm.pin("proj-1")
    sm.set_pref("k", "v")
    sm._checked.clear()  # simulate a new session
    sm.get_user_db_path()
    assert sm.is_pinned("proj-1")
    assert sm.get_pref("k") == "v"
    assert sm.db_problem is None


def test_zero_byte_file_is_healthy(data_dir, capfd):
    db = data_dir / "user.db"
    db.write_bytes(b"")
    path = sm.get_user_db_path()
    assert os.path.normcase(path) == os.path.normcase(str(db))
    assert sm.db_problem is None
    assert REQUIRED_TABLES <= tables(path)
    assert not [n for n in os.listdir(data_dir) if "broken" in n]
    assert warnings(capfd.readouterr().err) == []


# ── 2. damaged ───────────────────────────────────────────────────────────────

def test_text_file_is_moved_aside(data_dir, capfd):
    db = data_dir / "user.db"
    junk = b"this is not a database\n" * 50
    db.write_bytes(junk)

    path = sm.get_user_db_path()
    broken = data_dir / f"user.db.broken-{TODAY}"
    assert broken.read_bytes() == junk
    assert os.path.normcase(path) == os.path.normcase(str(db))
    assert REQUIRED_TABLES <= tables(path)
    assert quick_check(path) == "ok"
    assert sm.db_problem
    assert broken.name in sm.db_problem
    assert "project" in sm.db_problem.lower()
    assert_one_clean_warning(capfd)


def _check_corrupted_middle(data_dir, capfd):
    db = data_dir / "user.db"
    make_big_db(str(db))
    corrupt_middle(str(db))
    # Make sure the corruption is real for sqlite.
    try:
        assert quick_check(str(db)) != "ok"
    except sqlite3.DatabaseError:
        pass
    original = db.read_bytes()

    path = sm.get_user_db_path()
    broken = data_dir / f"user.db.broken-{TODAY}"
    assert broken.exists()
    assert os.path.normcase(path) == os.path.normcase(str(db))
    assert quick_check(path) == "ok"
    assert REQUIRED_TABLES <= tables(path)
    assert "big" not in tables(path)
    assert sm.db_problem and broken.name in sm.db_problem
    assert "Traceback (most recent call last):" not in capfd.readouterr().err
    return original


def test_corrupted_middle_pages_detected(data_dir, capfd):
    _check_corrupted_middle(data_dir, capfd)


def test_corrupted_middle_pages_bytes_preserved(data_dir, capfd):
    original = _check_corrupted_middle(data_dir, capfd)
    broken = data_dir / f"user.db.broken-{TODAY}"
    assert broken.read_bytes() == original


def test_corrupted_middle_pages_single_line_warning(data_dir, capfd):
    db = data_dir / "user.db"
    make_big_db(str(db))
    corrupt_middle(str(db))
    sm.get_user_db_path()
    err = capfd.readouterr().err
    lines = [l for l in err.splitlines() if l.strip()]
    assert len(lines) == 1, err
    assert lines[0].startswith(WARN_PREFIX)
    assert "\n" not in (sm.db_problem or "")


def test_broken_name_taken_uses_time_suffix(data_dir, capfd):
    taken = data_dir / f"user.db.broken-{TODAY}"
    taken.write_bytes(b"older broken file")
    db = data_dir / "user.db"
    junk = b"garbage garbage garbage" * 10
    db.write_bytes(junk)

    path = sm.get_user_db_path()
    assert taken.read_bytes() == b"older broken file"
    pat = re.compile(r"^user\.db\.broken-" + re.escape(TODAY) + r"-\d{6}$")
    new = [n for n in os.listdir(data_dir) if pat.match(n)]
    assert len(new) == 1, os.listdir(data_dir)
    assert (data_dir / new[0]).read_bytes() == junk
    assert new[0] in sm.db_problem
    assert REQUIRED_TABLES <= tables(path)
    assert_one_clean_warning(capfd)


def test_journal_files_move_with_db(data_dir, capfd):
    db = data_dir / "user.db"
    db.write_bytes(b"not sqlite at all" * 20)
    sides = {"-journal": b"J" * 100, "-wal": b"W" * 100, "-shm": b"S" * 100}
    for suf, data in sides.items():
        (data_dir / f"user.db{suf}").write_bytes(data)

    sm.get_user_db_path()
    base = f"user.db.broken-{TODAY}"
    assert (data_dir / base).exists()
    for suf, data in sides.items():
        moved = data_dir / f"{base}{suf}"
        assert moved.exists(), os.listdir(data_dir)
        assert moved.read_bytes() == data
        old = data_dir / f"user.db{suf}"
        assert not old.exists() or old.read_bytes() != data
    assert_one_clean_warning(capfd)


# ── 3. unusable → temp database ──────────────────────────────────────────────

def test_user_db_is_a_directory(data_dir, capfd):
    (data_dir / "user.db").mkdir()
    (data_dir / "user.db" / "inside.txt").write_text("keep")
    path = sm.get_user_db_path()
    assert_temp_fallback(path, data_dir)
    assert (data_dir / "user.db").is_dir()
    assert (data_dir / "user.db" / "inside.txt").read_text() == "keep"
    assert_one_clean_warning(capfd)


def test_folder_cannot_be_created(tmp_path, monkeypatch, capfd):
    blocker = tmp_path / "afile"
    blocker.write_text("i am a file")
    bad = blocker / "sub"
    monkeypatch.setattr(sm, "get_user_data_dir", lambda: str(bad))
    path = sm.get_user_db_path()
    assert_temp_fallback(path, bad)
    assert blocker.read_text() == "i am a file"
    assert_one_clean_warning(capfd)


@pytest.mark.parametrize("exc", [PermissionError, OSError])
def test_get_user_data_dir_raises(monkeypatch, capfd, data_dir, exc):
    def boom():
        raise exc("no access")
    monkeypatch.setattr(sm, "get_user_data_dir", boom)
    path = sm.get_user_db_path()
    assert_temp_fallback(path, data_dir)
    assert_one_clean_warning(capfd)


def test_locked_db_falls_back(data_dir, capfd):
    db = data_dir / "user.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE keepme (v TEXT)")
    con.execute("INSERT INTO keepme VALUES ('x')")
    con.commit()
    original = db.read_bytes()
    con.isolation_level = None
    con.execute("BEGIN EXCLUSIVE")
    try:
        path = sm.get_user_db_path()
    finally:
        con.execute("ROLLBACK")
        con.close()
    assert_temp_fallback(path, data_dir)
    assert db.read_bytes() == original
    assert not [n for n in os.listdir(data_dir) if "broken" in n]
    assert_one_clean_warning(capfd)


def test_rename_fails_for_damaged_file(data_dir, monkeypatch, capfd):
    db = data_dir / "user.db"
    junk = b"not a database " * 30
    db.write_bytes(junk)
    real_replace, real_rename = os.replace, os.rename

    def guarded(real):
        def f(src, dst, *a, **k):
            if "user.db" in os.fspath(src):
                raise PermissionError("in use")
            return real(src, dst, *a, **k)
        return f
    with monkeypatch.context() as m:
        m.setattr(os, "replace", guarded(real_replace))
        m.setattr(os, "rename", guarded(real_rename))
        path = sm.get_user_db_path()
    assert_temp_fallback(path, data_dir)
    assert db.read_bytes() == junk
    assert not [n for n in os.listdir(data_dir) if "broken" in n]
    assert_one_clean_warning(capfd)


def test_app_functions_work_after_fallback(data_dir):
    (data_dir / "user.db").mkdir()
    path = sm.get_user_db_path()
    assert is_in_tempdir(path)

    sm.pin("p1")
    assert sm.is_pinned("p1")
    assert "p1" in sm.get_pinned()
    sm.unpin("p1")
    assert not sm.is_pinned("p1")

    sm.record_open("p2")
    assert any("p2" in str(r.values()) for r in sm.get_recent())

    sm.set_pref("theme", "dark")
    assert sm.get_pref("theme") == "dark"
    assert sm.get_pref("missing", "dflt") == "dflt"

    sm.set_name("Tester")
    assert "Tester" in str(sm.get_profile())

    hid = sm.add_comparison(["a", "b"], 10)
    sm.star_comparison(hid, True)
    sm.rename_comparison(hid, "cmp2")
    sm.set_comparison_currency(hid, {"code": "INR"})
    hist = sm.get_comparison_history()
    assert sm.get_comparison_count() == 1
    assert "cmp2" in str(hist)
    assert hist[0]["project_ids"] == ["a", "b"] and "project_names" not in hist[0]
    sm.delete_comparison(hid)
    assert sm.get_comparison_count() == 0

    # Everything went into the temp database, nothing into the data folder.
    assert (data_dir / "user.db").is_dir()
    assert list((data_dir / "user.db").iterdir()) == []


# ── caching and the single warning ───────────────────────────────────────────

def test_result_cached_healthy(data_dir):
    first = sm.get_user_db_path()
    # Damage the file; a cached result must not recheck it.
    with open(first, "wb") as f:
        f.write(b"now garbage" * 20)
    assert sm.get_user_db_path() == first
    assert sm.db_problem is None
    assert not [n for n in os.listdir(data_dir) if "broken" in n]


def test_damage_warns_once(data_dir, capfd):
    (data_dir / "user.db").write_bytes(b"junk" * 100)
    a = sm.get_user_db_path()
    msg = sm.db_problem
    b = sm.get_user_db_path()
    c = sm.get_user_db_path()
    assert a == b == c
    assert sm.db_problem == msg
    assert_one_clean_warning(capfd)
    assert len([n for n in os.listdir(data_dir) if "broken" in n]) == 1


def test_fallback_warns_once_same_temp(data_dir, capfd):
    (data_dir / "user.db").mkdir()
    a = sm.get_user_db_path()
    b = sm.get_user_db_path()
    assert a == b
    assert_one_clean_warning(capfd)


def test_cache_is_per_folder(tmp_path, monkeypatch, data_dir):
    p1 = sm.get_user_db_path()
    other = tmp_path / "other"
    other.mkdir()
    monkeypatch.setattr(sm, "get_user_data_dir", lambda: str(other))
    p2 = sm.get_user_db_path()
    assert os.path.normcase(p2) == os.path.normcase(str(other / "user.db"))
    assert p1 != p2
    assert (other / "user.db").exists()


def test_warning_is_a_single_line(data_dir, capfd):
    (data_dir / "user.db").write_bytes(b"junk\n" * 100)
    sm.get_user_db_path()
    err = capfd.readouterr().err
    lines = [l for l in err.splitlines() if l.strip()]
    assert len(lines) == 1, err
    assert lines[0].startswith(WARN_PREFIX)


# ── import has no disk side effects ──────────────────────────────────────────

def test_fresh_import_touches_no_files(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = dict(os.environ)
    for k in ("APPDATA", "LOCALAPPDATA", "USERPROFILE", "HOME",
              "XDG_DATA_HOME", "XDG_CONFIG_HOME"):
        env[k] = str(home)
    src = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "src")
    env["PYTHONPATH"] = src + os.pathsep + env.get("PYTHONPATH", "")
    code = (
        "import os, sys\n"
        "import three_ps_lcca_gui.core.start_manager as sm\n"
        "home = sys.argv[1]\n"
        "found = [os.path.join(r, n) for r, ds, fs in os.walk(home) "
        "for n in ds + fs]\n"
        "print('FOUND', found)\n"
        "print('CHECKED', sm._checked, 'PROBLEM', sm.db_problem)\n"
    )
    r = subprocess.run([sys.executable, "-c", code, str(home)],
                       capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    assert "FOUND []" in r.stdout, r.stdout
    assert "CHECKED {} PROBLEM None" in r.stdout, r.stdout
    assert WARN_PREFIX not in r.stderr


# ── UI banner ────────────────────────────────────────────────────────────────

@pytest.fixture
def qapp():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    return QApplication.instance() or QApplication([])


@pytest.fixture
def page(qapp):
    from PySide6.QtWidgets import QWidget
    from three_ps_lcca_gui.gui.components.home_page import HomePage
    p = HomePage.__new__(HomePage)
    QWidget.__init__(p)
    yield p
    p.deleteLater()


def test_banner_none_without_problem(page):
    sm.db_problem = None
    assert page._make_db_banner() is None


def test_banner_shows_message_and_report_button(page, monkeypatch):
    from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QMessageBox
    import three_ps_lcca_gui.gui.components.home_page as hp
    for name in ("information", "warning", "critical", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(lambda *a, **k: None))
    calls = []
    monkeypatch.setattr(hp, "report_running_session",
                        lambda *a, **k: calls.append((a, k)))
    msg = "user.db was damaged; kept as user.db.broken-X. Projects are not affected."
    sm.db_problem = msg

    w = page._make_db_banner()
    assert w is not None
    frames = [f for f in ([w] + w.findChildren(QFrame))
              if isinstance(f, QFrame) and f.objectName() == "warnBox"]
    assert frames
    labels = w.findChildren(QLabel)
    assert any(msg in l.text() for l in labels), [l.text() for l in labels]
    btns = [b for b in w.findChildren(QPushButton)
            if b.text().replace("&", "") == "Report a Problem"]
    assert len(btns) == 1
    btns[0].click()
    assert len(calls) == 1
