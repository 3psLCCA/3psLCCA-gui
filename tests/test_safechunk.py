"""
Verification suite for safechunk_engine.py.

Every test asserts the behaviour a safe engine SHOULD have:
a FAIL is a reproduced defect, a PASS is a guarantee that held.

Run:  pip install hypothesis pytest pytest-timeout psutil platformdirs
      pytest test_safechunk.py
"""
import ast
import builtins
import contextlib
import json
import re
import shutil
import string
import tempfile
import threading
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings, strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule

from three_ps_lcca_gui.core import safechunk_engine as sc
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine as Engine
from three_ps_lcca_gui.core.safechunk_engine import Fault, FaultCode, FaultLevel

settings.register_profile("v", deadline=None, max_examples=60,
                          suppress_health_check=[HealthCheck.too_slow])
settings.load_profile("v")


# ── harness ──────────────────────────────────────────────────────────────────

@contextlib.contextmanager
def tmpdir():
    d = tempfile.mkdtemp()
    try:
        yield d
    finally:
        shutil.rmtree(d, ignore_errors=True)


def make(d, pid="p", **kw):
    """Engine with autosave deadlines far away, so tests are deterministic."""
    kw.setdefault("debounce_delay", 999)
    kw.setdefault("force_save_delay", 999)
    return Engine(pid, base_dir=d, **kw)


def crash(e):
    """Process dies: no detach, memory is lost, the lock goes stale."""
    e._stop_scheduler()
    e._engine_active = False
    e.lock_path.unlink(missing_ok=True)


@contextlib.contextmanager
def disk_full(match):
    """Opening for write any path whose name satisfies `match` raises ENOSPC."""
    real = builtins.open

    def fake(file, mode="r", *a, **k):
        if any(c in mode for c in "wax") and match(Path(str(file)).name):
            raise OSError(28, "No space left on device")
        return real(file, mode, *a, **k)

    builtins.open = fake
    try:
        yield
    finally:
        builtins.open = real


json_values = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text()
    | st.floats(allow_nan=False, allow_infinity=False),
    lambda c: st.lists(c, max_size=4) | st.dictionaries(st.text(), c, max_size=4),
    max_leaves=10)
payloads = st.dictionaries(st.text(), json_values, max_size=4)
names = st.sampled_from(["a", "b", "c"])


# ── properties of pure functions / basic round trips ─────────────────────────

@given(payloads, st.booleans())
def test_codec_roundtrip(data, readable):
    assert sc._decode(sc._encode_payload(json.dumps(data, separators=(",", ":")), readable)) == data


@given(st.binary(max_size=200))
def test_decode_only_raises_valueerror(raw):
    with contextlib.suppress(ValueError):
        sc._decode(raw)


@given(payloads, st.booleans())
def test_save_close_reopen(data, readable):
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(data, "a")
        e.detach()
        e = make(d, readable=readable)
        assert e.read_chunk("a") == {"status": "ok", "data": data}
        e.detach()


@given(payloads, st.binary(max_size=50))
def test_corrupt_primary_is_recovered(data, junk):
    with tmpdir() as d:
        e = make(d)
        e.stage_update(data, "a")
        e.force_sync()
        (e.chunks_path / "a.lcca").write_bytes(b"\xff" + junk)
        assert e.read_chunk("a") == {"status": "recovered", "data": data}
        e.detach()


class Model(RuleBasedStateMachine):
    """Random save / sync / delete / crash / reopen against a plain dict."""

    def __init__(self):
        super().__init__()
        self.d = tempfile.mkdtemp()
        self.e = make(self.d)
        self.model = {}

    @rule(n=names, v=payloads)
    def stage(self, n, v):
        self.e.stage_update(v, n)
        self.model[n] = v

    @rule()
    def sync(self):
        self.e.force_sync()

    @rule(n=names)
    def delete(self, n):
        self.e.delete_chunk(n)
        self.model.pop(n, None)

    @rule()
    def reopen(self):
        self.e.detach()
        self.e = make(self.d)

    @rule()
    def crash_reopen(self):
        crash(self.e)
        self.e = make(self.d)

    @invariant()
    def matches_model(self):
        for n in ["a", "b", "c"]:
            r = self.e.read_chunk(n)
            if n in self.model:
                assert r == {"status": "ok", "data": self.model[n]}
            else:
                assert r["status"] == "missing"

    def teardown(self):
        self.e.detach()
        shutil.rmtree(self.d, ignore_errors=True)


TestModel = Model.TestCase


# ── durability ───────────────────────────────────────────────────────────────

def test_failed_save_at_close_keeps_the_data():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        with disk_full(lambda n: n == "a.tmp"):
            e.detach()
        assert make(d).read_chunk("a")["data"] == {"v": 1}


@given(st.text(min_size=1, max_size=12))
def test_accepted_chunk_name_survives_crash(name):
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, name)
        if name not in e._staged_data:
            crash(e)
            return  # name rejected up front: fine
        crash(e)
        e = make(d)
        got = e.read_chunk(name) if Engine._safe_name(name) else None
        crash(e)
        assert got == {"status": "ok", "data": {"v": 1}}


@given(st.integers(min_value=240, max_value=300))
def test_accepted_chunk_name_can_be_written(length):
    with tmpdir() as d:
        e = make(d)
        name = "x" * length
        e.stage_update({"v": 1}, name)
        accepted = name in e._staged_data
        e.detach()
        if accepted:
            assert make(d).read_chunk(name)["data"] == {"v": 1}


@given(st.integers(min_value=1, max_value=60))
def test_torn_wal_tail_does_not_eat_next_save(cut):
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        crash(e)
        raw = e.wal_path.read_bytes()
        e.wal_path.write_bytes(raw[:-min(cut, len(raw) - 1) - 1])  # torn append
        e = make(d)
        e.stage_update({"v": 2}, "b")  # acknowledged, logged in WAL
        crash(e)
        assert make(d).read_chunk("b")["data"] == {"v": 2}


def test_one_bad_wal_byte_does_not_drop_all_entries():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        crash(e)
        with open(e.wal_path, "ab") as f:
            f.write(b"\xff\n")
        assert make(d).read_chunk("a")["data"] == {"v": 1}


def test_failed_backup_write_is_repaired_on_retry():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        e.force_sync()
        e.stage_update({"v": 2}, "a")
        real = Path.write_bytes

        def fail_bak(self, b):
            if self.name.endswith(".bak"):
                raise OSError(28, "No space left")
            return real(self, b)

        Path.write_bytes = fail_bak
        try:
            e.force_sync()
        finally:
            Path.write_bytes = real
        e.force_sync()  # retry "succeeds"
        (e.chunks_path / "a.lcca").write_bytes(b"\xff")
        assert e.read_chunk("a")["data"] == {"v": 2}
        e.detach()


def test_resaving_after_a_failed_autosave_retries():
    with tmpdir() as d:
        e = make(d, debounce_delay=0.02, force_save_delay=0.05)
        failed = threading.Event()
        e.on_fault = lambda m: failed.set()
        with disk_full(lambda n: n == "a.tmp"):
            e.stage_update({"v": 1}, "a")
            assert failed.wait(2)
        e.stage_update({"v": 1}, "a")  # user presses Save again, disk is fine
        threading.Event().wait(0.3)
        dirty = e.is_dirty()
        e.detach()
        assert not dirty


def test_delete_does_not_erase_a_concurrent_save_from_wal():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 0}, "a")
        e.stage_update({"v": 0}, "keep")
        real = Path.replace

        def racing(self, target):
            if self.name == "wal.tmp" and threading.current_thread() is threading.main_thread():
                t = threading.Thread(target=e.stage_update, args=({"v": 1}, "b"))
                t.start()
                t.join(0.3)  # blocks here if the engine locks correctly
            return real(self, target)

        Path.replace = racing
        try:
            e.delete_chunk("a")
        finally:
            Path.replace = real
        threading.Event().wait(0.1)
        crash(e)
        assert make(d).read_chunk("b")["data"] == {"v": 1}


