"""A handled Windows exception is not an error, and a problem the user
answered the start-up question about is not asked about again."""

import os
import threading
import time
from pathlib import Path

import pytest

from three_ps_lcca_gui import launcher as L

HEADER = (L.RULE + "\nsession start : 2026-11-30T16:48:16\n"
          "app version   : 3psLCCA v1.1-beta.15 (package 1.1b15)\n" + L.RULE + "\n")


def _dump(thread="0x00004e20", line=346):
    return ("Windows fatal exception: code 0x8001010d\n\n"
            f"Current thread {thread} (most recent call first):\n"
            f'  File "<app>\\three_ps_lcca_gui\\gui\\components\\splash_screen.py", line {line} in show\n'
            '  File "<app>\\three_ps_lcca_gui\\gui\\main.py", line 287 in main\n\n')


def _log(folder, name, body, code=0, errors=1, age=0):
    path = folder / f"session-{name}.log"
    path.write_text(HEADER + body + L._footer(code, 9, errors), encoding="utf-8")
    t = time.time() + age
    os.utime(path, (t, t))
    return path


def test_handled_windows_exception_not_counted_after_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump(), encoding="utf-8")
    assert L.count_errors(path, 0) == 0
    assert L.count_errors(path, 0xC0000005) == 1     # the app did crash
    assert L.count_errors(path) == 1                 # exit unknown: counted


def test_fatal_python_error_still_counted_after_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + "Fatal Python error: Segmentation fault\n", encoding="utf-8")
    assert L.count_errors(path, 0) == 1


def test_traceback_still_counted_after_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + "Traceback (most recent call last):\n"
                    '  File "x.py", line 1, in f\nValueError: bad\n', encoding="utf-8")
    assert L.count_errors(path, 0) == 1


def test_same_problem_not_asked_again(tmp_path):
    first = _log(tmp_path, "20261130-164816-1", _dump())
    assert L.last_unclean_session(tmp_path) == first
    L._remember_answered(first)
    # next session: same error, other thread id, not yet asked
    _log(tmp_path, "20261130-164900-2", _dump(thread="0x00007b44"), age=5)
    assert L.last_unclean_session(tmp_path) is None


def test_other_problem_still_asked(tmp_path):
    L._remember_answered(_log(tmp_path, "20261130-164816-1", _dump()))
    other = _log(tmp_path, "20261130-164900-2", _dump(line=99), age=5)
    assert L.last_unclean_session(tmp_path) == other


def test_new_version_asks_again(tmp_path):
    L._remember_answered(_log(tmp_path, "20261130-164816-1", _dump()))
    newer = _log(tmp_path, "20261130-164900-2", _dump(), age=5)
    newer.write_text(newer.read_text(encoding="utf-8").replace("beta.15", "beta.16"),
                     encoding="utf-8")
    os.utime(newer, (time.time() + 5, time.time() + 5))
    assert L.last_unclean_session(tmp_path) == newer


def test_answered_list_is_capped(tmp_path):
    (tmp_path / L.ANSWERED_FILE).write_text(
        "\n".join(f"k{i}" for i in range(L.KEEP_ANSWERED)) + "\n", encoding="utf-8")
    L._remember_answered(_log(tmp_path, "20261130-164816-1", _dump()))
    keys = L._answered(tmp_path)
    assert len(keys) == L.KEEP_ANSWERED and "k0" not in keys


# ── Edge cases ───────────────────────────────────────────────────────────────

TB = ("Traceback (most recent call last):\n"
      '  File "<app>/x.py", line 10, in f\n'
      "ValueError: {msg}\n")


def test_no_answered_file_asks(tmp_path):
    path = _log(tmp_path, "1", _dump())
    assert L._answered(tmp_path) == []
    assert L.last_unclean_session(tmp_path) == path


def test_answered_file_with_blank_lines_and_junk(tmp_path):
    path = _log(tmp_path, "1", _dump())
    key = L.problem_key(path)
    (tmp_path / L.ANSWERED_FILE).write_text(f"\n\n  junk \n{key}\r\n\n", encoding="utf-8")
    assert L.last_unclean_session(tmp_path) is None


def test_remembering_twice_keeps_one_key(tmp_path):
    path = _log(tmp_path, "1", _dump())
    L._remember_answered(path)
    L._remember_answered(path)
    assert L._answered(tmp_path) == [L.problem_key(path)]


