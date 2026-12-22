"""Simulations of real-world .lock behaviour for SafeChunkEngine: sync clients
(OneDrive, Dropbox) putting back, holding or copying the lock, another
computer, a second instance, and reset_access taking a project over.

Every test runs in pytest's tmp_path; nothing touches real projects or the screen.
"Another process" is simulated by giving engine A the lock text of a live process
that is not this one (the parent shell), since the tests run in one process.
Faults are checked by code and level, never by message text.
"""
import ctypes
import os
import socket
import time

import psutil
import pytest

from three_ps_lcca_gui.core import safechunk_engine as sc
from three_ps_lcca_gui.core.safechunk_engine import (
    Fault, FaultCode, FaultLevel, SafeChunkEngine,
)

if os.name == "nt":
    from ctypes import wintypes
    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateFileW.restype = wintypes.HANDLE
    _k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.HANDLE]


def hold_exclusive(path):
    """Opens path with share mode 0, as a sync client scanning a file can: no
    other open (read, write or delete) succeeds until release()."""
    h = _k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    if h == wintypes.HANDLE(-1).value:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return h


def release(h):
    _k32.CloseHandle(h)


KW = dict(debounce_delay=999, force_save_delay=999)
HOST = socket.gethostname()
DEAD_LOCK = f"PID: 999999\nCREATED: 1.0\nHOST: {HOST}\n"


def codes(faults):
    assert all(isinstance(f, Fault) for f in faults)
    return [(f.level, f.code) for f in faults]


def new_engine(base, faults):
    return SafeChunkEngine("p", base_dir=str(base), on_fault=faults.append, **KW)


def open_(base, faults, reset=False):
    fn = SafeChunkEngine.reset_access if reset else SafeChunkEngine.open
    return fn("p", base_dir=str(base), on_fault=faults.append, **KW)


def as_other_process(engine, base):
    """Makes engine look like it runs in another live process on this PC."""
    pp = psutil.Process(os.getppid())
    engine._my_lock = f"PID: {pp.pid}\nCREATED: {pp.create_time()}\nHOST: {HOST}\n"
    (base / "p" / ".lock").write_text(engine._my_lock, encoding="utf-8")


def make_project(base):
    f = []
    e = new_engine(base, f)
    e.stage_update({"v": "saved"}, "c")
    assert e.force_sync()
    e.detach()
    return base / "p"