def test_save_during_close_is_not_silently_lost():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        real = e._create_auto_checkpoint

        def checkpoint_then_save():
            real()
            e.stage_update({"v": 2}, "a")  # another thread, mid-detach

        e._create_auto_checkpoint = checkpoint_then_save
        e.detach()
        assert make(d).read_chunk("a")["data"] == {"v": 2}


def test_crash_recovery_does_not_overwrite_a_different_chunk():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"owner": "a"}, "a")
        e.force_sync()
        e.stage_update({"owner": "a-space"}, "a ")
        crash(e)
        e = make(d)
        e.force_sync()
        assert e.read_chunk("a")["data"] == {"owner": "a"}


def test_long_chunk_name_is_not_silently_dropped():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "x" * 251)
        accepted = bool(e._staged_data)
        e.detach()
        assert not accepted or e.wal_path.exists(), "data gone: not saved, WAL deleted"


def test_restoring_a_half_written_checkpoint_does_not_delete_chunks():
    with tmpdir() as d:
        e = make(d)
        for n in "abc":
            e.stage_update({"n": n}, n)
        e.force_sync()
        real, count = sc.zipfile.ZipFile.write, []

        def fail_second(self, *a, **k):
            count.append(1)
            if len(count) == 2:
                raise OSError(28, "No space left")
            return real(self, *a, **k)

        sc.zipfile.ZipFile.write = fail_second
        try:
            assert e.create_checkpoint() is None
        finally:
            sc.zipfile.ZipFile.write = real
        for c in e.list_checkpoints():
            if c["verified"]:
                e.restore_checkpoint(c["filename"])
        left = sorted(e.list_chunks())
        e.detach()
        assert left == ["a", "b", "c"]


# ── locking / multiple instances ─────────────────────────────────────────────

def test_denied_instance_cannot_delete_the_open_project():
    with tmpdir() as d:
        owner = make(d)
        owner.stage_update({"v": 1}, "a")
        owner.force_sync()
        other = make(d)
        assert not other.is_active()
        other.delete_project(confirmed=True)
        survived = owner.project_path.exists()
        crash(owner)
        assert survived


def test_new_reports_failure_when_attach_fails():
    with tmpdir() as d:
        with disk_full(lambda n: n.startswith(".lock")):
            e, status = Engine.new("p", base_dir=d)
        assert not (status == "SUCCESS" and not e.is_active())


@contextlib.contextmanager
def no_write(match):
    """Opening for write any path whose name satisfies `match` is refused."""
    real = builtins.open

    def fake(file, mode="r", *a, **k):
        if any(c in mode for c in "wax") and match(Path(str(file)).name):
            raise PermissionError(13, "Permission denied", str(file))
        return real(file, mode, *a, **k)

    builtins.open = fake
    try:
        yield
    finally:
        builtins.open = real


def test_open_without_write_access_says_so():
    """The project folder can't be written: open refuses with NO_WRITE_ACCESS,
    not "already open", and the user gets one plain message naming the folder."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        e.detach()
        faults = []
        with no_write(lambda n: n.startswith(".lock")):
            got, status = Engine.open("p", base_dir=d, on_fault=faults.append)
        assert got is None
        assert status == "NO_WRITE_ACCESS"
        assert [(f.level, f.code) for f in faults] == [
            (FaultLevel.ERROR, FaultCode.NO_WRITE_ACCESS)]
        e = make(d)
        assert e.read_chunk("a") == {"status": "ok", "data": {"v": 1}}
        e.detach()


def test_new_without_write_access_says_so():
    """A new project in a folder that can't be written: NO_WRITE_ACCESS, one
    plain message, and no half-made project folder is left behind."""
    with tmpdir() as d:
        faults = []
        with no_write(lambda n: n.startswith(".lock")):
            got, status = Engine.new("p", base_dir=d, on_fault=faults.append)
        assert got is None
        assert status == "NO_WRITE_ACCESS"
        assert [(f.level, f.code) for f in faults] == [
            (FaultLevel.ERROR, FaultCode.NO_WRITE_ACCESS)]
        assert not (Path(d) / "p").exists()


def test_is_writable_answers_for_the_folder_the_user_picks():
    """Settings checks a picked projects folder: a normal folder is writable
    and the check leaves nothing in it; a missing folder or one that refuses
    new files is not."""
    with tmpdir() as d:
        assert Engine.is_writable(d) is True
        assert list(Path(d).iterdir()) == []
        assert Engine.is_writable(Path(d) / "missing") is False
        real = sc.tempfile.TemporaryFile

        def refuse(*a, **k):
            raise PermissionError(13, "Permission denied")

        sc.tempfile.TemporaryFile = refuse
        try:
            assert Engine.is_writable(d) is False
        finally:
            sc.tempfile.TemporaryFile = real


def test_failed_attach_releases_the_lock():
    with tmpdir() as d:
        make(d).detach()
        (Path(d) / "p" / "manifest.json").write_text("[]")
        e = make(d)
        assert e.is_active() or not e.lock_path.exists()


@given(json_values)
def test_project_list_survives_any_version_json(value):
    with tmpdir() as d:
        make(d).detach()
        (Path(d) / "p" / "version.json").write_text(json.dumps(value))
        assert len(Engine.list_all_projects(d)) == 1


@pytest.mark.timeout(20)
def test_status_callback_may_query_engine():
    with tmpdir() as d:
        e = make(d)
        e.on_status = lambda msg: e.is_dirty()
        e.stage_update({"v": 1}, "a")
        t = threading.Thread(target=e.force_sync, daemon=True)
        t.start()
        t.join(3)
        assert not t.is_alive(), "deadlock: on_status called while lock is held"


def test_autosave_survives_a_raising_callback():
    with tmpdir() as d:
        e = make(d, debounce_delay=0.02, force_save_delay=0.05)

        def bad():
            raise RuntimeError("UI bug")

        e.on_sync = bad
        e.stage_update({"v": 1}, "a")
        threading.Event().wait(0.3)
        alive = e._sched_thread.is_alive()
        e.on_sync = None
        e.detach()
        assert alive


def test_two_processes_cannot_both_take_a_stale_lock():
    with tmpdir() as d:
        crash(make(d))
        lock = Path(d) / "p" / ".lock"
        lock.write_text("PID: 999999999\nCREATED: 0")
        real, first = Path.unlink, []

        def unlink(self, *a, **k):
            if self.name == ".lock" and not first:
                first.append(None)
                first[0] = make(d)  # A takes over between B's check and unlink
            return real(self, *a, **k)

        Path.unlink = unlink
        try:
            b = make(d)
        finally:
            Path.unlink = real
        both = first[0].is_active() and b.is_active()
        crash(first[0])
        crash(b)
        assert not both


# ── checkpoints / blobs ───────────────────────────────────────────────────

@given(st.dictionaries(names, payloads, max_size=2),
       st.dictionaries(names, payloads, min_size=1, max_size=3))
def test_restore_returns_exactly_the_checkpoint_state(before, after):
    with tmpdir() as d:
        e = make(d)
        for n, v in before.items():
            e.stage_update(v, n)
        cp = e.create_checkpoint()
        for n, v in after.items():
            e.stage_update(v, n)
        e.force_sync()
        assert e.restore_checkpoint(cp)
        state = {n: e.read_chunk(n)["data"] for n in e.list_chunks()}
        e.detach()
        assert state == before


def test_failed_restore_keeps_unsaved_edit():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        cp = e.create_checkpoint()
        e.stage_update({"v": 2}, "a")
        with disk_full(lambda n: n.endswith(".lcca")):
            assert e.restore_checkpoint(cp) is False
        got = e.read_chunk("a")["data"]
        e.detach()
        assert got == {"v": 2}


def test_restore_interrupted_keeps_old_or_new_data():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        cp = e.create_checkpoint()
        e.stage_update({"v": 2}, "a")
        e.force_sync()
        real = shutil.move

        def die(*a, **k):
            raise KeyboardInterrupt  # process killed after rmtree(chunks)

        shutil.move = die
        try:
            with contextlib.suppress(KeyboardInterrupt):
                e.restore_checkpoint(cp)
        finally:
            shutil.move = real
        crash(e)
        assert make(d).read_chunk("a")["data"] in ({"v": 1}, {"v": 2})


def test_checkpoint_fails_if_pending_data_cannot_be_saved():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        with disk_full(lambda n: n == "a.tmp"):
            cp = e.create_checkpoint()
        e.detach()
        assert cp is None


def test_half_written_checkpoint_is_not_verified():
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "a")
        real = sc.zipfile.ZipFile.writestr

        def fail(*a, **k):
            raise OSError(28, "No space left")

        sc.zipfile.ZipFile.writestr = fail
        try:
            assert e.create_checkpoint() is None
        finally:
            sc.zipfile.ZipFile.writestr = real
        listed = [c for c in e.list_checkpoints() if c["verified"]]
        e.detach()
        assert listed == []


def test_checkpoints_in_same_millisecond_do_not_overwrite(monkeypatch):
    with tmpdir() as d:
        e = make(d)
        monkeypatch.setattr(sc.time, "time", lambda: 1_700_000_000.0)
        monkeypatch.setattr(sc.time, "strftime", lambda *a: "20260101_000000")
        a, b = e.create_checkpoint(), e.create_checkpoint()
        monkeypatch.undo()
        e.detach()
        assert a != b


def test_valid_blob_is_not_reported_corrupt_after_crash():
    with tmpdir() as d:
        e = make(d)
        e.store_blob(b"one", "f")
        e.detach()
        e = make(d)
        e.store_blob(b"two", "f", overwrite=True)  # fully written and fsynced
        crash(e)
        faults = []
        e = make(d, on_fault=faults.append)
        e.detach()
        assert faults == []


# ══ user-data safety: black-box stories ══════════════════════════════════════
#
# Each test is a promise to the user: what they did, and what must still be
# true about their data afterwards. The one rule behind all of them: a read is
# exactly the last value the user saved, or the loss is reported to on_fault.
# It is never silently wrong.

COPIES = ("chunks/{}.lcca", "chunks_bak/{}.lcca.bak", "chunks_bak/{}.lcca.ebak")


def copy_paths(e, name):
    return [e.project_path / c.format(name) for c in COPIES]


def damage(path, how):
    """Simulate a fault on one file on disk."""
    if not path.exists():
        return
    if how == "delete":
        path.unlink()
    elif how == "truncate":
        path.write_bytes(b"")
    elif how == "flip":
        raw = bytearray(path.read_bytes() or b"\x00")
        raw[len(raw) // 2] ^= 0xFF
        path.write_bytes(bytes(raw))
    else:
        raise AssertionError(how)


def mentions(faults, name):
    return [f for f in faults if name in f.message]


def snapshot(folder):
    return {str(p.relative_to(folder)): p.read_bytes()
            for p in Path(folder).rglob("*") if p.is_file()}


big_values = st.recursive(
    st.none() | st.booleans()
    | st.integers(min_value=-(2 ** 70), max_value=2 ** 70)
    | st.text()
    | st.floats(allow_nan=False, allow_infinity=False),
    lambda c: st.lists(c, max_size=6) | st.dictionaries(st.text(), c, max_size=6),
    max_leaves=40)
big_payloads = st.dictionaries(st.text(), big_values, max_size=6)


# ── a save survives close, crash and reopen exactly ──────────────────────────

@settings(max_examples=40)
@given(big_payloads, st.booleans())
def test_user_saves_then_app_crashes_after_sync_data_is_exact(data, readable):
    """User saves, the save reaches disk, then the app is killed: on reopen
    the chunk reads back deep-equal to what was saved, status ok."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(data, "alpha")
        assert e.force_sync()
        crash(e)
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": data}


