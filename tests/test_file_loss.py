"""Black-box tests: what the user sees when the save engine's files on disk go missing.

Every test builds a throw-away project in a temp folder, saves real data in four
chunks, deletes or empties files on disk, and then checks exactly what comes back.

Files seen on disk (learned by looking, not by reading the engine):

    <project>/.lock                      held while the project is open (PID, start time, computer, window token)
    <project>/version.json               project meta: versions, clean_close flag, close_count
    <project>/wal.log                    journal of edits staged but not yet written; gone after a save
    <project>/manifest.json              hash of every chunk's .lcca and .ebak; written at creation and on every save
    <project>/blob_manifest.json         hash of every blob; written when a blob is stored
    <project>/chunks/<name>.lcca         main copy of a chunk (newest save)
    <project>/chunks_bak/<name>.lcca.bak copy of the newest save
    <project>/chunks_bak/<name>.lcca.ebak copy of the save before it
    <project>/blobs/<name>.blob          raw blob bytes
    <project>/checkpoints/auto|manual/*.3ps (+ .sha256)  zip snapshots; one is made on every clean close

User-side rules the expectations follow:
    * the newest save that still exists on disk comes back;
    * data from an older copy never says OK on the first open after the loss;
    * data that was saved and is gone says LOST and a message names it;
    * when manifest.json is lost, every open says the files can't be confirmed
      (FaultCode.MANIFEST_UNVERIFIED) until the user runs recover_manifest;
    * nothing is mixed between chunks; a new save after a loss works and survives reopening.
"""

import json
import os
import shutil
import tempfile

import pytest

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine as Engine, ChunkStatus
from three_ps_lcca_gui.core.safechunk_engine import FaultCode, FaultLevel


# ── helpers ──────────────────────────────────────────────────────────────────

PID = "p"
NAMES = ["alpha", "beta", "gamma", "delta"]
OK, RECOVERED, LOST, MISSING = (
    ChunkStatus.OK, ChunkStatus.RECOVERED, ChunkStatus.LOST, ChunkStatus.MISSING)
COPY = {
    "main": "chunks/{n}.lcca",
    "bak": "chunks_bak/{n}.lcca.bak",
    "ebak": "chunks_bak/{n}.lcca.ebak",
}
COMBOS = [
    (),
    ("main",),
    ("bak",),
    ("ebak",),
    ("main", "bak"),
    ("main", "ebak"),
    ("bak", "ebak"),
    ("main", "bak", "ebak"),
]
ALL3 = ("main", "bak", "ebak")
NO_DEAD_PID = 999999  # not a multiple of 4: never a real Windows PID


def data(name, i):
    return {"chunk": name, "v": i, "note": f"{name} save {i}", "items": [i, i * 10]}


def open_engine(tmp):
    faults = []
    e = Engine(PID, base_dir=tmp, debounce_delay=999, force_save_delay=999,
               on_fault=faults.append)
    return e, faults


def crash(e):
    e._stop_scheduler()
    e._engine_active = False
    e.lock_path.unlink(missing_ok=True)


def save_three_times(e):
    for i in (1, 2, 3):
        for n in NAMES:
            e.stage_update(data(n, i), n)
        assert e.force_sync() is True


def new_project(tmp, reopened):
    """Saves every chunk three times. reopened=True: the project was closed once and opened again."""
    e, faults = open_engine(tmp)
    save_three_times(e)
    if reopened:
        e.detach()
        e, faults = open_engine(tmp)
    return e, faults


def proj(tmp):
    return os.path.join(tmp, PID)


def delete_copies(tmp, name, which):
    for w in which:
        os.remove(os.path.join(proj(tmp), COPY[w].format(n=name)))


def remove(tmp, rel):
    p = os.path.join(proj(tmp), rel)
    if os.path.isdir(p):
        shutil.rmtree(p)
    else:
        os.remove(p)


def empty(tmp, rel):
    open(os.path.join(proj(tmp), rel), "wb").close()


def codes(faults):
    return [f.code for f in faults]


def about(faults, name):
    """Faults whose message names *name* (a chunk or blob name, not wording)."""
    return [f for f in faults if name in f.message]


def read(e, name):
    r = e.read_chunk(name)
    return r["status"], r["data"]


def files_on_disk(tmp):
    out = set()
    for root, _dirs, files in os.walk(proj(tmp)):
        for f in files:
            out.add(os.path.relpath(os.path.join(root, f), proj(tmp)).replace("\\", "/"))
    return out


def expected_after(which):
    """(allowed statuses, data, message required) for alpha after `which` copies are deleted."""
    if set(which) == set(ALL3):
        return {LOST}, {}, True
    if "main" in which and "bak" in which:
        return {RECOVERED}, data("alpha", 2), True        # only the older copy is left
    if "main" in which:
        return {OK, RECOVERED}, data("alpha", 3), True    # the .bak copy holds the newest save
    return {OK}, data("alpha", 3), False