def test_answered_file_cannot_be_written(tmp_path):
    (tmp_path / L.ANSWERED_FILE).mkdir()            # writing it fails
    path = _log(tmp_path, "1", _dump())
    L._remember_answered(path)                      # must not raise
    assert L.last_unclean_session(tmp_path) == path


def test_log_timestamps_after_the_error_do_not_change_the_key(tmp_path):
    a = _log(tmp_path, "1", _dump() + "[16:41:00] Engine attached.\n")
    b = _log(tmp_path, "2", _dump(thread="0x0000abcd") + "[17:02:13] Engine attached.\n")
    assert L.problem_key(a) == L.problem_key(b)


def test_line_numbers_are_kept_in_the_key(tmp_path):
    a = _log(tmp_path, "1", _dump(line=346))
    b = _log(tmp_path, "2", _dump(line=347))
    assert L.problem_key(a) != L.problem_key(b)


def test_same_traceback_not_asked_again(tmp_path):
    L._remember_answered(_log(tmp_path, "1", TB.format(msg="bad")))
    _log(tmp_path, "2", TB.format(msg="bad"), age=5)
    assert L.last_unclean_session(tmp_path) is None


def test_traceback_with_other_message_asked(tmp_path):
    L._remember_answered(_log(tmp_path, "1", TB.format(msg="bad")))
    other = _log(tmp_path, "2", TB.format(msg="worse"), age=5)
    assert L.last_unclean_session(tmp_path) == other


def test_only_the_last_error_counts(tmp_path):
    L._remember_answered(_log(tmp_path, "1", TB.format(msg="early") + _dump()))
    later = _log(tmp_path, "2", TB.format(msg="other early") + _dump(), age=5)
    assert L.problem_key(later) in L._answered(tmp_path)
    assert L.last_unclean_session(tmp_path) is None


def test_crash_without_error_text_keyed_by_how_it_ended(tmp_path):
    L._remember_answered(_log(tmp_path, "1", "starting\n", code=-11, errors=0))
    _log(tmp_path, "2", "starting\n", code=-11, errors=0, age=5)
    assert L.last_unclean_session(tmp_path) is None
    other = _log(tmp_path, "3", "starting\n", code=-6, errors=0, age=10)
    assert L.last_unclean_session(tmp_path) == other


def test_clean_exit_with_harmless_dump_is_a_clean_session(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump(), encoding="utf-8")
    with open(path, "a", encoding="utf-8") as f:
        f.write(L._footer(0, 9, L.count_errors(path, 0)))
    assert L.closed_cleanly(L.footer_fields(path))
    assert L.last_unclean_session(tmp_path) is None


def test_clean_log_cleanup_keeps_the_answered_file(tmp_path):
    L._remember_answered(_log(tmp_path, "1", _dump()))
    _log(tmp_path, "2", "", errors=0, age=5)
    L.delete_clean_logs(tmp_path)
    assert (tmp_path / L.ANSWERED_FILE).exists()


def test_missing_log_gives_a_key_and_does_not_raise(tmp_path):
    assert L.problem_key(tmp_path / "session-gone.log", {})


class _Proc:
    def poll(self):
        return None

    def kill(self):
        pass


def _fake_reporter(monkeypatch, word):
    monkeypatch.setattr(L.subprocess, "Popen", lambda *a, **k: _Proc())
    monkeypatch.setattr(L, "_wait_ready", lambda proc, seconds: word)
    monkeypatch.setattr(L, "_reporters", [])


@pytest.mark.real_reporter
def test_launch_app_clicked_is_remembered(tmp_path, monkeypatch):
    _fake_reporter(monkeypatch, "declined")
    path = _log(tmp_path, "1", _dump())
    assert L._open_reporter(path, ask=True)
    assert L.problem_key(path) in L._answered(tmp_path)


@pytest.mark.real_reporter
def test_report_clicked_is_remembered(tmp_path, monkeypatch):
    _fake_reporter(monkeypatch, "ready")
    path = _log(tmp_path, "1", _dump())
    assert L._open_reporter(path, ask=True)
    assert L.problem_key(path) in L._answered(tmp_path)