@settings(max_examples=40)
@given(big_payloads, big_payloads, st.booleans())
def test_user_edits_after_a_save_then_crashes_newest_edit_wins(old, new, readable):
    """User saves v1 to disk, edits to v2 (not yet written), the app is killed:
    on reopen the chunk is v2, never the stale v1."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(old, "alpha")
        assert e.force_sync()
        e.stage_update(new, "alpha")
        crash(e)
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": new}


@settings(max_examples=30)
@given(st.lists(st.tuples(payloads, st.sampled_from(["sync", "crash", "close", "none"])),
                min_size=1, max_size=6))
def test_repeated_crash_and_reopen_cycles_keep_the_last_save(steps):
    """User works across many sessions, some ending in a crash, some clean:
    after every reopen the chunk is the last value saved, never older."""
    with tmpdir() as d:
        e = make(d)
        last = None
        for value, end in steps:
            e.stage_update(value, "alpha")
            last = value
            if end == "sync":
                e.force_sync()
            elif end == "crash":
                crash(e)
                e = make(d)
            elif end == "close":
                e.detach()
                e = make(d)
            assert e.read_chunk("alpha") == {"status": "ok", "data": last}
        crash(e)
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": last}


def test_crash_right_after_reopen_does_not_lose_replayed_edit():
    """App crashes, user reopens, and the app crashes again before anything is
    saved: the edit replayed from the first crash must still be there."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.stage_update({"v": 2}, "alpha")
        crash(e)
        crash(make(d))
        crash(make(d))
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": {"v": 2}}


def test_empty_dict_is_saved_not_reported_missing():
    """User clears every field of a page and saves {}: after reopen the chunk
    exists and is {}, not 'missing' as if it was never saved."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.stage_update({}, "alpha")
        e.detach()
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": {}}


@pytest.mark.parametrize("readable", [False, True])
def test_large_value_survives_crash_before_and_after_sync(readable):
    """User saves a large page (MBs of text, thousands of keys): it comes back
    exact both from the crash journal and from the saved file."""
    big = {"text": "λ数据🙂" * 300_000,
           "rows": {f"r{i}": [i, i * 0.5, str(i), None, {"n": [i]}] for i in range(3000)}}
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(big, "alpha")
        crash(e)                                  # only in the WAL
        e = make(d, readable=readable)
        assert e.read_chunk("alpha") == {"status": "ok", "data": big}
        e.force_sync()
        crash(e)                                  # now on disk
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": big}


def test_many_chunks_each_keep_their_own_data():
    """User has 150 pages; half were written to disk, half only edited when the
    app crashed: every page reads back its own data, none under another name."""
    with tmpdir() as d:
        e = make(d)
        want = {f"page_{i}": {"owner": f"page_{i}", "i": i} for i in range(150)}
        for n, v in list(want.items())[:75]:
            e.stage_update(v, n)
        e.force_sync()
        for n, v in list(want.items())[75:]:
            e.stage_update(v, n)
        crash(e)
        e = make(d)
        got = {n: e.read_chunk(n) for n in want}
        assert e.force_sync()
        listed = sorted(e.list_chunks())
        e.detach()
        assert got == {n: {"status": "ok", "data": v} for n, v in want.items()}
        assert listed == sorted(want)


@pytest.mark.parametrize("first,second", [(False, True), (True, False)])
def test_switching_readable_mode_keeps_existing_data(first, second):
    """A project saved in one storage format is opened in the other: old
    chunks still read exactly, and new saves in the new format read too."""
    with tmpdir() as d:
        e = make(d, readable=first)
        e.stage_update({"v": "old ü"}, "alpha")
        e.detach()
        e = make(d, readable=second)
        assert e.read_chunk("alpha") == {"status": "ok", "data": {"v": "old ü"}}
        e.stage_update({"v": "new ü"}, "beta")
        e.detach()
        e = make(d, readable=first)
        got = (e.read_chunk("alpha"), e.read_chunk("beta"))
        e.detach()
        assert got == ({"status": "ok", "data": {"v": "old ü"}},
                       {"status": "ok", "data": {"v": "new ü"}})


def test_chunk_names_differing_only_in_case_do_not_overwrite_each_other():
    """User saves two pages 'data' and 'Data': on a case-insensitive disk they
    would share one file, so one page would show the other's data. The engine
    refuses the name with capitals: 'data' keeps its own value, and reading
    'Data' is refused (ValueError), never served from data's file."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"x": "lower"}, "data")
        e.stage_update({"x": "upper"}, "Data")
        e.force_sync()
        got = e.read_chunk("data")
        with pytest.raises(ValueError):
            e.read_chunk("Data")
        e.detach()
        assert got == {"status": "ok", "data": {"x": "lower"}}