def check_alpha(e, faults, which):
    allowed, want, msg = expected_after(which)
    status, got = read(e, "alpha")
    assert got == want
    assert status in allowed
    if msg:
        assert about(faults, "alpha"), faults
    else:
        assert faults == []
    for n in ("beta", "gamma", "delta"):
        assert read(e, n) == (OK, data(n, 3))
        assert not about(faults, n), faults
    return status, got


def check_alpha_again(e, faults, which, first):
    """Second reopen: the loss or the repair stays the same."""
    first_status, first_data = first
    status, got = read(e, "alpha")
    assert got == first_data
    if first_status == LOST:
        assert status == LOST
        assert about(faults, "alpha"), faults
    else:
        assert status in {OK, RECOVERED}
    if not expected_after(which)[2]:
        assert faults == []
    for n in ("beta", "gamma", "delta"):
        assert read(e, n) == (OK, data(n, 3))


def combo_params(with_session):
    out = []
    for which in COMBOS:
        cid = "+".join(which) or "nothing"
        if with_session:
            for first in (True, False):
                sid = "first_session" if first else "reopened_project"
                out.append(pytest.param(which, first, id=f"{sid}-{cid}"))
        else:
            out.append(pytest.param(which, id=cid))
    return out


@pytest.fixture
def tmp():
    d = tempfile.mkdtemp()
    yield d
    shutil.rmtree(d, ignore_errors=True)


# ── 1. which files exist ─────────────────────────────────────────────────────

def chunk_files():
    out = set()
    for n in NAMES:
        out |= {f"chunks/{n}.lcca", f"chunks_bak/{n}.lcca.bak", f"chunks_bak/{n}.lcca.ebak"}
    return out


def test_files_while_open_after_three_saves(tmp):
    """While the project is open and saved: the lock, the meta file, the manifest and three copies per chunk."""
    e, _ = new_project(tmp, reopened=False)
    assert files_on_disk(tmp) == {".lock", "version.json", "manifest.json"} | chunk_files()
    e.detach()


def test_unsaved_edit_is_written_to_the_journal(tmp):
    """An edit not yet saved sits in wal.log; the save writes it and clears the journal."""
    e, _ = new_project(tmp, reopened=False)
    e.stage_update(data("alpha", 4), "alpha")
    assert "wal.log" in files_on_disk(tmp)
    assert e.force_sync() is True
    assert "wal.log" not in files_on_disk(tmp)
    e.detach()


def test_files_after_clean_close(tmp):
    """After a clean close: no lock, a manifest, a blob manifest, and one auto-close checkpoint."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    files = files_on_disk(tmp)
    cps = {f for f in files if f.startswith("checkpoints/")}
    assert files - cps == {"version.json", "manifest.json", "blob_manifest.json"} | chunk_files()
    assert len(cps) == 2
    zips = [f for f in cps if f.endswith(".3ps")]
    assert len(zips) == 1 and zips[0].startswith("checkpoints/auto/cp_auto_close_")
    assert zips[0] + ".sha256" in cps


def test_files_after_crash(tmp):
    """After a crash in the first session: the manifest is there (written at each save); no checkpoint."""
    e, _ = new_project(tmp, reopened=False)
    crash(e)
    assert files_on_disk(tmp) == {"version.json", "manifest.json"} | chunk_files()


def test_backup_copies_hold_newest_and_previous_save(tmp):
    """.bak holds the newest save, .ebak the save before it (seen by reading each copy alone)."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    p = proj(tmp)
    delete_copies(tmp, "alpha", ("main", "ebak"))
    assert Engine.read_closed_chunk(p, "alpha")["data"] == data("alpha", 3)
    delete_copies(tmp, "beta", ("main", "bak"))
    assert Engine.read_closed_chunk(p, "beta")["data"] == data("beta", 2)


# ── 3a. chunk copies deleted after a clean close ─────────────────────────────

