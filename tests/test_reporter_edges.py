"""Cases where the crash reporter used to fail or never ran: power loss,
shutdown, a killed launcher, broken Tk, overwritten footers, huge logs,
redaction gaps, silent buttons. One test (or a few) per case."""
import os
import sys
import threading
import time
import urllib.parse
from pathlib import Path

import pytest

from three_ps_lcca_gui import launcher, reporter

PY = sys.executable
WIN = sys.platform == "win32"


def _run(tmp_path, code):
    return launcher.run_session([PY, "-X", "faulthandler", "-u", "-c", code], tmp_path)


def _write_log(path, body="app output\n", footer=True, status="OK", errors=0, code=0):
    text = launcher._header(["x"]) + body
    if footer:
        text += ("\n" + launcher.RULE + "\nsession end   : 2026-01-01T00:00:00\n"
                 "duration      : 1 s\n"
                 f"exit code     : {code}\nresult        : r\nstatus        : {status}\n"
                 f"errors logged : {errors}\n" + launcher.RULE + "\n")
    path.write_text(text, encoding="utf-8")
    return path


# ── a fake reporter module, to test how the launcher starts it ──────────────

def _fake_reporter(tmp_path, monkeypatch, source):
    pkg = tmp_path / "fakemods"
    pkg.mkdir(exist_ok=True)
    (pkg / "fake_reporter.py").write_text(source, encoding="utf-8")
    monkeypatch.setenv("PYTHONPATH", str(pkg))
    monkeypatch.setattr(launcher, "REPORTER_MODULE", "fake_reporter")
    monkeypatch.setattr(launcher, "REPORTER_READY_SECONDS", 20)


READY_THEN_WAIT = (
    "import os, sys, time\n"
    "open(os.path.join(os.path.dirname(__file__), 'args.txt'), 'w').write(repr(sys.argv[1:]))\n"
    "os.write(1, b'ready\\n')\n"
    "time.sleep(30)\n")


@pytest.mark.real_reporter
def test_launcher_does_not_wait_for_the_reporter_to_close(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch, READY_THEN_WAIT)
    start = time.monotonic()
    assert launcher._open_reporter(tmp_path / "s.log", "FAILED", "exited with code 1", 1)
    assert time.monotonic() - start < 15           # the window sleeps for 30 s
    proc = launcher._reporters.pop()
    try:
        assert proc.poll() is None                 # still open
        args = (tmp_path / "fakemods" / "args.txt").read_text()
        assert "--status', 'FAILED'" in args and "--code', '1'" in args
    finally:
        proc.kill()


@pytest.mark.real_reporter
def test_reporter_retried_without_a_broken_tcl_library(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch,
                   "import os, sys\n"
                   "if 'TCL_LIBRARY' in os.environ: sys.exit(1)\n" + READY_THEN_WAIT)
    monkeypatch.setenv("TCL_LIBRARY", str(tmp_path / "wrong"))
    assert launcher._open_reporter(tmp_path / "s.log") is True
    launcher._reporters.pop().kill()


@pytest.mark.real_reporter
def test_reporter_that_never_says_ready_is_killed(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch, "import time; time.sleep(60)\n")
    monkeypatch.setattr(launcher, "REPORTER_READY_SECONDS", 1)
    assert launcher._open_reporter(tmp_path / "s.log") is False


@pytest.mark.real_reporter
def test_reporter_found_when_run_from_another_folder(tmp_path, monkeypatch):
    """It runs in the log folder; the package must still be found (dev runs
    from src/ find it only through the working folder)."""
    monkeypatch.delenv("PYTHONPATH", raising=False)
    env = next(launcher._reporter_envs())
    import subprocess
    out = subprocess.run([PY, "-c", "import three_ps_lcca_gui.reporter as r; print(r.__file__)"],
                         env=env, cwd=str(tmp_path), capture_output=True, text=True)
    assert out.returncode == 0, out.stderr


@pytest.mark.parametrize("console", [True, False])
def test_dialog_whenever_the_reporter_cannot_open(tmp_path, monkeypatch, console):
    shown = []
    monkeypatch.setattr(launcher, "_show_failure_dialog", lambda t, f: shown.append(t))
    if not console:
        monkeypatch.setattr(launcher.sys, "stderr", None)
    code, log = _run(tmp_path, "raise RuntimeError('boom')")
    launcher.report(code, log)
    assert len(shown) == 1