@pytest.mark.parametrize("bad", ["../evil", "..\\evil", "a/b", "sub/../../evil", ""])
def test_unsafe_chunk_name_never_writes_outside_the_project(bad):
    """A page passes a path-like chunk name: nothing is written outside the
    project's chunks, and reading that name is refused with ValueError."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        before_outside = sorted(p.name for p in Path(d).iterdir())
        e.stage_update({"v": "evil"}, bad)
        e.force_sync()
        with pytest.raises(ValueError):
            e.read_chunk(bad)
        got = e.read_chunk("alpha")
        e.detach()
        after_outside = sorted(p.name for p in Path(d).iterdir())
        assert after_outside == before_outside
        assert not any(p.name.startswith("evil") for p in Path(d).rglob("*"))
        assert got == {"status": "ok", "data": {"v": 1}}


# ── damage to the copies on disk ─────────────────────────────────────────────

DAMAGE_SETS = [(0,), (1,), (2,), (0, 1), (0, 2), (1, 2), (0, 1, 2)]


@pytest.mark.parametrize("readable", [False, True])
@pytest.mark.parametrize("how", ["delete", "truncate", "flip"])
@pytest.mark.parametrize("which", DAMAGE_SETS)
def test_damaged_copies_are_served_correctly_or_reported(which, how, readable):
    """User saved v1 then v2 and closed. Some copies get damaged on disk.
    On reopen the chunk is v2 when the current file is intact. Otherwise it
    comes from a backup (v2 from the mirror; v1, one save behind, only if the
    mirror is also bad), repaired on open or served as recovered, and the
    user is told; or it is lost and the user is told. Never wrong and silent."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.stage_update({"v": 2}, "alpha")
        e.force_sync()
        e.stage_update({"v": "other"}, "beta")
        e.detach()
        paths = copy_paths(e, "alpha")
        for i in which:
            damage(paths[i], how)
        faults = []
        e = make(d, readable=readable, on_fault=faults.append)
        r = e.read_chunk("alpha")
        other = e.read_chunk("beta")
        e.detach()
        assert other == {"status": "ok", "data": {"v": "other"}}
        if 0 not in which:
            assert r == {"status": "ok", "data": {"v": 2}}
        elif 1 not in which:
            assert r["status"] in ("ok", "recovered") and r["data"] == {"v": 2}
            assert mentions(faults, "alpha")
        elif 2 not in which:
            assert r["status"] in ("ok", "recovered")
            assert r["data"] in ({"v": 1}, {"v": 2})
            assert mentions(faults, "alpha")
        else:
            assert r["status"] == "lost"
            assert mentions(faults, "alpha")


@pytest.mark.parametrize("how", ["truncate", "flip", "delete"])
def test_damage_during_session_then_new_save_is_not_lost(how):
    """The current file is damaged while the project is open; the user then
    saves v3: v3 is on disk, and a later damage serves v3 from the backup,
    never the stale v2."""
    with tmpdir() as d:
        e = make(d)
        for v in (1, 2):
            e.stage_update({"v": v}, "alpha")
            e.force_sync()
        damage(copy_paths(e, "alpha")[0], how)
        e.stage_update({"v": 3}, "alpha")
        assert e.force_sync()
        assert e.read_chunk("alpha") == {"status": "ok", "data": {"v": 3}}
        e.detach()
        e = make(d)
        assert e.read_chunk("alpha") == {"status": "ok", "data": {"v": 3}}
        damage(copy_paths(e, "alpha")[0], how)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "recovered", "data": {"v": 3}}


def test_damaged_mirror_is_rewritten_by_next_save():
    """The backup mirror is damaged; the user saves v3; then the current file
    is damaged: the backup gives v3, not v2 or nothing."""
    with tmpdir() as d:
        e = make(d)
        for v in (1, 2):
            e.stage_update({"v": v}, "alpha")
            e.force_sync()
        damage(copy_paths(e, "alpha")[1], "flip")
        e.stage_update({"v": 3}, "alpha")
        e.force_sync()
        damage(copy_paths(e, "alpha")[0], "flip")
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "recovered", "data": {"v": 3}}


def test_lost_chunk_is_reported_once_per_session_and_again_next_session():
    """Every copy of a page is destroyed: the user is told, once per session
    (not spammed on every read), and told again after reopening."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.detach()
        for p in copy_paths(e, "alpha"):
            damage(p, "flip")
        faults = []
        e = make(d, on_fault=faults.append)
        reads = [e.read_chunk("alpha")["status"] for _ in range(3)]
        first = len(mentions(faults, "alpha"))
        e.detach()
        faults2 = []
        e = make(d, on_fault=faults2.append)
        e.read_chunk("alpha")
        e.read_chunk("alpha")
        second = len(mentions(faults2, "alpha"))
        e.detach()
        assert reads == ["lost"] * 3
        assert first == 1
        assert second == 1


def test_all_files_deleted_but_manifest_lists_chunk_is_lost_not_missing():
    """Every file of a saved page is deleted from disk: the engine says 'lost'
    and reports it, never 'missing' as if the user never saved it."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.detach()
        for p in copy_paths(e, "alpha"):
            damage(p, "delete")
        faults = []
        e = make(d, on_fault=faults.append)
        r = e.read_chunk("alpha")
        e.detach()
        assert r["status"] == "lost"
        assert mentions(faults, "alpha")


def test_one_chunks_file_copied_over_another_is_not_served_silently():
    """The file of page 'alpha' is replaced by a valid copy of page 'beta'
    (a bad sync tool, a user copying files): reading 'alpha' must not
    silently show beta's data as ok."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"owner": "alpha"}, "alpha")
        e.stage_update({"owner": "beta"}, "beta")
        e.detach()
        a, b = copy_paths(e, "alpha")[0], copy_paths(e, "beta")[0]
        a.write_bytes(b.read_bytes())
        faults = []
        e = make(d, on_fault=faults.append)
        r = e.read_chunk("alpha")
        e.detach()
        assert not (r["status"] == "ok" and r["data"] == {"owner": "beta"})


def test_raising_fault_callback_does_not_break_recovery_or_saving():
    """The UI's fault handler has a bug and raises: the user still gets the
    recovered data, and later saves still reach disk."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.detach()

        def bad(msg):
            raise RuntimeError("UI bug")

        e = make(d, on_fault=bad)
        damage(copy_paths(e, "alpha")[0], "flip")
        r = e.read_chunk("alpha")
        e.stage_update({"v": 2}, "alpha")
        ok = e.force_sync()
        e.detach()
        assert r == {"status": "recovered", "data": {"v": 1}}
        assert ok
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": {"v": 2}}


# ── interrupted saves and a damaged crash journal ────────────────────────────

def test_leftover_temp_file_from_interrupted_save_does_not_replace_data():
    """The app died mid-write, leaving a half-written temp file: on reopen the
    page is the last completed save, and later saves still work."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        crash(e)
        (e.chunks_path / "alpha.tmp").write_bytes(b"\x00\x01half")
        (e.chunks_bak_path / "alpha.tmp").write_bytes(b"\x00\x01half")
        e = make(d)
        got = e.read_chunk("alpha")
        e.stage_update({"v": 2}, "alpha")
        ok = e.force_sync()
        e.detach()
        assert got == {"status": "ok", "data": {"v": 1}}
        assert ok
        e = make(d)
        after = e.read_chunk("alpha")
        e.detach()
        assert after == {"status": "ok", "data": {"v": 2}}


def test_garbage_crash_journal_does_not_destroy_saved_data():
    """The crash journal is unreadable garbage after a crash: data already
    written to disk is still there; an edit lost with the journal is either
    recovered or reported, not silently replaced by the old value."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.stage_update({"v": "b"}, "beta")
        e.force_sync()
        e.stage_update({"v": 2}, "alpha")
        crash(e)
        e.wal_path.write_bytes(b"\xff\xfe garbage \x00" * 50)
        faults = []
        e = make(d, on_fault=faults.append)
        a, b = e.read_chunk("alpha"), e.read_chunk("beta")
        e.detach()
        assert b == {"status": "ok", "data": {"v": "b"}}
        assert a["data"] in ({"v": 1}, {"v": 2})
        if a["data"] == {"v": 1}:
            assert faults, "unsaved edit dropped with no report"