@pytest.mark.parametrize("which", combo_params(with_session=False))
def test_copies_deleted_after_clean_close_then_reopen_twice(tmp, which):
    """The user closed the project; copies of alpha vanish; they open it twice."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    delete_copies(tmp, "alpha", which)
    e, faults = open_engine(tmp)
    first = check_alpha(e, faults, which)
    e.detach()
    e, faults = open_engine(tmp)
    check_alpha_again(e, faults, which, first)
    e.detach()


# ── 3b. deleted while open, read, saved again, closed, reopened ──────────────

@pytest.mark.parametrize("which,first_session", combo_params(with_session=True))
def test_copies_deleted_while_open_then_page_reads(tmp, which, first_session):
    """Copies of alpha vanish while the project is open; a page then reads alpha."""
    e, faults = new_project(tmp, reopened=not first_session)
    delete_copies(tmp, "alpha", which)
    check_alpha(e, faults, which)
    e.detach()


@pytest.mark.parametrize("which,first_session", [
    pytest.param(w, f, id=f"{'first_session' if f else 'reopened_project'}-{'+'.join(w) or 'nothing'}")
    for w in COMBOS for f in (True, False)])
def test_copies_deleted_while_open_then_new_save_survives_reopen(tmp, which, first_session):
    """After the loss the page sends its full data again; the new save must stick."""
    e, faults = new_project(tmp, reopened=not first_session)
    delete_copies(tmp, "alpha", which)
    read(e, "alpha")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    assert read(e, "alpha") == (OK, data("alpha", 4))
    e.detach()
    for _ in range(2):
        e, faults = open_engine(tmp)
        assert read(e, "alpha") == (OK, data("alpha", 4))
        for n in ("beta", "gamma", "delta"):
            assert read(e, n) == (OK, data(n, 3))
        assert faults == []
        e.detach()


# ── 3c. deleted while open, no further save, closed, reopened ────────────────

@pytest.mark.parametrize("which,first_session", combo_params(with_session=True))
def test_copies_deleted_while_open_then_closed_without_saving(tmp, which, first_session):
    """Copies of alpha vanish while open; the user closes without editing alpha; opens twice."""
    e, _ = new_project(tmp, reopened=not first_session)
    delete_copies(tmp, "alpha", which)
    e.detach()
    e, faults = open_engine(tmp)
    first = check_alpha(e, faults, which)
    e.detach()
    e, faults = open_engine(tmp)
    check_alpha_again(e, faults, which, first)
    e.detach()


# ── 3d. deleted after a crash ────────────────────────────────────────────────

@pytest.mark.parametrize("which,first_session", combo_params(with_session=True))
def test_copies_deleted_after_crash_then_reopen_twice(tmp, which, first_session):
    """The app crashed; copies of alpha vanish; the user opens the project twice."""
    e, _ = new_project(tmp, reopened=not first_session)
    crash(e)
    delete_copies(tmp, "alpha", which)
    e, faults = open_engine(tmp)
    first = check_alpha(e, faults, which)
    e.detach()
    e, faults = open_engine(tmp)
    check_alpha_again(e, faults, which, first)
    e.detach()


# ── 2. several chunks lose different files at once ───────────────────────────

MULTI = {"alpha": ("main",), "beta": ("main", "bak"), "gamma": ALL3, "delta": ("bak", "ebak")}
MULTI_WANT = {
    "alpha": ({OK, RECOVERED}, data("alpha", 3)),
    "beta": ({RECOVERED}, data("beta", 2)),
    "gamma": ({LOST}, {}),
    "delta": ({OK}, data("delta", 3)),
}


def check_multi(e, faults):
    for n, (allowed, want) in MULTI_WANT.items():
        status, got = read(e, n)
        assert got == want, n
        assert status in allowed, n
    for n in ("alpha", "beta", "gamma"):
        assert about(faults, n), (n, faults)
    assert not about(faults, "delta"), faults


def delete_multi(tmp):
    for n, which in MULTI.items():
        delete_copies(tmp, n, which)


@pytest.mark.parametrize("when", ["after_clean_close", "while_open_then_read",
                                  "while_open_then_close", "after_crash"])
def test_four_chunks_lose_different_files(tmp, when):
    """alpha loses its main file, beta main+bak, gamma all three, delta both backups."""
    e, faults = new_project(tmp, reopened=True)
    if when == "after_clean_close":
        e.detach()
        delete_multi(tmp)
    elif when == "while_open_then_read":
        delete_multi(tmp)
        check_multi(e, faults)
        e.detach()
        return
    elif when == "while_open_then_close":
        delete_multi(tmp)
        e.detach()
    else:
        crash(e)
        delete_multi(tmp)
    e, faults = open_engine(tmp)
    check_multi(e, faults)
    e.detach()


def test_four_chunks_new_saves_after_losses_survive(tmp):
    """After mixed losses every page saves again; all four chunks come back new, twice."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    delete_multi(tmp)
    e, _ = open_engine(tmp)
    for n in NAMES:
        e.stage_update(data(n, 7), n)
    assert e.force_sync() is True
    e.detach()
    for _ in range(2):
        e, faults = open_engine(tmp)
        for n in NAMES:
            assert read(e, n) == (OK, data(n, 7))
        assert faults == []
        e.detach()


def test_lost_chunk_saved_again_survives_reopen(tmp):
    """alpha came back LOST; the page saves it again; it opens OK twice."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (LOST, {})
    e.stage_update(data("alpha", 10), "alpha")
    assert e.force_sync() is True
    e.detach()
    for _ in range(2):
        e, faults = open_engine(tmp)
        assert read(e, "alpha") == (OK, data("alpha", 10))
        assert faults == []
        e.detach()


# ── read with the project closed (comparison page) ───────────────────────────

@pytest.mark.parametrize("which", combo_params(with_session=False))
def test_read_closed_project_after_copies_deleted(tmp, which):
    """The comparison page reads alpha from a closed project after copies vanish."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    delete_copies(tmp, "alpha", which)
    allowed, want, _msg = expected_after(which)
    r = Engine.read_closed_chunk(proj(tmp), "alpha")
    assert r["data"] == want
    assert r["status"] in allowed
    assert Engine.read_closed_chunk(proj(tmp), "beta") == {"status": OK, "data": data("beta", 3)}