# 1 ─────────────────────────────────────────────────────────────────────────
def test_sync_restores_old_lock_after_close(tmp_path):
    """OneDrive/Dropbox put back an older copy of a deleted file (sync restore of
    a file deleted locally while the cloud copy was newer; OneDrive 'Restore your
    OneDrive' / file versioning). A dead PID on this PC is free: open works."""
    proj = make_project(tmp_path)
    (proj / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert st == "SUCCESS" and codes(f) == []
    e.detach()


def test_sync_restores_old_lock_while_open(tmp_path):
    """Same sync restore, but while the project is open: not a take-over; the
    next save rewrites our lock and the next open works."""
    make_project(tmp_path)
    f = []
    e, st = open_(tmp_path, f)
    (tmp_path / "p" / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    e.stage_update({"v": "new"}, "c")
    assert e.force_sync() is True
    assert codes(f) == []
    assert (tmp_path / "p" / ".lock").read_text(encoding="utf-8") == e._my_lock
    e.detach()
    f2 = []
    e2, st2 = open_(tmp_path, f2)
    assert st2 == "SUCCESS" and codes(f2) == []
    assert e2.read_chunk("c")["data"] == {"v": "new"}
    e2.detach()


# 2 ─────────────────────────────────────────────────────────────────────────
@pytest.mark.skipif(os.name != "nt", reason="Windows share modes")
def test_sync_client_holds_lock(tmp_path):
    """A sync client or antivirus opens the file without share flags while it
    hashes/uploads it (Windows sharing violation, ERROR_SHARING_VIOLATION 32;
    OneDrive/Dropbox 'file in use' reports). Open waits ~3 s then E110; once
    released, open works."""
    proj = make_project(tmp_path)
    (proj / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    h = hold_exclusive(proj / ".lock")
    try:
        f = []
        t = time.monotonic()
        e, st = open_(tmp_path, f)
        assert time.monotonic() - t >= 2.5
        assert e is None and st == "LOCK_BUSY"
        assert codes(f) == [(FaultLevel.ERROR, FaultCode.LOCK_FILE_BUSY)]
    finally:
        release(h)
    f2 = []
    e2, st2 = open_(tmp_path, f2)
    assert st2 == "SUCCESS" and codes(f2) == []
    e2.detach()


# 3 ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("text", ["", "PID: 12", "PID: 12\nCREATED: 1"])
def test_empty_or_half_written_lock_is_junk(tmp_path, text):
    """Placeholder/zero-byte files from Files-On-Demand or an interrupted sync
    download, or a crash mid-write (git's stale index.lock is the classic case).
    The engine never leaves a half lock itself, so such a file is junk."""
    proj = make_project(tmp_path)
    (proj / ".lock").write_text(text, encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert st == "SUCCESS" and codes(f) == []
    e.detach()


# 4 ─────────────────────────────────────────────────────────────────────────
def test_lock_from_other_computer(tmp_path):
    """LibreOffice .~lock.<name># records user and host; a lock from another
    machine can't be checked, so the user is asked (LibreOffice 'Document in
    use' dialog, 'Open anyway'). E109 names the host; reset_access opens it."""
    proj = make_project(tmp_path)
    lock = f"PID: {os.getpid()}\nCREATED: {psutil.Process().create_time()}\nHOST: OTHERPC\n"
    (proj / ".lock").write_text(lock, encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert e is None and st == "OPEN_ON_OTHER_PC: OTHERPC"
    assert codes(f) == [(FaultLevel.ERROR, FaultCode.PROJECT_OPEN_ON_OTHER_PC)]
    assert "OTHERPC" in f[0].message  # the host is data, not text
    f2 = []
    e2, st2 = open_(tmp_path, f2, reset=True)
    assert st2 == "SUCCESS" and codes(f2) == []
    e2.detach()


# 5 ─────────────────────────────────────────────────────────────────────────
def _takeover_checks(tmp_path, a, fa):
    fb = []
    b, st = open_(tmp_path, fb, reset=True)
    assert st == "SUCCESS"
    b.stage_update({"v": "B"}, "c")
    assert b.force_sync()
    a.stage_update({"v": "A"}, "c")
    assert a.force_sync() is False
    assert codes(fa) == [(FaultLevel.ERROR, FaultCode.PROJECT_TAKEN_OVER)]
    a.stage_update({"v": "A2"}, "c")
    assert a.force_sync() is False
    assert codes(fa) == [(FaultLevel.ERROR, FaultCode.PROJECT_TAKEN_OVER)]  # once
    version_before = (tmp_path / "p" / "version.json").read_bytes()
    a.detach()
    assert (tmp_path / "p" / "version.json").read_bytes() == version_before
    assert (tmp_path / "p" / ".lock").read_text(encoding="utf-8") == b._my_lock
    assert b.read_chunk("c")["data"] == {"v": "B"}
    b.detach()
    f3 = []
    c, _ = open_(tmp_path, f3)
    assert c.read_chunk("c")["data"] == {"v": "B"}
    c.detach()


def test_takeover_other_process(tmp_path):
    """'Open anyway' / take-over as in LibreOffice and Office's 'locked for
    editing' flow: the old holder must stop writing once the new one owns it.
    A runs in another process (simulated)."""
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    as_other_process(a, tmp_path)
    _takeover_checks(tmp_path, a, fa)


def test_takeover_same_process_other_window(tmp_path):
    """Same take-over, but A and B are two windows of ONE app process (the app
    has several project windows; reset access gives the project to a new one)."""
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    _takeover_checks(tmp_path, a, fa)


def test_takeover_found_at_detach_keeps_new_holders_wal(tmp_path):
    """Old window closed right after a take-over without saving anything in
    between (common: the user closes the stale window). It must not clear the
    new holder's wal.log or rewrite version.json."""
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    as_other_process(a, tmp_path)
    fb = []
    b, _ = open_(tmp_path, fb, reset=True)
    b.stage_update({"v": "B-unsaved"}, "c")
    version_before = (tmp_path / "p" / "version.json").read_bytes()
    a.detach()
    assert (tmp_path / "p" / "wal.log").exists()
    assert (tmp_path / "p" / "version.json").read_bytes() == version_before
    b.detach()


def test_takeover_old_holder_edit_not_replayed(tmp_path):
    """A stages an edit after the take-over but before its next save: it goes
    to the shared wal.log. If B then crashes, the next open must not replay A's
    stale edit over B's saved data."""
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    as_other_process(a, tmp_path)
    fb = []
    b, _ = open_(tmp_path, fb, reset=True)
    b.stage_update({"v": "B"}, "c")
    assert b.force_sync()
    a.stage_update({"v": "A-stale"}, "c")
    for e in (a, b):  # both 'crash'
        e._stop_scheduler()
        e._engine_active = False
    (tmp_path / "p" / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    fc = []
    c, _ = open_(tmp_path, fc)
    assert c.read_chunk("c")["data"] == {"v": "B"}
    c.detach()


# 6 ─────────────────────────────────────────────────────────────────────────
def test_second_instance_same_pc(tmp_path):
    """Single-instance file lock (PID file with liveness check, as pidfile
    daemons and Firefox's profile 'parent.lock' do)."""
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    fb = []
    b, st = open_(tmp_path, fb)
    assert b is None and st == "PROJECT_ALREADY_OPEN"
    assert codes(fb) == [(FaultLevel.ERROR, FaultCode.PROJECT_ALREADY_OPEN)]
    a.detach()


# 7 ─────────────────────────────────────────────────────────────────────────
def test_conflict_copies_do_not_block(tmp_path):
    """OneDrive keeps both versions of a conflicting file, appending the
    computer name ('name-PCNAME.ext'); Dropbox writes "name (PC's conflicted
    copy date).ext". Such files next to .lock must not block open."""
    proj = make_project(tmp_path)
    live_other = f"PID: {os.getpid()}\nCREATED: {psutil.Process().create_time()}\nHOST: OTHERPC\n"
    for name in (".lock-OTHERPC", ".lock (1)", ".lock (OTHERPC's conflicted copy 2026-12-23)"):
        (proj / name).write_text(live_other, encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert st == "SUCCESS" and codes(f) == []
    e.detach()


# 8 ─────────────────────────────────────────────────────────────────────────
def test_lock_removed_on_clean_close(tmp_path):
    """Word's owner file '~$name.docx' and LibreOffice's '.~lock.name#' are
    deleted when the document is closed."""
    make_project(tmp_path)
    f = []
    e, _ = open_(tmp_path, f)
    e.detach()
    assert not (tmp_path / "p" / ".lock").exists()


def test_close_never_deletes_anothers_lock(tmp_path):
    """Only the owner removes its lock (LibreOffice removes only its own
    lock file)."""
    make_project(tmp_path)
    f = []
    e, _ = open_(tmp_path, f)
    other = f"PID: {os.getpid()}\nCREATED: 1.0\nHOST: OTHERPC\n"
    (tmp_path / "p" / ".lock").write_text(other, encoding="utf-8")
    e.detach()
    assert (tmp_path / "p" / ".lock").read_text(encoding="utf-8") == other


# 9 ─────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("claim", ["", DEAD_LOCK])
def test_stale_claim_does_not_block(tmp_path, claim):
    """A crash while replacing the lock leaves .lock.claim (same as git's stale
    '.git/index.lock' after a crash, which otherwise blocks every command)."""
    proj = make_project(tmp_path)
    (proj / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    (proj / ".lock.claim").write_text(claim, encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert st == "SUCCESS" and codes(f) == []
    assert not (proj / ".lock.claim").exists()
    e.detach()


# 10 ────────────────────────────────────────────────────────────────────────
def test_old_format_lock_without_host_is_junk(tmp_path):
    """Lock written by the previous engine (PID and CREATED only). First alpha:
    no backward compatibility, it is junk."""
    proj = make_project(tmp_path)
    (proj / ".lock").write_text(
        f"PID: {os.getpid()}\nCREATED: {psutil.Process().create_time()}\n", encoding="utf-8")
    f = []
    e, st = open_(tmp_path, f)
    assert st == "SUCCESS" and codes(f) == []
    e.detach()


# extra ─────────────────────────────────────────────────────────────────────
def test_sync_restored_lock_while_open_is_not_a_second_open(tmp_path, monkeypatch):
    """A sync restore of an old lock while A is open must not let a second
    instance open the project without reset_access (then A loses its edits).
    A checks its lock every LOCK_CHECK_INTERVAL seconds and writes it again,
    so an open after that check is refused (one just before it is not)."""
    monkeypatch.setattr(sc, "LOCK_CHECK_INTERVAL", 0.2)
    make_project(tmp_path)
    fa = []
    a, _ = open_(tmp_path, fa)
    as_other_process(a, tmp_path)
    (tmp_path / "p" / ".lock").write_text(DEAD_LOCK, encoding="utf-8")
    time.sleep(0.8)
    fb = []
    b, st = open_(tmp_path, fb)
    try:
        assert st == "PROJECT_ALREADY_OPEN"
        assert codes(fa) == []
    finally:
        if b:
            b.detach()
        a.detach()


@pytest.mark.skipif(os.name != "nt", reason="Windows share modes")
def test_home_list_not_slow_with_busy_locks(tmp_path):
    """Home screen lists projects while a sync client holds their locks: it
    must not stall ~3 s per project, and a busy lock is not shown as 'ok'."""
    hs = []
    for i in range(3):
        e = SafeChunkEngine(f"p{i}", base_dir=str(tmp_path), on_fault=lambda f: None, **KW)
        e.detach()
        lk = tmp_path / f"p{i}" / ".lock"
        lk.write_text(DEAD_LOCK, encoding="utf-8")
        hs.append(hold_exclusive(lk))
    try:
        t = time.monotonic()
        projects = SafeChunkEngine.list_all_projects(str(tmp_path))
        assert time.monotonic() - t < 2.0
        assert {p["status"] for p in projects} == {"locked"}
    finally:
        for h in hs:
            release(h)


def test_lock_of_another_windows_user_is_live(tmp_path, monkeypatch):
    """A shared projects folder used by two Windows accounts on one PC: Windows
    refuses to tell one user the start time of the other's process (psutil
    AccessDenied). That process runs, so the project is open (E108), not free."""
    make_project(tmp_path)
    (tmp_path / "p" / ".lock").write_text(
        f"PID: 4242\nCREATED: 1.0\nHOST: {HOST}\nTOKEN: x\n", encoding="utf-8")

    class Denied:
        def __init__(self, pid):
            raise psutil.AccessDenied(pid)

    monkeypatch.setattr(psutil, "Process", Denied)
    f = []
    e, st = open_(tmp_path, f)
    assert e is None and st == "PROJECT_ALREADY_OPEN"
    assert codes(f) == [(FaultLevel.ERROR, FaultCode.PROJECT_ALREADY_OPEN)]