def test_failed_force_sync_reports_false_and_keeps_edit_through_crash():
    """The disk is full when the user saves: force_sync says False, the
    project stays dirty, and after a crash the edit comes back."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.stage_update({"v": 2}, "alpha")
        with disk_full(lambda n: n.startswith("alpha")):
            ok = e.force_sync()
        dirty = e.is_dirty()
        crash(e)
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert ok is False
        assert dirty
        assert got == {"status": "ok", "data": {"v": 2}}


def test_failed_save_at_close_is_reported_to_the_user():
    """The disk is full when the user closes the project: they are told
    through on_fault, and the journal is kept so the data returns."""
    with tmpdir() as d:
        faults = []
        e = make(d, on_fault=faults.append)
        e.stage_update({"v": 1}, "alpha")
        with disk_full(lambda n: n.startswith("alpha")):
            e.detach()
        kept = e.wal_path.exists()
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert faults
        assert kept
        assert got == {"status": "ok", "data": {"v": 1}}


# ── deleting a chunk ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("synced", [False, True])
@pytest.mark.parametrize("end", ["crash", "close"])
def test_deleted_chunk_stays_deleted_after_crash_or_close(synced, end):
    """User deletes a page, then the app crashes or closes: the page does not
    come back from the journal or a backup, and other pages are untouched."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.stage_update({"v": "keep"}, "beta")
        if synced:
            e.force_sync()
        e.stage_update({"v": 2}, "alpha")
        assert e.delete_chunk("alpha")["status"] == "deleted"
        assert e.read_chunk("alpha")["status"] == "missing"
        if end == "crash":
            crash(e)
        else:
            e.detach()
        faults = []
        e = make(d, on_fault=faults.append)
        a, b, listed = e.read_chunk("alpha"), e.read_chunk("beta"), e.list_chunks()
        e.detach()
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        assert a == {"status": "missing", "data": {}}
        assert closed["status"] == "missing"
        assert "alpha" not in listed
        assert b == {"status": "ok", "data": {"v": "keep"}}
        assert not mentions(faults, "alpha")


def test_resaved_chunk_after_delete_never_serves_pre_delete_backup():
    """User deletes a page and saves a new one under the same name; later the
    current file is damaged: the backup gives the new data, never the old."""
    with tmpdir() as d:
        e = make(d)
        for v in ("old1", "old2"):
            e.stage_update({"v": v}, "alpha")
            e.force_sync()
        e.delete_chunk("alpha")
        e.stage_update({"v": "new"}, "alpha")
        e.force_sync()
        damage(copy_paths(e, "alpha")[0], "flip")
        r1 = e.read_chunk("alpha")
        damage(copy_paths(e, "alpha")[1], "flip")
        r2 = e.read_chunk("alpha")
        e.detach()
        assert r1 == {"status": "recovered", "data": {"v": "new"}}
        assert r2["data"] not in ({"v": "old1"}, {"v": "old2"})


def test_deleting_a_never_saved_chunk_does_not_touch_others():
    """User deletes a page that was never saved: it says missing and every
    other page is unchanged."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        r = e.delete_chunk("ghost")
        got = e.read_chunk("alpha")
        e.detach()
        assert r["status"] == "missing"
        assert got == {"status": "ok", "data": {"v": 1}}


# ── checkpoints ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("how", ["flip", "truncate"])
def test_damaged_checkpoint_is_not_verified_and_not_restored(how):
    """A checkpoint file gets damaged on disk: it does not verify, restoring
    it fails, and the user's current data (and unsaved edit) are unchanged."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        cp = e.create_checkpoint(label="manual")
        assert cp
        e.stage_update({"v": 2}, "alpha")
        e.force_sync()
        e.stage_update({"v": 3}, "alpha")
        target = [z for z in (e.project_path / "checkpoints").rglob("*.3ps")
                  if z.name == Path(cp).name]
        assert target
        damage(target[0], how)
        verified = e.verify_checkpoint(cp)
        restored = e.restore_checkpoint(cp)
        got = e.read_chunk("alpha")
        e.detach()
        assert verified is False
        assert restored is False
        assert got == {"status": "ok", "data": {"v": 3}}
        e = make(d)
        after = e.read_chunk("alpha")
        e.detach()
        assert after == {"status": "ok", "data": {"v": 3}}


@pytest.mark.parametrize("end", ["crash", "close"])
def test_restored_checkpoint_survives_crash_or_close(end):
    """User restores a checkpoint, then the app crashes or closes: the
    checkpoint state is what reopens, a page added later is gone, and the
    later unsaved edit does not come back from the journal."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        cp = e.create_checkpoint()
        e.stage_update({"v": 2}, "alpha")
        e.stage_update({"v": "later"}, "beta")
        e.force_sync()
        e.stage_update({"v": 3}, "alpha")           # unsaved, in the journal
        assert e.restore_checkpoint(cp)
        if end == "crash":
            crash(e)
        else:
            e.detach()
        e = make(d)
        state = {n: e.read_chunk(n) for n in e.list_chunks()}
        e.detach()
        assert state == {"alpha": {"status": "ok", "data": {"v": 1}}}


def test_manual_checkpoints_are_never_pruned_and_auto_are_capped():
    """User makes manual checkpoints, then opens and closes the project many
    times: every manual checkpoint is still there and verifies; at most 5
    auto checkpoints are kept; the latest data is intact."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 0}, "alpha")
        manual = [e.create_checkpoint(label="manual", notes=f"n{i}") for i in range(2)]
        assert all(manual)
        e.detach()
        for i in range(1, 8):
            e = make(d)
            e.stage_update({"v": i}, "alpha")
            e.detach()
        e = make(d)
        ok = [e.verify_checkpoint(m) for m in manual]
        autos = list((e.project_path / "checkpoints" / "auto").glob("*.3ps"))
        mans = list((e.project_path / "checkpoints" / "manual").glob("*.3ps"))
        got = e.read_chunk("alpha")
        e.detach()
        assert ok == [True, True]
        assert len(mans) == 2
        assert 1 <= len(autos) <= 5
        assert got == {"status": "ok", "data": {"v": 7}}


@settings(max_examples=25)
@given(st.dictionaries(names, payloads, min_size=1, max_size=3), st.booleans())
def test_checkpoint_round_trip_is_exact_in_both_formats(state, readable):
    """User checkpoints a project, deletes or changes every page, restores and
    reopens: every page is exactly as it was at the checkpoint."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        for n, v in state.items():
            e.stage_update(v, n)
        cp = e.create_checkpoint()
        assert e.verify_checkpoint(cp)
        for n in list(state):
            e.delete_chunk(n)
        e.stage_update({"junk": True}, "zzz")
        e.force_sync()
        assert e.restore_checkpoint(cp)
        e.detach()
        e = make(d, readable=readable)
        got = {n: e.read_chunk(n) for n in e.list_chunks()}
        e.detach()
        assert got == {n: {"status": "ok", "data": v} for n, v in state.items()}


# ── two instances, project admin ─────────────────────────────────────────────

def test_denied_second_instance_cannot_change_any_data():
    """The project is open in one window; a second window opens it too and
    tries to save, delete, restore and store blobs: the first window's data on
    disk is unchanged, and the project stays locked to the first window."""
    with tmpdir() as d:
        owner = make(d)
        owner.stage_update({"v": 1}, "alpha")
        owner.store_blob(b"photo", "pic.bin")
        cp = owner.create_checkpoint()
        owner.stage_update({"v": 2}, "alpha")
        owner.force_sync()
        before = snapshot(owner.project_path / "chunks")
        other = make(d)
        assert not other.is_active()
        attempts = [
            lambda: other.stage_update({"v": "intruder"}, "alpha"),
            other.force_sync,
            lambda: other.delete_chunk("alpha"),
            lambda: other.restore_checkpoint(cp),
            lambda: other.store_blob(b"intruder", "pic.bin", overwrite=True),
            lambda: other.delete_blob("pic.bin"),
            other.detach,
        ]
        for attempt in attempts:
            with contextlib.suppress(RuntimeError):   # refusing loudly is fine
                attempt()
        third = make(d)
        third_active = third.is_active()
        if third_active:
            crash(third)
        after = snapshot(owner.project_path / "chunks")
        a = owner.read_chunk("alpha")
        blob = owner.fetch_blob("pic.bin")
        owner.detach()
        assert not third_active, "second window's close released the owner's lock"
        assert after == before
        assert a == {"status": "ok", "data": {"v": 2}}
        assert blob == b"photo"


def test_new_project_with_existing_id_never_overwrites_it():
    """User creates a new project with the same id as an existing one: the
    existing project's data is untouched."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": "mine"}, "alpha")
        e.detach()
        n, status = Engine.new("p", base_dir=d, debounce_delay=999, force_save_delay=999)
        if n is not None:
            n.stage_update({"v": "new"}, "alpha")
            n.detach()
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": {"v": "mine"}}