@pytest.mark.real_reporter
def test_question_not_shown_is_not_remembered(tmp_path, monkeypatch):
    _fake_reporter(monkeypatch, None)               # no Tk, no display
    path = _log(tmp_path, "1", _dump())
    assert not L._open_reporter(path, ask=True)
    assert L._answered(tmp_path) == []


@pytest.mark.real_reporter
def test_report_after_a_crash_is_not_remembered(tmp_path, monkeypatch):
    """The window opened right after a crash (no question) does not stop
    the start-up question about a later session."""
    _fake_reporter(monkeypatch, "ready")
    path = _log(tmp_path, "1", _dump(), code=-11)
    assert L._open_reporter(path, "FAILED", "crashed", -11)
    assert L._answered(tmp_path) == []


# ── Brutal edge cases ────────────────────────────────────────────────────────
# Tests marked ASSUMES encode a behaviour I guessed; a failure there is either
# a bug or a decision to make.

@pytest.mark.parametrize("code", [0xC0000005, -1073741819, 3221225477, 1, -1, 0x8001010d])
def test_nonzero_exit_codes_count_handled_dump(tmp_path, code):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump(), encoding="utf-8")
    assert L.count_errors(path, code) == 1


def test_dump_without_trailing_newline_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump().rstrip("\n"), encoding="utf-8")
    assert L.count_errors(path, 0) == 0


def test_handled_dump_plus_real_traceback_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump() + TB.format(msg="bad"), encoding="utf-8")
    assert L.count_errors(path, 0) >= 1


def test_traceback_then_handled_dump_clean_exit(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + TB.format(msg="bad") + _dump(), encoding="utf-8")
    assert L.count_errors(path, 0) >= 1


def test_access_violation_dump_after_clean_exit_not_counted(tmp_path):
    # Decided: exit code 0 means every Windows exception dump was handled; an
    # unhandled access violation ends the app with 0xC0000005, never 0.
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump().replace("0x8001010d", "0xc0000005"),
                    encoding="utf-8")
    assert L.count_errors(path, 0) == 0
    assert L.count_errors(path, 0xC0000005) == 1


