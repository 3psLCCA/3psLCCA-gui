"""launcher.py writes one log per session with everything the app printed
and how the session ended, including native crashes."""
import sys

from three_ps_lcca_gui import launcher


def _run(tmp_path, code):
    return launcher.run_session([sys.executable, "-X", "faulthandler", "-u", "-c", code], tmp_path)


def test_normal_exit_is_logged(tmp_path):
    code, log = _run(tmp_path, "print('hello from app'); import logging; logging.warning('a warning')")
    text = log.read_text(encoding="utf-8")
    assert code == 0
    assert "hello from app" in text
    assert "a warning" in text
    assert "result        : closed normally" in text


def test_python_exception_is_logged(tmp_path):
    code, log = _run(tmp_path, "raise RuntimeError('boom at startup')")
    text = log.read_text(encoding="utf-8")
    assert code == 1
    assert "Traceback" in text and "boom at startup" in text
    assert "exited with code 1" in text


def test_abort_is_logged(tmp_path):
    code, log = _run(tmp_path, "import faulthandler; faulthandler._sigsegv()")
    text = log.read_text(encoding="utf-8")
    assert code != 0
    assert "Fatal Python error" in text
    assert "crashed" in text


def test_native_crash_exit_is_logged(tmp_path):
    # Process killed the way a crash inside Qt or a DLL kills it:
    # access violation status on Windows, SIGSEGV elsewhere.
    if sys.platform == "win32":
        crash = "import ctypes; ctypes.windll.kernel32.ExitProcess(0xC0000005)"
    else:
        crash = "import os, signal; os.kill(os.getpid(), signal.SIGSEGV)"
    code, log = _run(tmp_path, "print('before crash'); " + crash)
    text = log.read_text(encoding="utf-8")
    assert "before crash" in text
    assert "result        : crashed" in text


def test_non_ascii_output(tmp_path):
    code, log = _run(tmp_path, "print('Mumbai – ₹ 1,000 µm')")
    assert "Mumbai – ₹ 1,000 µm" in log.read_text(encoding="utf-8")


def test_long_log_keeps_head_and_tail(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "MAX_LOG_BYTES", 4000)
    monkeypatch.setattr(launcher, "_HEAD_BYTES", 1000)
    code, log = _run(tmp_path, "print('FIRST'); [print('x' * 100) for _ in range(500)]; print('LAST')")
    text = log.read_text(encoding="utf-8")
    assert log.stat().st_size < 4200
    assert "session start" in text and "FIRST" in text
    assert "LAST" in text and "result        : closed normally" in text
    assert "bytes removed" in text


def test_old_sessions_are_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "KEEP_SESSIONS", 3)
    for i in range(5):
        (tmp_path / f"session-20260101-00000{i}-1.log").write_text("old")
    _run(tmp_path, "pass")
    logs = sorted(p.name for p in tmp_path.glob("session-*.log"))
    assert len(logs) == 3
    assert "session-20260101-000000-1.log" not in logs


def test_describe_exit():
    assert launcher.describe_exit(0) == "closed normally"
    assert launcher.describe_exit(-11) == "crashed (signal 11)"
    assert launcher.describe_exit(0xC0000005) == "crashed (code 0xC0000005)"
    assert launcher.describe_exit(2) == "exited with code 2"
    if sys.platform == "win32":
        assert launcher.describe_exit(3) == "crashed (aborted)"


def test_failed_session_is_marked_failed(tmp_path):
    code, log = _run(tmp_path, "raise RuntimeError('boom')")
    text = log.read_text(encoding="utf-8")
    assert "status        : FAILED" in text
    assert "errors logged : 1" in text


def test_clean_session_with_survived_error_is_ok(tmp_path):
    code, log = _run(tmp_path, "import traceback\ntry:\n 1/0\nexcept Exception:\n traceback.print_exc()")
    text = log.read_text(encoding="utf-8")
    assert code == 0
    assert "status        : OK" in text
    assert "errors logged : 1" in text
    assert "1 error(s) were logged" in launcher.summary(code, 1, log)


def test_report_prints_on_console(tmp_path, capsys):
    code, log = _run(tmp_path, "raise SystemExit(2)")
    launcher.report(code, log)
    err = capsys.readouterr().err
    assert "3PS LCCA exited with code 2" in err and str(log) in err


def test_report_without_console_shows_dialog_only_on_failure(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(launcher, "_show_failure_dialog", lambda text, folder: shown.append(text))
    monkeypatch.setattr(launcher.sys, "stderr", None)
    ok_code, ok_log = _run(tmp_path, "pass")
    launcher.report(ok_code, ok_log)
    assert shown == []
    bad_code, bad_log = _run(tmp_path, "raise RuntimeError('x')")
    launcher.report(bad_code, bad_log)
    assert len(shown) == 1 and str(bad_log) in shown[0]


def test_chained_exception_counts_once(tmp_path):
    code, log = _run(tmp_path, "try:\n 1/0\nexcept Exception:\n raise ValueError('second')")
    assert "errors logged : 1" in log.read_text(encoding="utf-8")


def test_quoted_traceback_is_not_counted(tmp_path):
    code, log = _run(tmp_path, "print('see: Traceback (most recent call last):')")
    assert "errors logged : 0" in log.read_text(encoding="utf-8")


def test_unwritable_log_still_starts_app(tmp_path, monkeypatch):
    missing = tmp_path / "no" / "such" / "folder"   # header write fails
    marker = tmp_path / "ran.txt"
    monkeypatch.setattr(launcher, "log_dir", lambda: missing)
    monkeypatch.setattr(launcher, "app_command", lambda args: [
        sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"])
    assert launcher.main() == 0
    assert marker.exists()


def test_current_log_is_never_pruned(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "KEEP_SESSIONS", 2)
    for name in ("session-29991231-235959-1.log", "session-29991231-235958-1.log"):
        (tmp_path / name).write_text("future")   # sorts after the current log
    code, log = _run(tmp_path, "pass")
    assert log.exists()
    assert len(list(tmp_path.glob("session-*.log"))) == 2


def test_cap_cuts_at_line_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "MAX_LOG_BYTES", 4000)
    monkeypatch.setattr(launcher, "_HEAD_BYTES", 1000)
    code, log = _run(tmp_path, "[print('₹' * 50) for _ in range(300)]")
    text = log.read_text(encoding="utf-8")     # strict: no split character
    assert not list(tmp_path.glob("*.tmp"))
    for line in text.splitlines():
        assert not line.startswith("₹") or line == "₹" * 50


def test_shutdown_stop_is_not_a_failure_dialog(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(launcher, "_show_failure_dialog", lambda t, f: shown.append(t))
    monkeypatch.setattr(launcher.sys, "stderr", None)
    log = tmp_path / "x.log"
    log.write_text("")
    launcher.report(0xC000013A, log)
    assert shown == []
    assert launcher.session_status(0xC000013A) == "STOPPED"