def test_unconfirmed_project_delete_keeps_everything():
    """User clicks delete project but does not confirm: every page stays."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.delete_project(confirmed=False)
        e.detach()
        e = make(d)
        got = e.read_chunk("alpha")
        e.detach()
        assert got == {"status": "ok", "data": {"v": 1}}


def test_rename_and_user_meta_do_not_touch_chunk_data():
    """User renames the project and edits its metadata, then the app crashes:
    every page is unchanged, including one edited but not yet written."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.force_sync()
        e.stage_update({"v": 2}, "beta")
        e.rename("Renamed ü")
        e.write_user_meta("client", "ACME")
        crash(e)
        e = make(d)
        got = (e.read_chunk("alpha"), e.read_chunk("beta"))
        e.detach()
        assert got == ({"status": "ok", "data": {"v": 1}},
                       {"status": "ok", "data": {"v": 2}})


def test_reading_a_closed_project_changes_nothing_and_recovers():
    """Comparison reads a closed project whose current file is damaged: it
    gets the backup marked recovered, not one byte on disk changes, and no
    lock is taken."""
    with tmpdir() as d:
        e = make(d)
        e.stage_update({"v": 1}, "alpha")
        e.stage_update({"v": "b"}, "beta")
        e.detach()
        damage(copy_paths(e, "alpha")[0], "flip")
        before = snapshot(e.project_path)
        a = Engine.read_closed_chunk(e.project_path, "alpha")
        b = Engine.read_closed_chunk(e.project_path, "beta")
        m = Engine.read_closed_chunk(e.project_path, "ghost")
        after = snapshot(e.project_path)
        assert a == {"status": "recovered", "data": {"v": 1}}
        assert b == {"status": "ok", "data": {"v": "b"}}
        assert m["status"] == "missing"
        assert after == before
        assert not (e.project_path / ".lock").exists()


# ── blobs ────────────────────────────────────────────────────────────────────

@settings(max_examples=30)
@given(st.binary(max_size=4000))
def test_stored_blob_survives_crash_byte_for_byte(raw):
    """User attaches a file, then the app crashes: the file reads back with
    exactly the same bytes."""
    with tmpdir() as d:
        e = make(d)
        name = e.store_blob(raw, "file.bin")
        crash(e)
        e = make(d)
        got = e.fetch_blob(name) if name else None
        e.detach()
        assert name is not None
        assert got == raw


def test_storing_a_blob_without_overwrite_keeps_the_original():
    """User attaches a second file with the same name without overwrite: the
    first file keeps its bytes under its own name."""
    with tmpdir() as d:
        e = make(d)
        first = e.store_blob(b"first", "f.bin")
        second = e.store_blob(b"second", "f.bin")
        e.detach()
        e = make(d)
        got1 = e.fetch_blob(first)
        got2 = e.fetch_blob(second) if second else None
        e.detach()
        assert got1 == b"first"
        assert second is None or (second != first and got2 == b"second")


def test_damaged_blob_is_never_returned_as_good_silently():
    """An attached file is damaged on disk: fetching it either fails or is
    reported, never returns the wrong bytes as if they were fine."""
    with tmpdir() as d:
        e = make(d)
        name = e.store_blob(b"original-bytes-0123456789", "f.bin")
        e.detach()
        files = [p for p in (e.project_path / "blobs").iterdir() if p.is_file()]
        assert files
        for p in files:
            damage(p, "flip")
        faults = []
        e = make(d, on_fault=faults.append)
        got = e.fetch_blob(name)
        e.detach()
        assert got == b"original-bytes-0123456789" or got is None or faults


# ── stateful model: saves, crashes, reopens, damage, deletes ─────────────────

MODEL_NAMES = st.sampled_from(["alpha", "beta", "gamma"])


class DamageModel(RuleBasedStateMachine):
    """Engine against a plain dict, with disk damage thrown in. Invariant:
    every read is the last saved value (ok), or a value the user saved for
    that same chunk and was told about (recovered), or reported lost."""

    def __init__(self):
        super().__init__()
        self.d = tempfile.mkdtemp()
        self.faults = []
        self.e = make(self.d, on_fault=self.faults.append)
        self.model = {}          # name -> value the user expects
        self.history = {}        # name -> values saved since last delete
        self.lost = set()        # names reported lost; may read lost/missing

    def _open(self):
        self.faults = []
        self.e = make(self.d, on_fault=self.faults.append)

    @rule(n=MODEL_NAMES, v=payloads)
    def stage(self, n, v):
        self.e.stage_update(v, n)
        self.model[n] = v
        self.history.setdefault(n, []).append(v)
        self.lost.discard(n)

    @rule()
    def sync(self):
        self.e.force_sync()

    @rule(n=MODEL_NAMES)
    def delete(self, n):
        self.e.delete_chunk(n)
        self.model.pop(n, None)
        self.history.pop(n, None)
        self.lost.discard(n)

    @rule()
    def reopen(self):
        self.e.detach()
        self._open()

    @rule()
    def crash_reopen(self):
        crash(self.e)
        self._open()

    @rule(n=MODEL_NAMES, which=st.sampled_from(DAMAGE_SETS),
          how=st.sampled_from(["flip", "truncate"]))
    def damage_disk(self, n, which, how):
        for i in which:
            damage(copy_paths(self.e, n)[i], how)

    @invariant()
    def never_silently_wrong(self):
        for n in ["alpha", "beta", "gamma"]:
            r = self.e.read_chunk(n)
            s, data = r["status"], r["data"]
            if s == "ok":
                assert n in self.model, f"{n} came back after delete: {data}"
                assert data == self.model[n], f"{n} silently wrong"
            elif s == "recovered":
                assert n in self.history, f"{n} recovered after delete"
                assert data in self.history[n], f"{n} recovered foreign data"
                assert mentions(self.faults, n), f"{n} recovered, not reported"
                self.model[n] = data        # the user has been told
            elif s == "lost":
                assert n in self.history or n in self.lost, f"{n} lost after delete"
                assert mentions(self.faults, n), f"{n} lost, not reported"
                # model kept: a file put back as it was may read ok again,
                # and then it must be exactly the last saved value
                self.lost.add(n)
            else:
                assert s == "missing", s
                assert n not in self.model or n in self.lost, \
                    f"{n} silently missing; expected {self.model.get(n)}"

    def teardown(self):
        self.e.detach()
        shutil.rmtree(self.d, ignore_errors=True)


DamageModel.TestCase.settings = settings(max_examples=40, stateful_step_count=20,
                                         deadline=None)
TestDamageModel = DamageModel.TestCase


# ══ the user never gets stale data ═══════════════════════════════════════════
#
# A read must never return an older value as "ok" once a newer value was
# saved or staged for that chunk. An older value is only acceptable when it is
# marked "recovered" (and reported), because then the user knows.