@pytest.mark.xfail(strict=True, reason=(
    "known limit: with manifest.json gone, read_closed_chunk says MISSING with data {} for "
    "a chunk that was saved and lost all copies, instead of LOST"))
def test_read_closed_project_manifest_and_all_copies_deleted(tmp):
    """A saved chunk whose copies and manifest are gone must read LOST, not MISSING."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    remove(tmp, "manifest.json")
    delete_copies(tmp, "alpha", ALL3)
    assert Engine.read_closed_chunk(proj(tmp), "alpha") == {"status": LOST, "data": {}}


# ── 4. project-level files ───────────────────────────────────────────────────

def all_four_ok(e):
    for n in NAMES:
        assert read(e, n) == (OK, data(n, 3)), n


@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
@pytest.mark.parametrize("how", ["delete", "empty"])
@pytest.mark.parametrize("files", [
    ("manifest.json",),
    ("version.json",),
    ("manifest.json", "version.json"),
], ids=["manifest", "version", "manifest+version"])
def test_project_meta_files_lost_project_still_opens(tmp, files, how, when):
    """The manifest or meta file is deleted or emptied; the project opens with all data, twice.
    Without the manifest the files can't be confirmed, so each open says so."""
    e, _ = new_project(tmp, reopened=True)
    if when == "after_clean_close":
        e.detach()
    for f in files:
        (remove if how == "delete" else empty)(tmp, f)
    if when == "while_open":
        e.detach()
    for _ in range(2):
        e, faults = open_engine(tmp)
        all_four_ok(e)
        assert codes(faults) == ([FaultCode.MANIFEST_UNVERIFIED] if "manifest.json" in files else [])
        e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
@pytest.mark.parametrize("name", ["manifest.json", "version.json"])
def test_meta_file_rebuilt_by_next_clean_close(tmp, name, how):
    """The file is lost after a clean close; one open and close with no edit writes it again."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    (remove if how == "delete" else empty)(tmp, name)
    e, _ = open_engine(tmp)
    e.detach()
    path = os.path.join(proj(tmp), name)
    assert os.path.exists(path) and os.path.getsize(path) > 0


def test_manifest_lost_then_project_used_then_all_copies_lost(tmp):
    """manifest.json is lost; the user opens and closes the project; later alpha's copies
    vanish. The engine can't know alpha existed, so it reads MISSING, but every open
    says the files can't be confirmed."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "manifest.json")
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert codes(faults) == [FaultCode.MANIFEST_UNVERIFIED]
    e.detach()
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (MISSING, {})
    assert codes(faults) == [FaultCode.MANIFEST_UNVERIFIED]
    e.detach()


def test_manifest_recovered_then_all_copies_lost_says_lost(tmp):
    """manifest.json is lost and the user runs Recover Manifest: the warning says the files
    can't be confirmed; from then on a chunk that loses every copy reads LOST with a message."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "manifest.json")
    e, faults = open_engine(tmp)
    report = e.recover_manifest()
    assert report["ok"] is True
    assert "cannot confirm" in report["warning"]
    assert sorted(report["chunks"]) == sorted(NAMES)
    assert report["restored"] == [] and report["unreadable"] == []
    assert report["missing_since_checkpoint"] == []
    e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert faults == []
    e.detach()
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    check_alpha(e, faults, ALL3)
    e.detach()


def test_manifest_and_all_copies_lost_recover_names_the_chunk_from_the_checkpoint(tmp):
    """manifest.json and every copy of alpha are gone; Recover Manifest can't bring alpha
    back but names it, because the last checkpoint had it."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "manifest.json")
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    report = e.recover_manifest()
    assert report["ok"] is True
    assert report["missing_since_checkpoint"] == ["alpha"]
    assert report["checkpoint"].startswith("cp_auto_close_")
    assert sorted(report["chunks"]) == ["beta", "delta", "gamma"]
    e.detach()


def test_manifest_lost_and_main_file_lost_recover_restores_it(tmp):
    """manifest.json and alpha's main file are gone; Recover Manifest restores alpha
    from its backup and says so."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "manifest.json")
    e, faults = open_engine(tmp)
    remove(tmp, "chunks/alpha.lcca")
    report = e.recover_manifest()
    assert report["restored"] == ["alpha"]
    assert read(e, "alpha") == (RECOVERED, data("alpha", 3))
    e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert faults == []
    e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_manifest_lost_and_main_file_lost(tmp, how):
    """manifest.json and alpha's main file are gone; alpha comes back from .bak with a message."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    (remove if how == "delete" else empty)(tmp, "manifest.json")
    delete_copies(tmp, "alpha", ("main",))
    e, faults = open_engine(tmp)
    check_alpha(e, faults, ("main",))
    e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_manifest_lost_and_all_copies_lost(tmp, how):
    """manifest.json and every copy of alpha are gone: the engine can't know alpha was
    saved, so it reads MISSING, but the user is told the files can't be confirmed."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    (remove if how == "delete" else empty)(tmp, "manifest.json")
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (MISSING, {})
    assert codes(faults) == [FaultCode.MANIFEST_UNVERIFIED]
    e.detach()


def test_version_file_lost_and_all_copies_lost(tmp):
    """version.json and every copy of alpha are gone; alpha says LOST with a message."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "version.json")
    delete_copies(tmp, "alpha", ALL3)
    e, faults = open_engine(tmp)
    check_alpha(e, faults, ALL3)
    e.detach()


