"""One test per edge case raised in dev_notes/logger.md, in the same order.

Fixed items are normal tests. Items that are known and not fixed are
xfail(strict=True), so fixing one makes its test fail until the marker is
removed. Items that cannot apply to this project are skipped with the reason.
"""
import ast
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from three_ps_lcca_gui import launcher as L

WIN = sys.platform == "win32"
PY = sys.executable


def _cmd(code):
    return [PY, "-X", "faulthandler", "-u", "-c", code]


def _run(tmp_path, code):
    return L.run_session(_cmd(code), tmp_path)


def _text(log):
    return log.read_text(encoding="utf-8", errors="replace")


class FakeProc:
    def __init__(self, interrupts=0, code=0):
        self.interrupts, self.code, self.signals = interrupts, code, []

    def wait(self):
        if self.interrupts:
            self.interrupts -= 1
            raise KeyboardInterrupt
        return self.code

    def send_signal(self, sig):
        self.signals.append(sig)


# ══ All platforms: the launcher can fail to start the app or lose the code ══

def test_header_write_failure_still_starts_app(tmp_path, monkeypatch):
    marker = tmp_path / "ran.txt"
    monkeypatch.setattr(L, "log_dir", lambda: tmp_path / "missing" / "dir")
    monkeypatch.setattr(L, "app_command", lambda a: [PY, "-c", f"open({str(marker)!r},'w')"])
    assert L.main() == 0
    assert marker.exists()


def test_launcher_import_is_stdlib_only():
    code = ("import sys, three_ps_lcca_gui.launcher as l; l.log_dir(); "
            "bad = [m for m in ('PySide6', 'shiboken6', 'numpy') if m in sys.modules]; "
            "sys.exit(1 if bad else 0)")
    src = str(Path(L.__file__).parents[1])
    r = subprocess.run([PY, "-c", code], env={**os.environ, "PYTHONPATH": src})
    assert r.returncode == 0


def test_fallback_child_gets_closed_stdin():
    r = L.run_unlogged([PY, "-c", "import sys; sys.exit(0 if sys.stdin.read() == '' else 5)"])
    assert r == 0


def test_fallback_start_failure_returns_1_without_exception():
    assert L.run_unlogged([str(Path("no") / "such" / "program.exe")]) == 1