OK = "ok"
BOTH = pytest.mark.parametrize("readable", [False, True])


def ver(k, name="alpha"):
    """A value that is unique per save, so any older one is recognisable."""
    return {"seq": k, "chunk": name, "pad": "ü" * (k % 5)}


def not_stale_ok(r, newest):
    """True unless the read is an older value passed off as ok."""
    return r["data"] == newest or r["status"] != OK


@BOTH
def test_read_right_after_stage_is_newest_before_autosave(readable):
    """User types several edits; each read right after an edit, before any
    autosave runs, shows that edit, never the value already on disk."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(ver(0), "alpha")
        e.force_sync()
        seen = []
        for k in range(1, 6):
            e.stage_update(ver(k), "alpha")
            seen.append(e.read_chunk("alpha"))
            seen.append({"status": OK, "data": e.fetch_chunk("alpha")})
        e.detach()
        assert seen == [{"status": OK, "data": ver(k)} for k in range(1, 6) for _ in (0, 1)]


@BOTH
def test_quick_successive_saves_never_read_older_while_autosave_runs(readable):
    """User saves many times in quick succession while autosave keeps
    writing in the background: the read after each save is that save, a
    second thread reading all the while never sees the value go backwards,
    and after reopen the last save is what is there."""
    with tmpdir() as d:
        e = make(d, readable=readable, debounce_delay=0.005, force_save_delay=0.02)
        e.stage_update(ver(-1), "alpha")
        e.force_sync()
        stop, backwards, wrong = threading.Event(), [], []

        def reader():
            last = -1
            while not stop.is_set():
                r = e.read_chunk("alpha")
                seq = r["data"].get("seq")
                if r["status"] != OK or seq is None or seq < last:
                    backwards.append((last, r))
                    return
                last = seq

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        for k in range(120):
            e.stage_update(ver(k), "alpha")
            r = e.read_chunk("alpha")
            if r != {"status": OK, "data": ver(k)}:
                wrong.append((k, r))
            if k % 6 == 0:
                threading.Event().wait(0.01)
        threading.Event().wait(0.2)
        stop.set()
        t.join(5)
        e.detach()
        e = make(d, readable=readable)
        final = e.read_chunk("alpha")
        e.detach()
        assert wrong == []
        assert backwards == []
        assert final == {"status": OK, "data": ver(119)}


@BOTH
@pytest.mark.parametrize("synced", [False, True])
def test_many_quick_saves_then_crash_reopens_the_last_one(readable, synced):
    """User saves 25 times in a row on three pages (each written to disk, or
    only staged) and the app is killed: every page reopens at its last save."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        for k in range(25):
            for n in ("alpha", "beta", "gamma"):
                e.stage_update(ver(k, n), n)
            if synced:
                e.force_sync()
        crash(e)
        e = make(d, readable=readable)
        got = {n: e.read_chunk(n) for n in ("alpha", "beta", "gamma")}
        e.detach()
        assert got == {n: {"status": OK, "data": ver(24, n)} for n in got}


@BOTH
@pytest.mark.parametrize("end", ["crash", "close"])
def test_two_sessions_in_a_row_reopen_the_second_sessions_save(readable, end):
    """User saves v1 in one session and v2 in the next: the third session,
    read_closed_chunk, and the backup after damage all give v2, not v1."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(ver(1), "alpha")
        e.detach()
        e = make(d, readable=readable)
        assert e.read_chunk("alpha") == {"status": OK, "data": ver(1)}
        e.stage_update(ver(2), "alpha")
        if end == "crash":
            e.force_sync()
            crash(e)
            e = make(d, readable=readable)
            assert e.read_chunk("alpha") == {"status": OK, "data": ver(2)}
        e.detach()
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        e = make(d, readable=readable)
        third = e.read_chunk("alpha")
        damage(copy_paths(e, "alpha")[0], "flip")
        after_damage = e.read_chunk("alpha")
        e.detach()
        assert closed == {"status": OK, "data": ver(2)}
        assert third == {"status": OK, "data": ver(2)}
        assert after_damage["data"] == ver(2)


@BOTH
@pytest.mark.parametrize("when", ["closed", "open"])
@pytest.mark.parametrize("how", ["flip", "truncate", "delete"])
def test_stale_backup_is_marked_recovered_never_ok(readable, when, how):
    """User saved v1, v2, v3; the current file and its mirror are damaged so
    only the previous save (v2) is left. Every read in that session, and
    read_closed_chunk, either gives v3 or says 'recovered': v2 is never
    passed off as 'ok'."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        for k in (1, 2, 3):
            e.stage_update(ver(k), "alpha")
            e.force_sync()
        if when == "closed":
            e.detach()
            for p in copy_paths(e, "alpha")[:2]:
                damage(p, how)
            closed = Engine.read_closed_chunk(e.project_path, "alpha")
            faults = []
            e = make(d, readable=readable, on_fault=faults.append)
        else:
            closed = None
            faults = []
            e.on_fault = faults.append
            for p in copy_paths(e, "alpha")[:2]:
                damage(p, how)
        reads = [e.read_chunk("alpha") for _ in range(3)]
        e.detach()
        for r in reads + ([closed] if closed else []):
            assert r["data"] in (ver(2), ver(3)), r
            assert not_stale_ok(r, ver(3)), f"stale v2 returned as ok: {r}"
        assert mentions(faults, "alpha")


@BOTH
def test_stale_backup_never_beats_the_current_file(readable):
    """User saved v1, v2, v3; only the backups are damaged or replaced by
    older copies: the read is v3 ok, the current file always wins."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        for k in (1, 2, 3):
            e.stage_update(ver(k), "alpha")
            e.force_sync()
        lcca, bak, ebak = copy_paths(e, "alpha")
        e.detach()
        bak.write_bytes(ebak.read_bytes())          # mirror is now one behind
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        assert got == {"status": OK, "data": ver(3)}
        assert closed == {"status": OK, "data": ver(3)}


@BOTH
@pytest.mark.parametrize("end", ["crash", "close"])
def test_restore_then_new_save_keeps_the_new_save(readable, end):
    """User restores a checkpoint (v1), then saves v3: reads show v3 right
    away, and after a crash or close; neither the checkpoint's v1 nor the
    pre-restore v2 comes back as ok."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(ver(1), "alpha")
        cp = e.create_checkpoint()
        e.stage_update(ver(2), "alpha")
        e.force_sync()
        assert e.restore_checkpoint(cp)
        assert e.read_chunk("alpha") == {"status": OK, "data": ver(1)}
        e.stage_update(ver(3), "alpha")
        now = e.read_chunk("alpha")
        if end == "crash":
            crash(e)
        else:
            e.detach()
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        assert now == {"status": OK, "data": ver(3)}
        assert got == {"status": OK, "data": ver(3)}
        assert closed == {"status": OK, "data": ver(3)}