@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
def test_whole_chunks_folder_deleted(tmp, when):
    """The chunks folder is deleted; every chunk comes back from .bak with a message, then stays."""
    e, _ = new_project(tmp, reopened=True)
    if when == "after_clean_close":
        e.detach()
    remove(tmp, "chunks")
    if when == "while_open":
        e.detach()
    e, faults = open_engine(tmp)
    for n in NAMES:
        status, got = read(e, n)
        assert got == data(n, 3)
        assert status in {OK, RECOVERED}
        assert about(faults, n), faults
    e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert faults == []
    e.detach()


@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
def test_whole_backup_folder_deleted_then_saves_still_work(tmp, when):
    """The chunks_bak folder is deleted; data is fine and a later save and reopen still work."""
    e, _ = new_project(tmp, reopened=True)
    if when == "after_clean_close":
        e.detach()
    remove(tmp, "chunks_bak")
    if when == "after_clean_close":
        e, _ = open_engine(tmp)
    all_four_ok(e)
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    e.detach()
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    assert faults == []
    e.detach()
    assert os.path.exists(os.path.join(proj(tmp), "chunks_bak", "alpha.lcca.bak"))


def test_backup_folder_deleted_while_open_edits_not_lost(tmp):
    """chunks_bak vanishes while open; the folder is made again, saves work with no
    message, and after reopening the last edits are there."""
    e, faults = new_project(tmp, reopened=True)
    remove(tmp, "chunks_bak")
    e.stage_update(data("alpha", 5), "alpha")
    e.stage_update(data("beta", 5), "beta")
    assert e.force_sync() is True
    e.detach()
    assert faults == []
    for _ in range(2):
        e, faults = open_engine(tmp)
        assert read(e, "alpha") == (OK, data("alpha", 5))
        assert read(e, "beta") == (OK, data("beta", 5))
        for n in ("gamma", "delta"):
            assert read(e, n) == (OK, data(n, 3))
        e.detach()


def test_chunks_folder_deleted_while_open_then_save_works(tmp):
    """The chunks folder vanishes while open; the next save must still work."""
    e, _ = new_project(tmp, reopened=True)
    remove(tmp, "chunks")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    e.detach()


def test_chunks_folder_deleted_while_open_edits_not_lost(tmp):
    """The chunks folder vanishes while open; the folder is made again and the save works.
    The other chunks lost their main file, so the next open restores them from .bak with
    a message; the edit is there."""
    e, faults = new_project(tmp, reopened=True)
    remove(tmp, "chunks")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    e.detach()
    assert faults == []
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    for n in ("beta", "gamma", "delta"):
        assert read(e, n) == (OK, data(n, 3))
    e.detach()


def test_both_chunk_folders_deleted_every_chunk_lost(tmp):
    """chunks and chunks_bak are both deleted; every chunk says LOST and is named in a message."""
    e, _ = new_project(tmp, reopened=True)
    e.detach()
    remove(tmp, "chunks")
    remove(tmp, "chunks_bak")
    e, faults = open_engine(tmp)
    for n in NAMES:
        assert read(e, n) == (LOST, {})
        assert about(faults, n), faults
    e.detach()


# ── journal (wal.log) after a crash with an unsaved edit ─────────────────────

def crash_with_unsaved_edit(tmp):
    e, _ = new_project(tmp, reopened=True)
    e.stage_update(data("alpha", 4), "alpha")
    crash(e)


def test_crash_with_unsaved_edit_journal_kept(tmp):
    """The app crashed before alpha's last edit was saved; the journal brings it back."""
    crash_with_unsaved_edit(tmp)
    for _ in range(2):
        e, faults = open_engine(tmp)
        assert read(e, "alpha") == (OK, data("alpha", 4))
        for n in ("beta", "gamma", "delta"):
            assert read(e, n) == (OK, data(n, 3))
        assert faults == []
        e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_crash_with_unsaved_edit_journal_lost(tmp, how):
    """The journal is gone after the crash; the newest save on disk (v3) comes back OK."""
    crash_with_unsaved_edit(tmp)
    (remove if how == "delete" else empty)(tmp, "wal.log")
    for _ in range(2):
        e, faults = open_engine(tmp)
        all_four_ok(e)
        assert faults == []
        e.detach()


