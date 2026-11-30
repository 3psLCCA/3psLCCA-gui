"""Linux start-up crash: delete the fontconfig cache and start the app once more."""

import sys
from pathlib import Path

import pytest

from three_ps_lcca_gui import launcher as L

SEGV, BUS, ABRT = -11, -7, -6


@pytest.fixture
def cache(tmp_path, monkeypatch):
    folder = tmp_path / "cache" / "fontconfig"
    folder.mkdir(parents=True)
    (folder / "abc-le64.cache-9").write_bytes(b"stale")
    monkeypatch.setattr(L, "_font_cache", lambda: folder)
    monkeypatch.setattr(L.sys, "platform", "linux")
    L._ENDING.clear()
    return folder


def test_start_up_segfault_deletes_cache(cache):
    assert L._clear_font_cache(SEGV, 3) == cache
    assert not cache.exists()


def test_sigbus_also_counts(cache):
    assert L._clear_font_cache(BUS, 3) == cache


@pytest.mark.parametrize("code", [0, 1, ABRT, -15, 0xC0000005, None])
def test_other_exits_keep_cache(cache, code):
    assert L._clear_font_cache(code, 3) is None
    assert cache.exists()


def test_crash_after_start_up_keeps_cache(cache):
    assert L._clear_font_cache(SEGV, L.FONT_RETRY_SECONDS + 1) is None
    assert cache.exists()


@pytest.mark.parametrize("plat", ["win32", "darwin"])
def test_not_on_windows_or_macos(cache, monkeypatch, plat):
    monkeypatch.setattr(L.sys, "platform", plat)
    assert L._clear_font_cache(SEGV, 3) is None
    assert cache.exists()


def test_no_cache_folder_no_retry(cache):
    import shutil
    shutil.rmtree(cache)
    assert L._clear_font_cache(SEGV, 3) is None


def test_session_ending_no_retry(cache):
    L._ENDING.set()
    try:
        assert L._clear_font_cache(SEGV, 3) is None
    finally:
        L._ENDING.clear()
    assert cache.exists()


def test_cache_that_cannot_be_deleted_no_retry(cache, monkeypatch):
    monkeypatch.setattr(L.shutil, "rmtree", lambda *a, **k: None)
    assert L._clear_font_cache(SEGV, 3) is None


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="Linux cache path")
def test_cache_path_follows_xdg(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path))
    assert L._font_cache() == tmp_path / "fontconfig"


# ── main(): runs the app at most twice ───────────────────────────────────────

def _fake_sessions(monkeypatch, tmp_path, codes):
    runs = []

    def run_session(cmd, folder):
        code = codes[len(runs)]
        log = folder / f"session-2026113{len(runs)}-120000-1.log"
        log.write_text(f"{L._footer(code, 2, 0)}", encoding="utf-8")
        runs.append(log)
        return code, log

    reported = []
    monkeypatch.setattr(L, "log_dir", lambda: tmp_path)
    monkeypatch.setattr(L, "check_last_session", lambda folder: None)
    monkeypatch.setattr(L, "run_session", run_session)
    monkeypatch.setattr(L, "report", lambda code, log: reported.append((code, log)))
    monkeypatch.setattr(L, "_quiet_crash_dialogs", lambda: None)
    monkeypatch.setattr(L.time, "sleep", lambda s: None)
    monkeypatch.setattr(L.sys, "argv", ["launcher"])
    return runs, reported


def test_main_retries_once_and_reports_second_run(cache, monkeypatch, tmp_path):
    runs, reported = _fake_sessions(monkeypatch, tmp_path, [SEGV, 0])
    assert L.main() == 0
    assert len(runs) == 2
    assert reported == [(0, runs[1])]
    first = runs[0].read_text(encoding="utf-8")
    assert f"{L.FONT_CACHE_CLEARED} : {cache}" in first
    assert L.footer_fields(runs[0])["status"] == "FAILED"   # footer still readable