@BOTH
@pytest.mark.parametrize("synced_old", [False, True])
@pytest.mark.parametrize("synced_new", [False, True])
@pytest.mark.parametrize("end", ["crash", "close"])
def test_delete_then_resave_never_brings_back_the_old_value(readable, synced_old,
                                                            synced_new, end):
    """User deletes a page and saves a new one under the same name: right
    away, after a crash or close, and through read_closed_chunk, the page is
    the new value, never the value from before the delete."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(ver(1), "alpha")
        if synced_old:
            e.force_sync()
        e.stage_update(ver(2), "alpha")
        e.delete_chunk("alpha")
        e.stage_update(ver(3), "alpha")
        now = e.read_chunk("alpha")
        if synced_new:
            e.force_sync()
        if end == "crash":
            crash(e)
        else:
            e.detach()
        e = make(d, readable=readable)
        got = e.read_chunk("alpha")
        e.detach()
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        assert now == {"status": OK, "data": ver(3)}
        assert got == {"status": OK, "data": ver(3)}
        assert closed == {"status": OK, "data": ver(3)}


@BOTH
def test_read_closed_chunk_after_close_is_the_last_save(readable):
    """Comparison reads a project the user just closed: every page is its
    last save, across several sessions and several pages."""
    with tmpdir() as d:
        last = {}
        for s in range(3):
            e = make(d, readable=readable)
            for k in range(3):
                for n in ("alpha", "beta"):
                    if (s + k + len(n)) % 2:
                        e.stage_update(ver(10 * s + k, n), n)
                        last[n] = ver(10 * s + k, n)
            e.detach()
            for n, v in last.items():
                assert Engine.read_closed_chunk(e.project_path, n) == {"status": OK, "data": v}


@BOTH
def test_read_closed_chunk_after_crash_is_not_stale(readable):
    """Comparison reads a project whose app crashed with an edit still in the
    crash journal: it gives that edit, or does not call the older disk value
    'ok', since reopening the project would show the newer edit."""
    with tmpdir() as d:
        e = make(d, readable=readable)
        e.stage_update(ver(1), "alpha")
        e.force_sync()
        e.stage_update(ver(2), "alpha")
        crash(e)
        closed = Engine.read_closed_chunk(e.project_path, "alpha")
        e = make(d, readable=readable)
        reopened = e.read_chunk("alpha")
        e.detach()
        assert reopened == {"status": OK, "data": ver(2)}
        assert not_stale_ok(closed, ver(2)), f"older value returned as ok: {closed}"


@BOTH
def test_project_reopened_after_first_instance_closes_shows_its_last_save(readable):
    """Window A has the project open; window B is refused. A saves v2 and
    closes. B's old handle must not show or write the stale v1; a fresh open
    shows v2."""
    with tmpdir() as d:
        a = make(d, readable=readable)
        a.stage_update(ver(1), "alpha")
        a.force_sync()
        b = make(d, readable=readable)
        assert not b.is_active()
        a.stage_update(ver(2), "alpha")
        a.detach()
        b_read = None
        with contextlib.suppress(RuntimeError):
            b_read = b.read_chunk("alpha")
        with contextlib.suppress(RuntimeError):
            b.stage_update(ver(1), "alpha")
            b.force_sync()
        with contextlib.suppress(RuntimeError):
            b.detach()
        c, status = Engine.open("p", base_dir=d, readable=readable,
                                debounce_delay=999, force_save_delay=999)
        got = c.read_chunk("alpha") if c is not None and c.is_active() else None
        if c is not None:
            c.detach()
        assert b_read is None or not_stale_ok(b_read, ver(2)), f"stale read: {b_read}"
        assert got == {"status": OK, "data": ver(2)}


@BOTH
def test_second_session_by_a_new_instance_sees_first_sessions_save(readable):
    """Two windows open the project one after the other: the second sees
    exactly what the first saved last, including its final unsynced edit."""
    with tmpdir() as d:
        a, _ = Engine.new("p", base_dir=d, readable=readable,
                          debounce_delay=999, force_save_delay=999)
        for k in range(4):
            a.stage_update(ver(k), "alpha")
        a.force_sync()
        a.stage_update(ver(9), "alpha")             # never force-synced
        a.detach()
        b, _ = Engine.open("p", base_dir=d, readable=readable,
                           debounce_delay=999, force_save_delay=999)
        got = b.read_chunk("alpha")
        b.detach()
        assert got == {"status": OK, "data": ver(9)}


# ── stateful model: the newest value per chunk ───────────────────────────────

class StaleModel(RuleBasedStateMachine):
    """Tracks the newest value saved for each chunk across saves, syncs,
    crashes, clean reopens (in either storage format), deletes, checkpoint
    restores and damage to the current file. Invariant: a chunk read as ok
    is exactly its newest value; an older one is only allowed as recovered."""

    def __init__(self):
        super().__init__()
        self.d = tempfile.mkdtemp()
        self.readable = False
        self.e = make(self.d)
        self.newest = {}
        self.k = 0
        self.cps = []                     # (zip_name, newest at that time)

    @rule(n=MODEL_NAMES)
    def stage(self, n):
        self.k += 1
        v = ver(self.k, n)
        self.e.stage_update(v, n)
        self.newest[n] = v
        r = self.e.read_chunk(n)
        assert r == {"status": OK, "data": v}, f"read right after save is stale: {r}"

    @rule()
    def sync(self):
        self.e.force_sync()

    @rule(n=MODEL_NAMES)
    def delete(self, n):
        self.e.delete_chunk(n)
        self.newest.pop(n, None)

    @rule(readable=st.booleans())
    def reopen(self, readable):
        self.e.detach()
        for n, v in self.newest.items():
            r = Engine.read_closed_chunk(self.e.project_path, n)
            assert r["status"] in (OK, "recovered"), f"read_closed_chunk: {r}"
            assert not_stale_ok(r, v), f"read_closed_chunk stale: {r}, newest {v}"
        self.readable = readable
        self.e = make(self.d, readable=readable)

    @rule()
    def crash_reopen(self):
        crash(self.e)
        self.e = make(self.d, readable=self.readable)

    @rule()
    def checkpoint(self):
        cp = self.e.create_checkpoint()
        if cp:
            self.cps.append((cp, dict(self.newest)))

    @rule(i=st.integers(min_value=0, max_value=3))
    def restore(self, i):
        if not self.cps:
            return
        cp, state = self.cps[i % len(self.cps)]
        if self.e.restore_checkpoint(cp):
            self.newest = dict(state)

    @rule(n=MODEL_NAMES)
    def damage_current_file(self, n):
        damage(copy_paths(self.e, n)[0], "flip")

    @invariant()
    def never_stale(self):
        for n in ["alpha", "beta", "gamma"]:
            r = self.e.read_chunk(n)
            if n in self.newest:
                assert r["status"] in (OK, "recovered"), r
                assert not_stale_ok(r, self.newest[n]), \
                    f"{n}: older value as ok, newest is {self.newest[n]}: {r}"
                assert r["data"]["chunk"] == n, f"{n} shows another chunk: {r}"
            else:
                assert r["status"] == "missing", f"{n} deleted but read {r}"

    def teardown(self):
        self.e.detach()
        shutil.rmtree(self.d, ignore_errors=True)


StaleModel.TestCase.settings = settings(max_examples=40, stateful_step_count=20,
                                        deadline=None)
TestStaleModel = StaleModel.TestCase


# ══ fault codes ══════════════════════════════════════════════════════════════

def test_every_fault_call_fills_exactly_its_template():
    """Each _handle_error / Fault.of call passes the fields its code's template
    uses, no more and no fewer: a wrong name would raise KeyError just when an
    error is being reported. Read from the engine's source, so every call is
    checked, also those no other test reaches."""
    src = Path(sc.__file__).read_text(encoding="utf-8")
    checked = 0
    for node in ast.walk(ast.parse(src)):
        if not (isinstance(node, ast.Call)
                and getattr(node.func, "attr", "") in ("_handle_error", "of")
                and node.args):
            continue
        arg = node.args[0]
        branches = [arg.body, arg.orelse] if isinstance(arg, ast.IfExp) else [arg]
        if not all(isinstance(b, ast.Attribute) and getattr(b.value, "id", "") == "FaultCode"
                   for b in branches):
            continue  # the generic call inside _handle_error itself
        given = {k.arg for k in node.keywords}
        for b in branches:
            code = FaultCode[b.attr]
            wanted = {f for _, f, _, _ in string.Formatter().parse(code.template) if f}
            assert given == wanted, f"line {node.lineno}: {code.name} wants {wanted}, gets {given}"
            checked += 1
    assert checked >= 40


def test_fault_numbers_and_levels():
    """Every number is SCE-E### or SCE-W###, unique, and its level follows the letter."""
    numbers = [c.value for c in FaultCode]
    assert len(numbers) == len(set(numbers))
    for c in FaultCode:
        assert re.fullmatch(r"SCE-[EW]\d{3}", c.value), c
        fields = {f: "x" for _, f, _, _ in string.Formatter().parse(c.template) if f}
        f = Fault.of(c, **fields)
        assert f.level == (FaultLevel.WARNING if c.value[4] == "W" else FaultLevel.ERROR)
        assert str(f) == f"{c.value}: {f.message}"