def test_crash_with_unsaved_edit_journal_has_a_torn_line(tmp):
    """A broken line is appended to the journal; the good entry still comes back.

    A message is allowed here: the engine cannot tell a torn write from a lost edit.
    """
    crash_with_unsaved_edit(tmp)
    with open(os.path.join(proj(tmp), "wal.log"), "ab") as fh:
        fh.write(b"\x00garbage{{{\n")
    e, _ = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    e.detach()
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    assert faults == []
    e.detach()


def test_crash_with_unsaved_edit_and_main_file_lost(tmp):
    """Crash with alpha's edit in the journal, then alpha's main file is deleted: the edit wins."""
    crash_with_unsaved_edit(tmp)
    delete_copies(tmp, "alpha", ("main",))
    e, _ = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    e.detach()


def test_crash_with_unsaved_edit_and_version_file_lost(tmp):
    """Crash with alpha's edit in the journal, then version.json is deleted: the edit still comes back."""
    crash_with_unsaved_edit(tmp)
    remove(tmp, "version.json")
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    e.detach()


def test_journal_deleted_while_open_saves_still_work(tmp):
    """wal.log vanishes while an edit waits; saving and reopening still work."""
    e, faults = new_project(tmp, reopened=True)
    e.stage_update(data("alpha", 4), "alpha")
    remove(tmp, "wal.log")
    assert e.force_sync() is True
    e.stage_update(data("alpha", 5), "alpha")
    assert e.force_sync() is True
    e.detach()
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 5))
    assert faults == []
    e.detach()


# ── lock ─────────────────────────────────────────────────────────────────────

def is_open(e):
    try:
        e.read_chunk("alpha")
        return True
    except RuntimeError:
        return False


def test_lock_deleted_while_open_saves_still_work(tmp):
    """.lock vanishes while open; saving, closing and reopening still work."""
    e, faults = new_project(tmp, reopened=True)
    remove(tmp, ".lock")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    e.detach()
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    assert faults == []
    e.detach()


def test_lock_left_by_dead_process_is_cleared(tmp):
    """A real crash leaves .lock behind with a dead PID; the project opens with its data."""
    e, _ = new_project(tmp, reopened=True)
    crash(e)
    with open(os.path.join(proj(tmp), ".lock"), "w") as fh:
        fh.write(f"PID: {NO_DEAD_PID}\nCREATED: 1.0\n")
    e, faults = open_engine(tmp)
    assert is_open(e)
    all_four_ok(e)
    e.detach()


def test_empty_lock_left_by_crash(tmp):
    """A crash left an empty .lock; the project must open, or the user must be told why not."""
    e, _ = new_project(tmp, reopened=True)
    crash(e)
    empty(tmp, ".lock")
    e, faults = open_engine(tmp)
    opened = is_open(e)
    assert opened or faults, "project did not open and no message was shown"
    if opened:
        all_four_ok(e)
        e.detach()


# ── blobs ────────────────────────────────────────────────────────────────────

def project_with_blob(tmp):
    e, _ = new_project(tmp, reopened=True)
    e.store_blob(b"hello", "pic.bin")
    return e


@pytest.mark.xfail(strict=True, reason=(
    "the blob bytes are intact on disk but fetch_blob returns None on every open, with the "
    "message \"Blob 'pic.bin' is damaged or was changed outside the app - re-upload it.\"; "
    "blob_manifest.json is not rebuilt by a clean close"))
@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
@pytest.mark.parametrize("how", ["delete", "empty"])
def test_blob_manifest_lost_blob_still_comes_back(tmp, how, when):
    """blob_manifest.json is lost; the intact blob file should still be served."""
    e = project_with_blob(tmp)
    if when == "after_clean_close":
        e.detach()
    (remove if how == "delete" else empty)(tmp, "blob_manifest.json")
    if when == "while_open":
        e.detach()
    for _ in range(2):
        e, faults = open_engine(tmp)
        all_four_ok(e)
        assert e.fetch_blob("pic.bin") == b"hello"
        e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_blob_manifest_lost_chunks_unaffected_and_message_shown(tmp, how):
    """blob_manifest.json is lost; chunks are all fine and the blob refusal is told to the user."""
    e = project_with_blob(tmp)
    e.detach()
    (remove if how == "delete" else empty)(tmp, "blob_manifest.json")
    e, faults = open_engine(tmp)
    all_four_ok(e)
    blob = e.fetch_blob("pic.bin")
    assert blob in (b"hello", None)
    if blob is None:
        assert about(faults, "pic.bin"), faults
    e.detach()


def test_blob_uploaded_again_after_blob_manifest_lost(tmp):
    """After blob_manifest.json is lost the user uploads the blob again; it works and stays."""
    e = project_with_blob(tmp)
    e.detach()
    remove(tmp, "blob_manifest.json")
    e, _ = open_engine(tmp)
    stored = e.store_blob(b"hello again", "pic.bin")   # returns the name it was stored under
    assert stored
    assert e.fetch_blob(stored) == b"hello again"
    e.detach()
    e, faults = open_engine(tmp)
    assert e.fetch_blob(stored) == b"hello again"
    e.detach()