def test_empty_log_does_not_raise(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text("", encoding="utf-8")
    assert L.count_errors(path, 0) == 0
    assert L.problem_key(path)
    L.last_unclean_session(tmp_path)


def test_binary_garbage_log_does_not_raise(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_bytes(HEADER.encode() + b"\xff\xfe\x00\x80" * 500 + b"\n")
    L.count_errors(path, 0)
    L.count_errors(path)
    assert L.problem_key(path)
    L.last_unclean_session(tmp_path)


def test_truncated_footer_does_not_raise(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump() + L._footer(0, 9, 1)[:25], encoding="utf-8")
    L.footer_fields(path)
    L.last_unclean_session(tmp_path)


def test_huge_log_with_error_at_the_end(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + "[10:00:00] noise line\n" * 250_000 + TB.format(msg="late"),
                    encoding="utf-8")
    assert L.count_errors(path, 0) >= 1
    assert L.problem_key(path)


def test_unicode_traceback_message_roundtrip(tmp_path):
    body = TB.format(msg="ü 日本語 ✗")
    L._remember_answered(_log(tmp_path, "1", body))
    _log(tmp_path, "2", body, age=5)
    assert L.last_unclean_session(tmp_path) is None


def test_crlf_and_lf_logs_share_a_key(tmp_path):
    # ASSUMES: line endings are not part of the problem
    a = _log(tmp_path, "1", TB.format(msg="bad"))
    b = tmp_path / "session-2.log"
    b.write_bytes(a.read_bytes().replace(b"\n", b"\r\n"))
    assert L.problem_key(a) == L.problem_key(b)


def test_key_independent_of_folder(tmp_path):
    d1, d2 = tmp_path / "a", tmp_path / "b"
    d1.mkdir()
    d2.mkdir()
    assert L.problem_key(_log(d1, "1", _dump())) == L.problem_key(_log(d2, "9", _dump()))


def test_object_address_in_message_does_not_change_key(tmp_path):
    # ASSUMES: memory addresses are noise, like thread ids
    a = _log(tmp_path, "1", TB.format(msg="<Foo object at 0x000001A2B3C4D5E6>"))
    b = _log(tmp_path, "2", TB.format(msg="<Foo object at 0x000009F8E7D6C5B4>"))
    assert L.problem_key(a) == L.problem_key(b)


def test_different_source_file_changes_key(tmp_path):
    # ASSUMES: the file named in the frame is part of the problem
    a = _log(tmp_path, "1", _dump())
    b = _log(tmp_path, "2", _dump().replace("splash_screen.py", "other_screen.py"))
    assert L.problem_key(a) != L.problem_key(b)


def test_different_exit_code_changes_key_when_no_error_text(tmp_path):
    a = _log(tmp_path, "1", "starting\n", code=-11, errors=0)
    b = _log(tmp_path, "2", "starting\n", code=-6, errors=0)
    assert L.problem_key(a) != L.problem_key(b)


def test_answered_list_keeps_newest_after_many_remembers(tmp_path):
    last = None
    for i in range(L.KEEP_ANSWERED * 3):
        last = _log(tmp_path, str(i), TB.format(msg=f"m{i}"))
        L._remember_answered(last)
    keys = L._answered(tmp_path)
    assert len(keys) == L.KEEP_ANSWERED
    assert L.problem_key(last) in keys


def test_answered_file_with_huge_junk_does_not_raise(tmp_path):
    (tmp_path / L.ANSWERED_FILE).write_text("x" * 1_000_000 + "\n" * 50_000,
                                            encoding="utf-8")
    path = _log(tmp_path, "1", _dump())
    L._remember_answered(path)
    L.last_unclean_session(tmp_path)


def test_answered_file_with_binary_garbage_does_not_raise(tmp_path):
    (tmp_path / L.ANSWERED_FILE).write_bytes(b"\xff\xfe\x00\x80\n" * 100)
    path = _log(tmp_path, "1", _dump())
    L._answered(tmp_path)
    assert L.last_unclean_session(tmp_path) == path


def test_newest_unanswered_wins_over_older_unanswered(tmp_path):
    _log(tmp_path, "1", TB.format(msg="old"))
    newest = _log(tmp_path, "2", TB.format(msg="new"), age=5)
    assert L.last_unclean_session(tmp_path) == newest


def test_older_answered_problem_does_not_hide_a_newer_other_one(tmp_path):
    L._remember_answered(_log(tmp_path, "1", TB.format(msg="a")))
    newest = _log(tmp_path, "2", TB.format(msg="b"), age=5)
    assert L.last_unclean_session(tmp_path) == newest


def test_clean_session_after_unclean_one_asks_nothing(tmp_path):
    # ASSUMES: only the most recent session is considered
    _log(tmp_path, "1", _dump(), code=-11)
    _log(tmp_path, "2", "", errors=0, age=5)
    assert L.last_unclean_session(tmp_path) is None


def test_cleanup_keeps_unclean_logs(tmp_path):
    bad = _log(tmp_path, "1", TB.format(msg="bad"), code=1)
    good = _log(tmp_path, "2", "", errors=0, age=5)
    L.delete_clean_logs(tmp_path)
    assert bad.exists() and not good.exists()


def test_cleanup_keeps_clean_exit_with_harmless_dump_deleted(tmp_path):
    path = tmp_path / "session-1.log"
    path.write_text(HEADER + _dump(), encoding="utf-8")
    with open(path, "a", encoding="utf-8") as f:
        f.write(L._footer(0, 9, L.count_errors(path, 0)))
    L.delete_clean_logs(tmp_path)
    assert not path.exists()


def test_concurrent_remembers_do_not_corrupt_the_file(tmp_path):
    # ASSUMES: two launcher instances may answer at once; no crash, no junk
    logs = [_log(tmp_path, str(i), TB.format(msg=f"m{i}")) for i in range(8)]
    errors = []

    def work(p):
        try:
            L._remember_answered(p)
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    ts = [threading.Thread(target=work, args=(p,)) for p in logs]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert not errors
    keys = L._answered(tmp_path)
    assert len(keys) == len(set(keys))
    assert all(k.strip() == k and k for k in keys)


@pytest.mark.real_reporter
def test_reporter_popen_raises_is_not_remembered(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("no exe")
    monkeypatch.setattr(L.subprocess, "Popen", boom)
    monkeypatch.setattr(L, "_reporters", [])
    path = _log(tmp_path, "1", _dump())
    try:
        L._open_reporter(path, ask=True)
    except OSError:
        pytest.fail("_open_reporter must not raise when the reporter cannot start")
    assert L._answered(tmp_path) == []


@pytest.mark.real_reporter
@pytest.mark.parametrize("word", ["ready", "declined"])
def test_answer_twice_keeps_one_key(tmp_path, monkeypatch, word):
    _fake_reporter(monkeypatch, word)
    path = _log(tmp_path, "1", _dump())
    L._open_reporter(path, ask=True)
    L._open_reporter(path, ask=True)
    assert L._answered(tmp_path) == [L.problem_key(path)]


@pytest.mark.real_reporter
def test_unknown_reporter_word_is_not_remembered(tmp_path, monkeypatch):
    # ASSUMES: anything other than ready/declined means no answer was given
    _fake_reporter(monkeypatch, "timeout")
    path = _log(tmp_path, "1", _dump())
    L._open_reporter(path, ask=True)
    assert L._answered(tmp_path) == []


# ── An old log is never asked about twice ────────────────────────────────────

def _count_asks(monkeypatch, word):
    """Run the real start-up check with a fake reporter; returns the list of
    logs the user was asked about."""
    asked = []
    _fake_reporter(monkeypatch, word)
    def wait(proc, seconds):
        return word
    monkeypatch.setattr(L, "_wait_ready", wait)
    def popen(args, *a, **k):
        if "--ask" in args:
            asked.append(Path(args[3]))
        return _Proc()
    monkeypatch.setattr(L.subprocess, "Popen", popen)
    return asked


@pytest.mark.real_reporter
@pytest.mark.parametrize("word", ["ready", "declined"])
def test_old_log_asked_once_over_many_starts(tmp_path, monkeypatch, word):
    asked = _count_asks(monkeypatch, word)
    path = _log(tmp_path, "1", _dump())
    for _ in range(5):
        L.check_last_session(tmp_path)
    assert asked == [path]
    assert L.OFFERED in L.footer_fields(path)


@pytest.mark.real_reporter
@pytest.mark.parametrize("word", ["ready", "declined"])
def test_old_log_not_asked_again_when_answered_file_is_lost(tmp_path, monkeypatch, word):
    asked = _count_asks(monkeypatch, word)
    path = _log(tmp_path, "1", _dump())
    L.check_last_session(tmp_path)
    (tmp_path / L.ANSWERED_FILE).unlink()       # the "report offered" line still guards it
    L.check_last_session(tmp_path)
    assert asked == [path]


@pytest.mark.real_reporter
@pytest.mark.parametrize("word", ["ready", "declined"])
def test_old_log_not_asked_again_when_it_cannot_be_marked(tmp_path, monkeypatch, word):
    asked = _count_asks(monkeypatch, word)
    path = _log(tmp_path, "1", _dump())
    monkeypatch.setattr(L, "_mark_offered", lambda p: None)   # log locked / read-only
    L.check_last_session(tmp_path)
    L.check_last_session(tmp_path)
    assert asked == [path]                      # the answered file guards it


@pytest.mark.real_reporter
def test_question_never_shown_asks_again_next_start(tmp_path, monkeypatch):
    asked = _count_asks(monkeypatch, None)      # no display: the user saw nothing
    path = _log(tmp_path, "1", _dump())
    L.check_last_session(tmp_path)
    L.check_last_session(tmp_path)
    assert asked == [path, path]


@pytest.mark.real_reporter
def test_log_shown_after_its_crash_is_not_asked_at_next_start(tmp_path, monkeypatch):
    asked = _count_asks(monkeypatch, "ready")
    path = _log(tmp_path, "1", _dump(), code=-11)
    assert L._open_reporter(path, "FAILED", "crashed", -11)   # window right after the crash
    L.check_last_session(tmp_path)
    assert asked == []


@pytest.mark.real_reporter
def test_answered_old_log_does_not_hide_a_new_problem(tmp_path, monkeypatch):
    asked = _count_asks(monkeypatch, "declined")
    old = _log(tmp_path, "1", _dump())
    L.check_last_session(tmp_path)
    new = _log(tmp_path, "2", TB.format(msg="new"), age=5)
    L.check_last_session(tmp_path)
    L.check_last_session(tmp_path)
    assert asked == [old, new]