def test_main_second_crash_not_retried_again(cache, monkeypatch, tmp_path):
    runs, reported = _fake_sessions(monkeypatch, tmp_path, [SEGV, SEGV, 0])
    assert L.main() == SEGV
    assert len(runs) == 2
    assert reported == [(SEGV, runs[1])]


def test_main_start_attempts_is_the_limit(cache, monkeypatch, tmp_path):
    """Every start crashes: the app starts START_ATTEMPTS times, then the
    last crash goes to the reporter."""
    monkeypatch.setattr(L, "START_ATTEMPTS", 3)
    real_clear = L._clear_font_cache

    def clear(code, seconds):      # the crashed app rebuilt the cache
        cache.mkdir(exist_ok=True)
        return real_clear(code, seconds)

    monkeypatch.setattr(L, "_clear_font_cache", clear)
    runs, reported = _fake_sessions(monkeypatch, tmp_path, [SEGV] * 5)
    assert L.main() == SEGV
    assert len(runs) == 3
    assert reported == [(SEGV, runs[2])]


def test_main_clean_run_starts_once(cache, monkeypatch, tmp_path):
    runs, reported = _fake_sessions(monkeypatch, tmp_path, [0, 0])
    assert L.main() == 0
    assert len(runs) == 1
    assert cache.exists()


def test_main_windows_crash_starts_once(cache, monkeypatch, tmp_path):
    monkeypatch.setattr(L.sys, "platform", "win32")
    runs, reported = _fake_sessions(monkeypatch, tmp_path, [SEGV, 0])
    assert L.main() == SEGV
    assert len(runs) == 1
    assert cache.exists()


def test_main_unlogged_retries_once(cache, monkeypatch):
    codes = [SEGV, 0, 0]
    calls = []

    def run_unlogged(cmd):
        calls.append(cmd)
        return codes[len(calls) - 1]

    notified = []
    monkeypatch.setattr(L, "log_dir", lambda: (_ for _ in ()).throw(OSError("no folder")))
    monkeypatch.setattr(L, "run_unlogged", run_unlogged)
    monkeypatch.setattr(L, "_notify", lambda *a, **k: notified.append((a, k)))
    monkeypatch.setattr(L, "_quiet_crash_dialogs", lambda: None)
    monkeypatch.setattr(L.sys, "argv", ["launcher"])
    assert L.main() == 0
    assert len(calls) == 2
    assert notified == []


def test_main_unlogged_second_crash_notifies_once(cache, monkeypatch):
    calls = []
    notified = []

    def run_unlogged(cmd):
        calls.append(cmd)
        return SEGV

    monkeypatch.setattr(L, "log_dir", lambda: (_ for _ in ()).throw(OSError("no folder")))
    monkeypatch.setattr(L, "run_unlogged", run_unlogged)
    monkeypatch.setattr(L, "_notify", lambda code, text, folder, *a: notified.append((code, text, folder)))
    monkeypatch.setattr(L, "_quiet_crash_dialogs", lambda: None)
    monkeypatch.setattr(L.sys, "argv", ["launcher"])
    assert L.main() == SEGV
    assert len(calls) == 2
    assert len(notified) == 1
    assert notified[0][0] == SEGV


def test_boundary_at_retry_limit_still_clears(cache):
    assert L._clear_font_cache(SEGV, L.FONT_RETRY_SECONDS) == cache
    assert not cache.exists()


def test_cache_file_instead_of_dir_no_retry(tmp_path, monkeypatch):
    not_a_dir = tmp_path / "fontconfig"
    not_a_dir.write_text("file", encoding="utf-8")
    monkeypatch.setattr(L, "_font_cache", lambda: not_a_dir)
    monkeypatch.setattr(L.sys, "platform", "linux")
    L._ENDING.clear()
    assert L._clear_font_cache(SEGV, 3) is None
    assert not_a_dir.exists()


def test_next_launch_does_not_report_recovered_first_attempt(cache, monkeypatch, tmp_path):
    runs, _ = _fake_sessions(monkeypatch, tmp_path, [SEGV, 0])
    assert L.main() == 0
    assert L.last_unclean_session(tmp_path) is None