def test_blob_reuploaded_under_same_name_after_blob_manifest_lost(tmp):
    """The message says re-upload; re-uploading 'pic.bin' must make 'pic.bin' work again."""
    e = project_with_blob(tmp)
    e.detach()
    remove(tmp, "blob_manifest.json")
    e, _ = open_engine(tmp)
    assert e.store_blob(b"hello again", "pic.bin") == "pic.bin"
    assert e.fetch_blob("pic.bin") == b"hello again"
    e.detach()


def test_blob_folder_deleted_while_open_then_new_blob_stored(tmp):
    """The blobs folder vanishes while open; storing a new blob must still work."""
    e = project_with_blob(tmp)
    remove(tmp, "blobs")
    assert e.store_blob(b"new", "b.bin") == "b.bin"
    assert e.fetch_blob("b.bin") == b"new"
    e.detach()


@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
def test_blob_folder_deleted_user_is_told(tmp, when):
    """The blobs folder is deleted; fetch_blob gives nothing and a message names the blob."""
    e = project_with_blob(tmp)
    if when == "after_clean_close":
        e.detach()
    remove(tmp, "blobs")
    if when == "while_open":
        e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert e.fetch_blob("pic.bin") is None
    assert about(faults, "pic.bin"), faults
    e.detach()


# ── checkpoints ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("when", ["after_clean_close", "while_open"])
def test_checkpoints_folder_deleted_project_opens_and_checkpoints_work(tmp, when):
    """The checkpoints folder is deleted; data is fine and a new checkpoint can be made and listed."""
    e, _ = new_project(tmp, reopened=True)
    if when == "after_clean_close":
        e.detach()
    remove(tmp, "checkpoints")
    if when == "after_clean_close":
        e, faults = open_engine(tmp)
    else:
        faults = []
    all_four_ok(e)
    name = e.create_checkpoint()
    assert name and name in [c["filename"] for c in e.list_checkpoints()]
    e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert faults == []
    e.detach()


def auto_close_checkpoint(e):
    names = [c["filename"] for c in e.list_checkpoints() if c["filename"].startswith("cp_auto_close_")]
    assert len(names) == 1
    return names[0]


def test_restore_checkpoint_after_every_chunk_file_lost(tmp):
    """All chunk files are lost; the user restores the auto-close checkpoint and gets v3 back."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    remove(tmp, "chunks")
    remove(tmp, "chunks_bak")
    e, _ = open_engine(tmp)
    cp = auto_close_checkpoint(e)
    assert e.restore_checkpoint(cp) is True
    all_four_ok(e)
    e.detach()
    e, faults = open_engine(tmp)
    all_four_ok(e)
    assert faults == []
    e.detach()


def test_restore_checkpoint_with_hash_file_deleted(tmp):
    """The checkpoint's .sha256 is deleted but the zip is intact; restore still brings back v3."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    e, _ = open_engine(tmp)
    cp = auto_close_checkpoint(e)
    remove(tmp, f"checkpoints/auto/{cp}.sha256")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    assert e.restore_checkpoint(cp) is True
    all_four_ok(e)
    e.detach()


@pytest.mark.parametrize("how", ["delete", "empty"])
def test_restore_damaged_checkpoint_refused_and_data_unchanged(tmp, how):
    """The checkpoint zip is deleted or emptied; restore says no and current data stays as it is."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    e, _ = open_engine(tmp)
    cp = auto_close_checkpoint(e)
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    (remove if how == "delete" else empty)(tmp, f"checkpoints/auto/{cp}")
    assert e.restore_checkpoint(cp) is False
    assert read(e, "alpha") == (OK, data("alpha", 4))
    for n in ("beta", "gamma", "delta"):
        assert read(e, n) == (OK, data(n, 3))
    listed = {c["filename"]: c for c in e.list_checkpoints()}
    if how == "delete":
        assert cp not in listed
    else:
        assert listed[cp]["verified"] is False and listed[cp]["warning"]
    e.detach()


# ── everything project-level at once ─────────────────────────────────────────

def test_all_project_level_files_lost_after_close(tmp):
    """manifest, version, blob manifest, checkpoints and journal all gone; every chunk still opens OK."""
    e = project_with_blob(tmp)
    e.detach()
    for f in ("manifest.json", "version.json", "blob_manifest.json", "checkpoints"):
        remove(tmp, f)
    for _ in range(2):
        e, _ = open_engine(tmp)
        all_four_ok(e)
        e.detach()


# ── exact data and fault codes ───────────────────────────────────────────────
# Faults are checked by level and code, so a reworded message breaks no test.

W, E = FaultLevel.WARNING, FaultLevel.ERROR


def levels_codes(faults):
    return [(f.level, f.code) for f in faults]


@pytest.mark.parametrize("which,status,want,fault", [
    (("main",), OK, 3, (W, FaultCode.CHUNK_RESTORED_FROM_BAK)),
    (("main", "bak"), RECOVERED, 2, (W, FaultCode.CHUNK_RESTORED_FROM_EBAK)),
    (ALL3, LOST, None, (E, FaultCode.CHUNK_LOST)),
], ids=["main", "main+bak", "all3"])
def test_copies_deleted_after_close_exact_data_and_code(tmp, which, status, want, fault):
    """Each copy lost after a clean close: the exact data and the one fault the user sees;
    a new save then reopens OK with no message."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    delete_copies(tmp, "alpha", which)
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (status, data("alpha", want) if want else {})
    assert levels_codes(faults) == [fault]
    assert about(faults, "alpha")
    e.stage_update(data("alpha", 4), "alpha")
    assert e.force_sync() is True
    e.detach()
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (OK, data("alpha", 4))
    assert faults == []
    e.detach()