def test_fallback_failure_is_reported(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(L, "log_dir", lambda: (_ for _ in ()).throw(OSError("no folder")))
    monkeypatch.setattr(L, "app_command", lambda a: [PY, "-c", "raise SystemExit(4)"])
    monkeypatch.setattr(L, "_show_failure_dialog", lambda t, f: shown.append((t, f)))
    monkeypatch.setattr(L.sys, "stderr", None)
    assert L.main() == 4
    assert len(shown) == 1 and "No log could be saved" in shown[0][0] and shown[0][1] is None


def test_source_parses_as_oldest_supported_python():
    # pyproject: requires-python >= 3.10, so `int | None` is fine; 3.9 is not supported.
    ast.parse(Path(L.__file__).read_text(encoding="utf-8"), feature_version=(3, 10))


@pytest.mark.skip(reason="not applicable: shipped as a conda package, never a frozen exe")
def test_frozen_build_does_not_relaunch_itself():
    pass


@pytest.mark.parametrize("exe", ["", None])
def test_empty_or_none_executable(tmp_path, exe):
    code, log = L.run_session([exe, "-c", "pass"], tmp_path)
    assert code == 1
    assert "Could not start the app" in _text(log)


def test_end_of_session_failures_keep_exit_code(tmp_path, monkeypatch):
    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(L, "_footer", boom)
    monkeypatch.setattr(L, "_cap_size", boom)
    monkeypatch.setattr(L, "_prune", boom)
    code, log = _run(tmp_path, "raise SystemExit(9)")
    assert code == 9


# ══ Logs can be lost or wrong ══

@pytest.mark.xfail(strict=True, reason="not fixed: the size cap is applied only after the app exits")
def test_runaway_log_is_capped_while_running(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MAX_LOG_BYTES", 50_000)
    monkeypatch.setattr(L, "_HEAD_BYTES", 10_000)
    t = threading.Thread(target=_run, args=(tmp_path, (
        "import sys, time; [sys.stdout.write('x' * 99 + '\\n') for _ in range(5000)]; "
        "sys.stdout.flush(); time.sleep(3)")))
    t.start()
    time.sleep(1.5)
    size = max(p.stat().st_size for p in tmp_path.glob("session-*.log"))
    t.join()
    assert size <= 60_000


def test_count_errors_streams_large_log(tmp_path):
    log = tmp_path / "big.log"
    with open(log, "w", encoding="utf-8") as f:
        for _ in range(20_000):
            f.write(L.TRACEBACK + "\n  File x\nValueError: y\n" + "z" * 500 + "\n")
    assert L.count_errors(log) == 20_000


def test_count_errors_survives_memory_error(tmp_path, monkeypatch):
    log = tmp_path / "x.log"
    log.write_text(L.TRACEBACK)
    import builtins
    real_open = builtins.open
    monkeypatch.setattr(builtins, "open", lambda *a, **k: (_ for _ in ()).throw(MemoryError())
                        if str(a[0]) == str(log) else real_open(*a, **k))
    assert L.count_errors(log) == 0


def test_cap_failure_leaves_log_intact(tmp_path, monkeypatch):
    log = tmp_path / "session-1.log"
    original = ("line\n" * 2000).encode()
    log.write_bytes(original)
    monkeypatch.setattr(L, "MAX_LOG_BYTES", 1000)
    monkeypatch.setattr(L, "_HEAD_BYTES", 200)
    monkeypatch.setattr(L.os, "replace", lambda a, b: (_ for _ in ()).throw(OSError("locked")))
    with pytest.raises(OSError):
        L._cap_size(log)
    assert log.read_bytes() == original
    assert not list(tmp_path.glob("*.tmp"))


def test_cap_never_splits_utf8(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MAX_LOG_BYTES", 4000)
    monkeypatch.setattr(L, "_HEAD_BYTES", 1001)   # odd sizes land inside characters
    code, log = _run(tmp_path, "[print('₹µ' * 33) for _ in range(300)]")
    log.read_text(encoding="utf-8")  # strict decode must not fail


def test_report_uses_footer_count(tmp_path, monkeypatch, capsys):
    log = tmp_path / "x.log"
    log.write_text(L.TRACEBACK + "\n" + L._footer(0, 1, errors=5), encoding="utf-8")
    L.report(0, log)
    assert "5 error(s)" in capsys.readouterr().err


def test_current_log_survives_names_that_sort_later(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "KEEP_SESSIONS", 1)
    (tmp_path / "session-29991231-235959-1.log").write_text("clock was wrong")
    code, log = _run(tmp_path, "pass")
    assert log.exists()


def test_prune_by_modification_time_not_name(tmp_path):
    old_name_new_file = tmp_path / "session-20000101-000000-1.log"
    new_name_old_file = tmp_path / "session-20991231-000000-1.log"
    new_name_old_file.write_text("a")
    old_name_new_file.write_text("b")
    os.utime(new_name_old_file, (1_000_000, 1_000_000))
    L._prune(tmp_path, keep=1)
    assert old_name_new_file.exists() and not new_name_old_file.exists()


def test_chained_exception_counts_once(tmp_path):
    code, log = _run(tmp_path, "try:\n 1/0\nexcept Exception as e:\n raise ValueError() from e")
    assert "errors logged : 1" in _text(log)


def test_quoted_traceback_not_counted(tmp_path):
    code, log = _run(tmp_path, "print('quote: Traceback (most recent call last):')")
    assert "errors logged : 0" in _text(log)


def test_fatal_error_is_failed_even_without_traceback(tmp_path):
    # faulthandler dumps and Qt fatals are not counted as errors, but the
    # exit code still marks the session FAILED.
    code, log = _run(tmp_path, "import faulthandler; faulthandler._sigsegv()")
    assert "status        : FAILED" in _text(log)


def test_log_removed_mid_session(tmp_path):
    code, log = _run(tmp_path, (
        "import os, sys\n"
        "try: os.remove(os.environ['THREEPSLCCA_SESSION_LOG'])\n"
        "except OSError: pass\n"
        "sys.exit(6)"))
    assert code == 6


# ══ Signals and process tracking ══

def test_repeated_ctrl_c_keeps_waiting():
    assert L._wait(FakeProc(interrupts=3, code=5)) == 5


@pytest.mark.skipif(WIN, reason="SIGTERM/SIGHUP forwarding is Linux/macOS only")
def test_sigterm_is_forwarded_to_app():
    import signal
    proc = FakeProc()
    restore = L._forward_signals(proc)
    try:
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.1)
    finally:
        restore()
    assert signal.SIGTERM in proc.signals


@pytest.mark.skip(reason="not applicable: the app never restarts or re-executes itself")
def test_app_restart_is_tracked():
    pass


# ══ Smaller points ══

def test_stdin_is_closed_for_the_app(tmp_path):
    code, log = _run(tmp_path, "import sys; sys.exit(0 if sys.stdin.read() == '' else 5)")
    assert code == 0


@pytest.mark.xfail(strict=True, reason="not fixed: -P would break dev runs from src/, "
                                       "which find the package through the cwd")
def test_cwd_is_not_on_app_sys_path():
    assert "-P" in L.app_command([])


@pytest.mark.xfail(strict=True, reason="not fixed: the console line says 'exited with code 1'; "
                                       "the log body says 'Could not start the app'")
def test_start_failure_summary_says_could_not_start(tmp_path):
    code, log = L.run_session([str(tmp_path / "missing.exe")], tmp_path)
    assert "could not start" in L.summary(code, 0, log).lower()


@pytest.mark.skip(reason="accepted: local time is what users read; duration is informational")
def test_timestamps_are_timezone_aware():
    pass


@pytest.mark.skip(reason="accepted: no caller uses the launcher's own exit status on POSIX")
def test_negative_exit_code_survives_sys_exit():
    pass


@pytest.mark.skip(reason="accepted: logs live in the user's own profile folder")
def test_log_permissions_are_private():
    pass


# ══ Windows ══

@pytest.mark.skip(reason="design: the shortcut starts pythonw (INSTALLER_PLAN Phase 2), "
                         "where stderr is None and the dialog shows")
def test_dialog_when_started_by_python_exe_from_shortcut():
    pass


def test_console_close_or_shutdown_is_stopped_not_crashed(tmp_path, monkeypatch):
    shown = []
    monkeypatch.setattr(L, "_show_failure_dialog", lambda t, f: shown.append(t))
    monkeypatch.setattr(L.sys, "stderr", None)
    log = tmp_path / "x.log"
    log.write_text("")
    L.report(0xC000013A, log)
    assert shown == []                       # would block Windows shutdown
    assert L.describe_exit(0xC000013A).startswith("stopped")
    assert L.session_status(0xC000013A) == "STOPPED"


@pytest.mark.skipif(not WIN, reason="Windows only")
def test_message_box_is_foreground_and_topmost(monkeypatch):
    import ctypes
    seen = {}
    monkeypatch.setattr(ctypes.windll.user32, "MessageBoxW",
                        lambda h, text, title, flags: seen.setdefault("flags", flags) and 7)
    L._ask_windows("x", ask=True)
    assert seen["flags"] & 0x10000 and seen["flags"] & 0x40000


@pytest.mark.skip(reason="not controllable: the Windows Error Reporting dialog is system policy")
def test_wer_dialog_does_not_delay_footer():
    pass


def test_qt_messages_reach_the_log(tmp_path):
    pytest.importorskip("PySide6")
    exe = PY
    if WIN:  # GUI-subsystem interpreter, like the shortcut uses
        exe = str(Path(PY).with_name("pythonw.exe"))
    code, log = L.run_session(
        [exe, "-c", "from PySide6.QtCore import qWarning; qWarning('qt says hi')"], tmp_path)
    assert "qt says hi" in _text(log)


@pytest.mark.skip(reason="not applicable: installed through conda, not Microsoft Store Python")
def test_store_python_log_folder():
    pass


@pytest.mark.skip(reason="not applicable: platformdirs is a declared dependency")
def test_fallback_folder_matches_platformdirs():
    pass


# ══ Linux / macOS dialogs (logic tested on any OS with the tools mocked) ══

@pytest.mark.real_reporter
def test_dialog_failure_never_raises(monkeypatch):
    for name in ("_ask_windows", "_ask_macos", "_ask_linux"):
        monkeypatch.setattr(L, name, lambda *a: (_ for _ in ()).throw(RuntimeError("no GUI")))
    L._show_failure_dialog("x", Path("."))


def test_linux_dialog_prefers_zenity(monkeypatch):
    import shutil
    calls = []
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/zenity" if n == "zenity" else None)
    monkeypatch.setattr(L.subprocess, "run",
                        lambda args, **k: calls.append(args) or subprocess.CompletedProcess(args, 0))
    assert L._ask_linux("crashed", ask=True) is True
    assert calls[0][0] == "zenity" and "--question" in calls[0]


def test_linux_dialog_falls_back_to_kdialog(monkeypatch):
    import shutil
    calls = []
    monkeypatch.setattr(shutil, "which", lambda n: "/usr/bin/kdialog" if n == "kdialog" else None)
    monkeypatch.setattr(L.subprocess, "run",
                        lambda args, **k: calls.append(args) or subprocess.CompletedProcess(args, 1))
    assert L._ask_linux("crashed", ask=True) is False
    assert calls[0][0] == "kdialog"


def test_macos_dialog_uses_osascript_and_quotes(monkeypatch):
    calls = []
    monkeypatch.setattr(L.subprocess, "run", lambda args, **k: calls.append(args) or
                        subprocess.CompletedProcess(args, 0, stdout="button returned:Open log folder"))
    assert L._ask_macos('path "C:\\x"', ask=True) is True
    assert calls[0][0] == "osascript"
    assert '\\"C:\\\\x\\"' in calls[0][2]


@pytest.mark.skip(reason="design: .desktop/Finder starts have a stderr, so no dialog; "
                         "the Diagnose tool covers those platforms")
def test_dialog_without_terminal_on_linux_macos():
    pass


@pytest.mark.skip(reason="not fixed by choice: tests compare 'signal N'; the code is in the log")
def test_signal_names():
    pass


@pytest.mark.skip(reason="not applicable: root-owned folders, Snap/Flatpak HOME, NFS homes")
def test_unusual_linux_homes():
    pass


def test_app_version_comes_from_version_py():
    from three_ps_lcca_gui.gui.version import VERSION
    assert L.app_version().startswith(VERSION)