def test_reporter_gets_the_status_the_launcher_saw(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr(launcher, "_open_reporter", lambda *a: seen.append(a) or True)
    code, log = _run(tmp_path, "raise SystemExit(7)")
    launcher.report(code, log)
    assert seen == [(log, "FAILED", "exited with code 7", 7)]


# ── shutdown, sign-out, console close ───────────────────────────────────────

def test_session_ended_from_outside_is_stopped_and_opens_nothing(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(launcher, "_open_reporter", lambda *a: shown.append(a) or True)
    monkeypatch.setattr(launcher, "_show_failure_dialog", lambda t, f: shown.append(t))
    threading.Timer(1.0, launcher._session_ending).start()
    code, log = _run(tmp_path, "import time; time.sleep(2); raise SystemExit(1)")
    text = log.read_text(encoding="utf-8")
    assert text.count("session end   :") == 1           # written once
    assert "status        : STOPPED" in text
    launcher.report(code, log)
    assert shown == []


def test_footer_is_written_when_the_system_ends_the_session(tmp_path):
    """The watcher writes the footer itself: the launcher may be ended right
    after it returns."""
    def end_soon():
        time.sleep(1.0)
        launcher._session_ending()
        log = next(tmp_path.glob("session-*.log"))
        seen.append(log.read_text(encoding="utf-8"))
    seen = []
    t = threading.Thread(target=end_soon)
    t.start()
    _run(tmp_path, "import time; time.sleep(6)")
    t.join()
    assert "status        : STOPPED" in seen[0] and "exit code     : -" in seen[0]


def test_shutdown_cancelled_is_not_stopped():
    launcher._ENDING.set()
    assert launcher.session_status(1) == "STOPPED"
    launcher._ENDING.clear()
    assert launcher.session_status(1) == "FAILED"


@pytest.mark.skipif(not WIN, reason="Windows only")
def test_no_stopped_working_box_for_native_crashes():
    import ctypes
    k32 = ctypes.windll.kernel32
    old = k32.GetErrorMode()
    try:
        launcher._quiet_crash_dialogs()
        assert k32.GetErrorMode() & 0x0002          # SEM_NOGPFAULTERRORBOX
    finally:
        k32.SetErrorMode(old)


# ── output after the footer, from processes the app started ─────────────────

def test_late_output_from_a_child_process_cannot_overwrite_the_footer(tmp_path):
    grandchild = "import time; time.sleep(1.5); print('LATE ' * 40, flush=True)"
    code, log = _run(tmp_path,
                     "import subprocess, sys\n"
                     f"subprocess.Popen([sys.executable, '-c', {grandchild!r}])\n"
                     "raise RuntimeError('boom')")
    time.sleep(3)
    text = log.read_text(encoding="utf-8")
    assert "LATE" in text
    assert "\n" + launcher.RULE + "\nsession end   :" in text     # rule intact
    assert reporter.parse_log(text)["status"] == "FAILED"


def test_parse_log_survives_a_partly_overwritten_rule():
    text = (reporter.RULE + "\nsession start : x\n" + reporter.RULE + "\nout\n"
            + "worker says hi" + "=" * 58 + "\nsession end   : y\nduration      : 1 s\n"
            "exit code     : 1\nresult        : exited with code 1\nstatus        : FAILED\n"
            "errors logged : 1\n" + reporter.RULE + "\nmore output\n")
    info = reporter.parse_log(text)
    assert info["status"] == "FAILED"
    assert info["body"].endswith("worker says hi") and "session end" not in info["body"]


def test_override_beats_a_missing_footer(tmp_path):
    log = _write_log(tmp_path / "session-a.log", footer=False)
    s = reporter.Session(log)
    s.override("FAILED", "exited with code 2", "2")
    assert s.status == "FAILED" and "exited with code 2" in s.details()


# ── sessions the computer (or the launcher) did not survive ─────────────────

def test_unfinished_log_after_a_restart_is_interrupted(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-20260101-000000-999999.log",
                     body="Traceback (most recent call last):\nValueError: x\n", footer=False)
    os.utime(log, (1000, 1000))
    monkeypatch.setattr(launcher, "boot_time", lambda: 2000.0)
    monkeypatch.setattr(launcher, "_pid_alive", lambda pid: False)
    assert launcher.close_unfinished(tmp_path) == [(log, "INTERRUPTED")]
    s = reporter.Session(log)
    assert s.status == "INTERRUPTED" and s.errors == "1"
    assert "restarted or lost power" in s.result
    assert log.stat().st_mtime == 1000              # keeps its place in the list
    assert launcher.close_unfinished(tmp_path) == []   # only once


def test_unfinished_log_without_a_restart_is_unknown(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-20260101-000000-999999.log", footer=False)
    monkeypatch.setattr(launcher, "boot_time", lambda: 0.0)
    monkeypatch.setattr(launcher, "_pid_alive", lambda pid: False)
    assert launcher.close_unfinished(tmp_path) == [(log, "UNKNOWN")]


def test_log_of_a_running_launcher_is_left_alone(tmp_path, monkeypatch):
    log = _write_log(tmp_path / f"session-20260101-000000-{os.getpid()}.log", footer=False)
    assert launcher.close_unfinished(tmp_path) == []
    assert "session end" not in log.read_text(encoding="utf-8")


@pytest.mark.skipif(not WIN, reason="Windows only: an open file can be detected")
def test_log_still_written_by_an_orphaned_app_is_left_alone(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-20260101-000000-999999.log", footer=False)
    monkeypatch.setattr(launcher, "_pid_alive", lambda pid: False)
    with launcher._open_append(log):
        assert launcher.close_unfinished(tmp_path) == []


def test_nul_tail_from_a_power_loss_is_removed(tmp_path, monkeypatch):
    log = tmp_path / "session-20260101-000000-999999.log"
    log.write_bytes(launcher._header(["x"]).encode() + b"last words\n" + b"\x00" * 8192)
    monkeypatch.setattr(launcher, "_pid_alive", lambda pid: False)
    launcher.close_unfinished(tmp_path)
    data = log.read_bytes()
    assert b"\x00" not in data and b"last words" in data
    assert "last words" in reporter.last_error(reporter.Session(log).info["body"])


def test_interrupted_session_is_asked_about_at_next_start(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-20260101-000000-999999.log", footer=False)
    os.utime(log, (1000, 1000))
    monkeypatch.setattr(launcher, "boot_time", lambda: 2000.0)
    monkeypatch.setattr(launcher, "_pid_alive", lambda pid: False)
    seen = []
    monkeypatch.setattr(launcher, "_open_reporter", lambda *a, **k: seen.append((a, k)) or True)
    launcher.check_last_session(tmp_path)
    assert seen == [((log,), {"ask": True})]


# ── at start: was the last close clean? ─────────────────────────────────────

def _aged(path, t):
    os.utime(path, (t, t))
    return path


@pytest.mark.parametrize("status,errors,asked", [
    ("FAILED", 1, True), ("INTERRUPTED", 0, True), ("UNKNOWN", 0, True),
    ("OK", 2, True),                 # closed, but errors were logged
    ("OK", 0, False), ("STOPPED", 0, False)])
def test_last_session_unclean(tmp_path, status, errors, asked):
    log = _write_log(tmp_path / "session-a.log", status=status, errors=errors)
    assert (launcher.last_unclean_session(tmp_path) == log) is asked


def test_only_the_last_session_counts(tmp_path):
    _aged(_write_log(tmp_path / "session-a.log", status="FAILED", errors=1), 1000)
    _aged(_write_log(tmp_path / "session-b.log", status="OK"), 2000)
    assert launcher.last_unclean_session(tmp_path) is None


def test_a_running_session_is_not_the_last_close(tmp_path):
    failed = _aged(_write_log(tmp_path / "session-a.log", status="FAILED", errors=1), 1000)
    _aged(_write_log(tmp_path / "session-b.log", footer=False), 2000)   # still running
    assert launcher.last_unclean_session(tmp_path) == failed


def test_asked_only_once(tmp_path):
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    launcher._mark_offered(log)
    assert launcher.last_unclean_session(tmp_path) is None
    assert reporter.Session(log).status == "FAILED"          # the mark does not hide the footer


@pytest.mark.real_reporter
def test_reporter_shown_at_crash_time_is_not_asked_again(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch, READY_THEN_WAIT)
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    assert launcher._open_reporter(log, "FAILED")
    launcher._reporters.pop().kill()
    assert launcher.last_unclean_session(tmp_path) is None


@pytest.mark.real_reporter
def test_launch_app_answer_is_remembered_and_waited_for(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch,
                   "import os, time\nos.write(1, b'asking\\n')\ntime.sleep(2)\n"
                   "os.write(1, b'declined\\n')\n")
    monkeypatch.setattr(launcher, "REPORTER_READY_SECONDS", 1)   # answering takes longer
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    start = time.monotonic()
    assert launcher._open_reporter(log, ask=True)
    assert time.monotonic() - start >= 2           # the app waits for the answer
    launcher._reporters.pop()
    assert launcher.last_unclean_session(tmp_path) is None


def _press(root, label):
    def find(w):
        for c in w.winfo_children():
            if c.winfo_class() == "TButton" and c.cget("text") == label:
                return c
            hit = find(c)
            if hit:
                return hit
    root.after(300, lambda: find(root).invoke())


@pytest.mark.parametrize("label,expected", [("Report problem", True), ("Launch app", False)])
def test_start_up_question(tk_root, tmp_path, label, expected):
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    tk_root.deiconify()
    _press(tk_root, label)
    assert reporter.ask_report(tk_root, reporter.Session(log)) is expected


def test_start_up_question_text(tmp_path):
    failed = reporter.Session(_write_log(tmp_path / "session-a.log", status="FAILED"))
    failed.override(result="exited with code 1")
    assert reporter._problem_text(failed).startswith("It closed because of a problem (")
    survived = reporter.Session(_write_log(tmp_path / "session-b.log", status="OK", errors=3))
    assert "3 error(s)" in reporter._problem_text(survived)


# ── clean sessions are deleted at the next start ────────────────────────────

def test_clean_logs_are_deleted_at_start(tmp_path):
    clean = _write_log(tmp_path / "session-a.log", status="OK", errors=0)
    with_errors = _write_log(tmp_path / "session-b.log", status="OK", errors=2)
    failed = _write_log(tmp_path / "session-c.log", status="FAILED", errors=1, code=1)
    stopped = _write_log(tmp_path / "session-d.log", status="STOPPED")
    running = _write_log(tmp_path / "session-e.log", footer=False)
    assert launcher.delete_clean_logs(tmp_path) == [clean]
    assert not clean.exists()
    assert with_errors.exists() and failed.exists() and stopped.exists() and running.exists()


def test_main_deletes_the_last_clean_log_and_keeps_the_new_one(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "log_dir", lambda: tmp_path)
    monkeypatch.setattr(launcher, "app_command", lambda a: [PY, "-c", "pass"])
    assert launcher.main() == 0
    first = list(tmp_path.glob("session-*.log"))
    assert len(first) == 1
    time.sleep(1.1)                      # a new log name
    assert launcher.main() == 0
    second = list(tmp_path.glob("session-*.log"))
    assert len(second) == 1 and second != first     # only this session's log


# ── native crashes and hangs in the report ──────────────────────────────────

def test_native_crash_counts_as_an_error(tmp_path):
    code, log = _run(tmp_path, "import faulthandler; faulthandler._sigsegv()")
    assert "errors logged : 1" in log.read_text(encoding="utf-8")


def test_dump_keeps_the_current_thread_stack():
    body = "\n".join(
        ["Fatal Python error: Segmentation fault", ""]
        + [f"Thread 0x{i:04x} (most recent call first):\n  File \"t{i}.py\", line 1 in w\n"
           for i in range(20)]
        + ["Current thread 0x9999 (most recent call first):",
           '  File "crash.py", line 7 in boom', '  File "main.py", line 1 in <module>', "",
           "Extension modules: x (total: 1)"])
    err = reporter.last_error(body)
    assert err.startswith("Fatal Python error") and "crash.py" in err


def test_real_native_crash_dump_has_frames(tmp_path):
    code, log = _run(tmp_path, "import faulthandler\ndef boom():\n faulthandler._sigsegv()\nboom()")
    err = reporter.last_error(reporter.Session(log).info["body"])
    assert "in boom" in err


def test_hang_dump_is_found():
    body = ("ok\nTimeout (0:00:30)!\nThread 0x1 (most recent call first):\n"
            '  File "x.py", line 3 in frozen_ui\n')
    assert "frozen_ui" in reporter.last_error(body)


def test_hang_watchdog_writes_the_stack_of_a_frozen_loop(tmp_path):
    code, log = _run(tmp_path,
                     "import faulthandler, time\n"
                     "def frozen_ui():\n time.sleep(3)\n"
                     "faulthandler.dump_traceback_later(1, exit=False)\nfrozen_ui()")
    assert "frozen_ui" in log.read_text(encoding="utf-8")


# ── huge and odd logs ───────────────────────────────────────────────────────

def test_huge_log_is_listed_from_its_ends(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-a.log",
                     body="x" * 100 + "\n" + ("filler line\n" * 200_000)
                     + "Traceback (most recent call last):\nKeyError: 'end'\n",
                     status="FAILED", code=1)
    read = []
    real = reporter.read_ends
    monkeypatch.setattr(reporter, "read_ends", lambda p: read.append(p) or real(p))
    s = reporter.Session(log)
    assert s.status == "FAILED" and "KeyError: 'end'" in s.details()
    assert log.stat().st_size > 2 * reporter.ENDS_BYTES


def test_memory_error_does_not_stop_the_listing(tmp_path, monkeypatch):
    log = _write_log(tmp_path / "session-a.log")
    monkeypatch.setattr(reporter, "read_ends", lambda p: (_ for _ in ()).throw(MemoryError()))
    assert reporter.Session(log).status == "UNKNOWN"


def test_long_lines_are_cut_for_the_view():
    text = reporter._cut_long_lines("short\n" + "y" * 50_000 + "\r" + "z" * 10)
    assert max(len(l) for l in text.splitlines()) < reporter.MAX_VIEW_LINE + 50


# ── redaction ───────────────────────────────────────────────────────────────

def test_redacts_escaped_and_encoded_home():
    home = str(Path.home())
    escaped = home.replace("\\", "\\\\")
    encoded = urllib.parse.quote(home.replace("\\", "/"), safe="")
    out = reporter.redact(f"OSError: '{escaped}\\\\x.lcca' and file:///{encoded}%2Fy")
    assert Path.home().name not in out.replace("~", "")


def test_redacts_user_and_computer_names_and_emails(monkeypatch):
    monkeypatch.setattr(reporter, "_words", lambda: ("ann_k", "WORKPC-7"))
    reporter._patterns.cache_clear()
    try:
        out = reporter.redact(r"\\WORKPC-7\Users\ann_k\x /mnt/c/Users/ann_k/y "
                              "mail ann@example.org, OneDrive - Acme Corp\\z")
        assert "ann_k" not in out and "WORKPC-7" not in out and "ann@" not in out
        assert "Acme" not in out
    finally:
        reporter._patterns.cache_clear()


def test_redaction_keeps_a_longer_folder_name():
    home = str(Path.home())
    assert reporter.redact(home + "2\\x").startswith(home[:3]) or "~2" not in reporter.redact(
        home + "2\\x")


@pytest.mark.skipif(not WIN, reason="Windows 8.3 names")
def test_redacts_short_8dot3_home(monkeypatch):
    short = reporter._short_path(str(Path.home()))
    if not short or short == str(Path.home()):
        pytest.skip("8.3 names are off on this drive")
    assert reporter.redact(short + "\\x") == "~\\x"


# ── window ──────────────────────────────────────────────────────────────────

@pytest.fixture
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield root
    try:
        root.destroy()
    except tk.TclError:
        pass


def test_save_failure_is_reported(tk_root, tmp_path):
    code, log = _run(tmp_path, "raise RuntimeError('boom')")
    w = reporter.ReporterWindow(tk_root, tmp_path, log)
    assert w.save_report(tmp_path / "missing" / "r.txt") is None
    assert "Could not save" in w.status.cget("text")


def test_cancelled_save_does_nothing(tk_root, tmp_path, monkeypatch):
    from tkinter import filedialog
    code, log = _run(tmp_path, "raise RuntimeError('boom')")
    monkeypatch.setattr(filedialog, "asksaveasfilename", lambda **k: "")
    w = reporter.ReporterWindow(tk_root, tmp_path, log)
    assert w.save_report() is None and w.status.cget("text") == ""


def test_save_dialog_offers_a_txt_in_downloads(tk_root, tmp_path, monkeypatch):
    from tkinter import filedialog
    asked = {}
    monkeypatch.setattr(reporter, "show_in_folder", lambda p: True)
    monkeypatch.setattr(filedialog, "asksaveasfilename",
                        lambda **k: asked.update(k) or str(tmp_path / "chosen.txt"))
    code, log = _run(tmp_path, "raise RuntimeError('boom')")
    w = reporter.ReporterWindow(tk_root, tmp_path, log)
    assert w.save_report() == tmp_path / "chosen.txt"
    assert asked["initialfile"] == "3psLCCA-report.txt"
    assert asked["initialdir"] == str(reporter.downloads_folder())


def test_missing_log_folder_is_reported(tk_root, tmp_path):
    w = reporter.ReporterWindow(tk_root, tmp_path / "gone")
    w.open_folder()
    assert "no longer exists" in w.status.cget("text")


def test_error_in_a_button_shows_in_the_window(tk_root, tmp_path):
    w = reporter.ReporterWindow(tk_root, tmp_path)
    tk_root.report_callback_exception(RuntimeError, RuntimeError("bad"), None)
    assert "bad" in w.status.cget("text")


def test_window_uses_the_launcher_status(tk_root, tmp_path):
    log = _write_log(tmp_path / "session-a.log", footer=False)
    w = reporter.ReporterWindow(tk_root, tmp_path, log,
                                {"status": "FAILED", "result": "exited with code 9", "code": "9"})
    assert "closed because of a problem" in w.headline.cget("text")
    assert "exited with code 9" in w.fact.cget("text")


@pytest.mark.skipif(not WIN, reason="Windows clipboard")
def test_copied_details_survive_closing_the_window(tmp_path):
    tk = pytest.importorskip("tkinter")
    code, log = _run(tmp_path, "raise RuntimeError('clip-test')")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    reporter.ReporterWindow(root, tmp_path, log).copy_details()
    root.destroy()
    import subprocess
    pasted = subprocess.run(["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
                            capture_output=True, text=True, timeout=60).stdout
    assert "clip-test" in pasted


# ── simple window ────────────────────────────────────────────────────────────

@pytest.mark.parametrize("status,errors,words,problem", [
    ("FAILED", 1, "closed because of a problem", True),
    ("INTERRUPTED", 0, "closed unexpectedly", True),
    ("OK", 3, "ran into errors", True),
    ("OK", 0, "closed normally", False),
    ("STOPPED", 0, "closed by Windows", False),
])
def test_headline_says_what_happened_in_plain_words(tmp_path, status, errors, words, problem):
    log = _write_log(tmp_path / "session-a.log", status=status, errors=errors)
    headline, advice, is_problem = reporter.summary(reporter.Session(log))
    assert words in headline and is_problem is problem
    assert "code" not in headline


def test_what_the_user_was_doing_goes_into_the_report(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(reporter, "show_in_folder", lambda p: True)
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    w = reporter.ReporterWindow(tk_root, tmp_path, log)
    w.doing.insert("1.0", "Clicked Calculate on bridge 2")
    text = w.save_report(tmp_path / "r.txt").read_text(encoding="utf-8")
    assert "What I was doing: Clicked Calculate on bridge 2" in text


def test_technical_details_are_hidden_until_asked(tk_root, tmp_path):
    log = _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    w = reporter.ReporterWindow(tk_root, tmp_path, log)
    assert not w.details.winfo_manager()
    w.toggle_details()
    assert w.details.winfo_manager()
    w.toggle_details()
    assert not w.details.winfo_manager()


def _problem_logs(tmp_path):
    """Seven failures and a clean session after them, oldest first."""
    fails = [_aged(_write_log(tmp_path / f"session-{i}.log", status="FAILED", errors=1),
                   1000 + i) for i in range(7)]
    ok = _aged(_write_log(tmp_path / "session-ok.log", status="OK"), 2000)
    return fails, ok


def test_window_shows_only_the_latest_problem(tk_root, tmp_path):
    fails, ok = _problem_logs(tmp_path)
    w = reporter.ReporterWindow(tk_root, tmp_path)
    assert w.selected().path == fails[-1]
    assert not hasattr(w, "tree")


def _logs_in(path):
    return {line[5:] for line in path.read_text(encoding="utf-8").splitlines()
            if line.startswith("Log: ")}


def test_report_has_one_problem_unless_the_box_is_ticked(tk_root, tmp_path, monkeypatch):
    monkeypatch.setattr(reporter, "show_in_folder", lambda p: True)
    fails, ok = _problem_logs(tmp_path)
    w = reporter.ReporterWindow(tk_root, tmp_path)
    assert _logs_in(w.save_report(tmp_path / "one.txt")) == {fails[-1].name}
    w.include_earlier.set(True)
    assert _logs_in(w.save_report(tmp_path / "five.txt")) == {f.name for f in fails[-5:]}


def test_box_is_hidden_on_the_first_problem(tk_root, tmp_path):
    _write_log(tmp_path / "session-a.log", status="FAILED", errors=1)
    w = reporter.ReporterWindow(tk_root, tmp_path)
    assert w.earlier_box.instate(["disabled"])
    assert not w.earlier_box.winfo_manager()


@pytest.mark.parametrize("count, label", [
    (2, "Also include the earlier problem"),
    (3, "Also include the 2 earlier problems"),
    (9, "Also include the 4 earlier problems"),
])
def test_box_says_how_many_earlier_problems(tk_root, tmp_path, count, label):
    for i in range(count):
        p = tmp_path / f"session-{i}.log"
        _write_log(p, status="FAILED", errors=1)
        os.utime(p, (1000 + i, 1000 + i))
    w = reporter.ReporterWindow(tk_root, tmp_path)
    assert w.earlier_box.cget("text") == label
    assert w.earlier_box.winfo_manager() == "grid"


def test_report_has_install_and_system_facts(tmp_path):
    info = reporter.system_info(tmp_path)
    for label in ("os", "machine", "memory", "admin rights", "install type",
                  "install path", "install writable", "app folder", "user data", "python",
                  "PySide6", "locale", "logs folder", "disk (logs)"):
        assert f"\n{label:<17}: " in "\n" + info, label
    assert str(Path.home()) not in info


def test_a_failing_fact_does_not_stop_the_report(tmp_path, monkeypatch):
    def boom():
        raise OSError("no access")
    monkeypatch.setattr(reporter, "_is_admin", boom)
    monkeypatch.setattr(reporter, "_memory", boom)
    info = reporter.system_info(tmp_path)
    assert "admin rights     : unknown (OSError)" in info
    assert "memory           : unknown (OSError)" in info


@pytest.mark.parametrize("text, expected", [
    (r"Opened E:\Clients\Acme Corp\bridge 2.lcca ok", r"Opened <folder>\bridge 2.lcca ok"),
    ('File "D:/work/acme/x.py", line 3', 'File "<folder>/x.py", line 3'),
    (r"\\acme-server\share\bridges\b.lcca", r"<folder>\b.lcca"),
    (r"~\Documents\Acme\p.lcca and ~\AppData\Local\x\y.log",
     r"<folder>\p.lcca and ~\AppData\Local\x\y.log"),
    ("ratio 3:2, about ~5 s, see https://a.b/c", "ratio 3:2, about ~5 s, see https://a.b/c"),
    # Linux/macOS folders outside home
    ("/mnt/data/Clients/Acme/bridge.lcca", "<folder>/bridge.lcca"),
    ('File "/media/usb/Clients/Acme Corp/x.py", line 3', 'File "<folder>/x.py", line 3'),
    ("copied /a/b.txt to /c/d.txt", "copied <folder>/b.txt to <folder>/d.txt"),
    ("~/AppData/Local/x/y.log", "~/AppData/Local/x/y.log"),
    # a / that does not start a path
    ("and/or 3/4 ./x/y file:///z ratio 1 / 2 30/11/2026",
     "and/or 3/4 ./x/y file:///z ratio 1 / 2 30/11/2026"),
])
def test_other_folders_keep_only_the_file_name(text, expected):
    assert reporter.redact(text) == expected


def test_dotted_user_name_is_hidden_whole(monkeypatch):
    # john.smith used to become <user>.smith: only computer names are cut at a dot
    monkeypatch.setattr(reporter.getpass, "getuser", lambda: "john.smith")
    monkeypatch.setattr(reporter.socket, "gethostname", lambda: "pc-acme7.corp.example.com")
    monkeypatch.setattr(reporter.platform, "node", lambda: "pc-acme7.corp.example.com")
    words = reporter._words()
    assert "john.smith" in words and "pc-acme7" in words
    reporter._patterns.cache_clear()
    try:
        out = reporter.redact(r"\\pc-acme7\share\john.smith\x and user john.smith")
        assert "smith" not in out and "acme7" not in out
    finally:
        reporter._patterns.cache_clear()


def test_writable_is_yes_for_a_writable_folder_and_leaves_nothing(tmp_path):
    assert reporter._writable(tmp_path) == "yes"
    assert list(tmp_path.iterdir()) == []


def test_writable_is_no_for_a_missing_folder(tmp_path):
    assert reporter._writable(tmp_path / "gone") == "no (read-only)"


@pytest.mark.skipif(not WIN, reason="Windows folder permissions")
def test_writable_is_no_for_a_folder_only_admins_can_write():
    # like an All Users install in ProgramData: os.access said yes here
    import ctypes
    if ctypes.windll.shell32.IsUserAnAdmin():
        pytest.skip("running as administrator")
    system32 = Path(os.environ["SystemRoot"]) / "System32"
    assert reporter._writable(system32) == "no (read-only)"


@pytest.mark.skipif(WIN, reason="POSIX folder permissions")
def test_writable_is_no_for_a_read_only_folder(tmp_path):
    if os.geteuid() == 0:
        pytest.skip("root can write anywhere")
    ro = tmp_path / "ro"
    ro.mkdir(mode=0o555)
    try:
        assert reporter._writable(ro) == "no (read-only)"
    finally:
        ro.chmod(0o755)


def test_app_and_python_folders_become_placeholders():
    app = Path(reporter.__file__).resolve().parent / "gui" / "main.py"
    assert reporter.redact(f'File "{app}", line 1') == \
        'File "<app>{0}three_ps_lcca_gui{0}gui{0}main.py", line 1'.format(os.sep)
    # A file inside sys.prefix, not sys.executable: the Microsoft Store Python
    # runs from an alias in %LOCALAPPDATA%\Microsoft\WindowsApps, outside its prefix.
    exe = os.path.join(sys.prefix, "python.exe" if os.name == "nt" else "bin/python")
    assert reporter.redact(exe).startswith("<python>")


def test_locale_has_no_country(tmp_path):
    line = next(l for l in reporter.system_info(tmp_path).splitlines()
                if l.startswith("locale"))
    assert "_" not in line.split(",")[0]


# ── Help > Report a Problem in the app: report the session that is running ──────

WRITE_ARGS = (
    "import os, sys\n"
    "open(os.path.join(os.path.dirname(__file__), 'args.txt'), 'w').write(repr(sys.argv[1:]))\n")


def _wait_for(path, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not path.exists():
        time.sleep(0.05)
    return path.exists()


def test_report_issue_opens_reporter_on_running_log(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch, WRITE_ARGS)
    log = _write_log(tmp_path / "session-20260101-000000-1.log", footer=False)
    monkeypatch.setenv(launcher.SESSION_ENV, str(log))
    assert launcher.report_running_session()
    args_file = tmp_path / "fakemods" / "args.txt"
    assert _wait_for(args_file)
    args = eval(args_file.read_text())
    assert args[0] == str(log)
    assert args[args.index("--status") + 1] == "RUNNING"


def test_report_issue_without_launcher_shows_latest_problem(tmp_path, monkeypatch):
    _fake_reporter(tmp_path, monkeypatch, WRITE_ARGS)
    monkeypatch.delenv(launcher.SESSION_ENV, raising=False)
    monkeypatch.setattr(launcher, "log_dir", lambda: tmp_path)
    assert launcher.report_running_session()
    args_file = tmp_path / "fakemods" / "args.txt"
    assert _wait_for(args_file)
    assert eval(args_file.read_text()) == []


def test_report_issue_says_false_when_it_cannot_start(tmp_path, monkeypatch):
    monkeypatch.setenv(launcher.SESSION_ENV, str(tmp_path / "s.log"))
    monkeypatch.setattr(launcher.subprocess, "Popen",
                        lambda *a, **k: (_ for _ in ()).throw(OSError("no")))
    assert launcher.report_running_session() is False


def test_running_session_is_offered_for_report(tmp_path):
    log = _write_log(tmp_path / "session-20260101-000000-1.log",
                     body="loading...\n", footer=False)
    s = reporter.Session(log)
    s.override(status="RUNNING", result="is still running")
    headline, advice, problem = reporter.summary(s)
    assert problem and "stuck" in advice
    assert "is still running" in s.details()