@pytest.mark.parametrize("which,want,fault", [
    (("main",), 3, (W, FaultCode.CHUNK_SERVED_FROM_BAK)),
    (("main", "bak"), 2, (W, FaultCode.CHUNK_SERVED_FROM_EBAK)),
], ids=["main", "main+bak"])
def test_copies_deleted_while_open_exact_data_and_code(tmp, which, want, fault):
    """Copies lost while the project is open: the page reads the exact backup data as
    recovered, with one fault naming which copy it came from."""
    e, faults = new_project(tmp, reopened=False)
    delete_copies(tmp, "alpha", which)
    assert read(e, "alpha") == (RECOVERED, data("alpha", want))
    assert read(e, "alpha") == (RECOVERED, data("alpha", want))
    assert levels_codes(faults) == [fault]
    assert about(faults, "alpha")
    e.detach()


def test_delete_chunk_removes_all_three_copies_and_manifest_entry(tmp):
    e, faults = new_project(tmp, reopened=False)
    assert e.delete_chunk("alpha") == {"status": ChunkStatus.DELETED, "error": ""}
    on_disk = files_on_disk(tmp)
    assert not any("alpha" in f for f in on_disk), on_disk
    with open(os.path.join(proj(tmp), "manifest.json"), encoding="utf-8") as f:
        assert "alpha" not in json.load(f)["chunks"]
    assert read(e, "alpha") == (MISSING, {})
    e.detach()
    e, faults2 = open_engine(tmp)
    assert read(e, "alpha") == (MISSING, {})
    assert faults == [] and faults2 == []
    e.detach()


def test_only_backups_left_and_not_in_manifest_says_changed_outside(tmp):
    """.lcca gone and its manifest entry removed: the backup is loaded as recovered
    and the user is told it was changed outside the app."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    delete_copies(tmp, "alpha", ("main",))
    mp = os.path.join(proj(tmp), "manifest.json")
    with open(mp, encoding="utf-8") as f:
        m = json.load(f)
    m["chunks"].pop("alpha")
    with open(mp, "w", encoding="utf-8") as f:
        json.dump(m, f)
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (RECOVERED, data("alpha", 3))
    assert levels_codes(faults) == [(W, FaultCode.CHANGED_OUTSIDE)]
    assert about(faults, "alpha")
    e.detach()


def test_damaged_main_and_swapped_bak_uses_the_hash_checked_older_copy(tmp):
    """.lcca damaged and .bak replaced by another chunk's file: the swapped .bak fails
    the manifest hash, so the older .ebak comes back, one save behind."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    with open(os.path.join(proj(tmp), "chunks/alpha.lcca"), "wb") as f:
        f.write(b"junk")
    shutil.copy(os.path.join(proj(tmp), "chunks_bak/beta.lcca.bak"),
                os.path.join(proj(tmp), "chunks_bak/alpha.lcca.bak"))
    e, faults = open_engine(tmp)
    assert read(e, "alpha") == (RECOVERED, data("alpha", 2))
    assert read(e, "beta") == (OK, data("beta", 3))
    assert levels_codes(faults) == [(W, FaultCode.CHUNK_RESTORED_FROM_EBAK)]
    assert about(faults, "alpha") and not about(faults, "beta")
    e.detach()


def test_chunk_file_copied_in_from_outside_is_flagged(tmp):
    """A .lcca the app never saved appears: it is loaded as found, as recovered,
    and the user is told; the other chunks are untouched."""
    e, _ = new_project(tmp, reopened=False)
    e.detach()
    shutil.copy(os.path.join(proj(tmp), "chunks/beta.lcca"),
                os.path.join(proj(tmp), "chunks/extra.lcca"))
    e, faults = open_engine(tmp)
    assert read(e, "extra") == (RECOVERED, data("beta", 3))
    for n in NAMES:
        assert read(e, n) == (OK, data(n, 3))
    assert levels_codes(faults) == [(W, FaultCode.CHANGED_OUTSIDE)]
    assert about(faults, "extra")
    e.detach()
