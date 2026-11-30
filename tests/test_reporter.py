"""reporter.py: the small window that opens when the app fails, and the
launcher hook that opens it only then."""
import sys
from pathlib import Path

import pytest

from three_ps_lcca_gui import launcher, reporter

PY = sys.executable


_count = iter(range(10**6))


def _session(tmp_path, code):
    exit_code, log = launcher.run_session([PY, "-X", "faulthandler", "-u", "-c", code], tmp_path)
    # two sessions in one second and one process share a name: keep each
    unique = log.with_name(f"session-t{next(_count):04d}.log")
    log.replace(unique)
    return exit_code, unique


# ── reading logs ─────────────────────────────────────────────────────────────

def test_parse_real_failed_log(tmp_path):
    _, log = _session(tmp_path, "print('hello'); raise RuntimeError('boom')")
    info = reporter.parse_log(reporter.read_log(log))
    assert info["status"] == "FAILED"
    assert info["header"]["session start"]
    assert info["footer"]["exit code"] == "1"
    assert "hello" in info["body"] and "boom" in info["body"]
    assert "session end" not in info["body"] and "app version" not in info["body"]


def test_log_without_footer_is_unknown(tmp_path):
    log = tmp_path / "session-1.log"
    log.write_text(launcher._header(["x"]) + "app output\n", encoding="utf-8")
    s = reporter.Session(log)
    assert s.status == "UNKNOWN"
    assert "app output" in s.info["body"]
    assert "launcher stopped" in s.result


def test_unreadable_bytes_do_not_break_reading(tmp_path):
    log = tmp_path / "session-1.log"
    log.write_bytes(b"\xff\xfe bad bytes\n")
    assert "bad bytes" in reporter.read_log(log)


def test_view_limit_keeps_end(tmp_path):
    log = tmp_path / "session-1.log"
    log.write_text("".join(f"line {i}\n" for i in range(10000)), encoding="utf-8")
    text = reporter.read_log(log, 1000)
    assert "line 9999" in text and "line 0\n" not in text and "not shown" in text


def test_last_error_takes_the_last_traceback_with_message():
    body = ("ok\nTraceback (most recent call last):\n  File \"a.py\"\nValueError: first\n"
            "more output\nTraceback (most recent call last):\n  File \"b.py\", line 2\n"
            "    x()\nKeyError: 'second'\nafter")
    err = reporter.last_error(body)
    assert err.startswith("Traceback") and err.endswith("KeyError: 'second'")
    assert "first" not in err


def test_last_error_without_traceback_is_tail():
    assert reporter.last_error("a\nb\nc") == "a\nb\nc"


def test_redact_home(monkeypatch):
    home = Path.home()
    text = f"path {home}{Path('/x').as_posix()} and {str(home).upper()}"
    out = reporter.redact(text)
    assert str(home) not in out
    if sys.platform == "win32":     # Windows paths are case-insensitive
        assert str(home).upper() not in out
    assert "~" in out


def test_find_sessions_newest_first(tmp_path):
    import os
    for i, name in enumerate(("session-a.log", "session-b.log", "session-c.log")):
        p = tmp_path / name
        p.write_text("x")
        os.utime(p, (1000 + i, 1000 + i))
    (tmp_path / "other.txt").write_text("x")
    assert [s.path.name for s in reporter.find_sessions(tmp_path)] == [
        "session-c.log", "session-b.log", "session-a.log"]


# ── reporting ────────────────────────────────────────────────────────────────

def test_details_have_no_home_folder(tmp_path):
    _, log = _session(tmp_path, f"raise RuntimeError({str(Path.home())!r})")
    details = reporter.Session(log).details()
    assert "RuntimeError" in details and str(Path.home()) not in details


def test_report_text(tmp_path):
    _, bad = _session(tmp_path, f"print({str(Path.home())!r}); raise RuntimeError('boom')")
    _, other = _session(tmp_path, "raise ValueError('older')")
    text = reporter.report_text(reporter.Session(bad), [reporter.Session(other)])
    assert "3psLCCA problem report" in text and "python        :" in text
    assert f"Log: {bad.name}" in text and f"Log: {other.name}" in text
    assert "boom" in text and "older" in text
    assert str(Path.home()) not in text


# ── window ───────────────────────────────────────────────────────────────────

@pytest.fixture
def tk_root():
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError:
        pytest.skip("no display")
    root.withdraw()
    yield root
    root.destroy()


def test_window_selects_given_session(tk_root, tmp_path):
    _, bad = _session(tmp_path, "raise RuntimeError('boom')")
    _, ok = _session(tmp_path, "pass")
    w = reporter.ReporterWindow(tk_root, tmp_path, bad)
    tk_root.update()
    assert w.selected().path == bad
    assert "closed because of a problem" in w.headline.cget("text")
    assert "exited with code 1" in w.fact.cget("text")
    assert "boom" in w.text.get("1.0", "end")


def test_window_buttons(tk_root, tmp_path, monkeypatch):
    _, bad = _session(tmp_path, "raise RuntimeError('boom')")
    shown = []
    monkeypatch.setattr(reporter, "show_in_folder", lambda p: shown.append(p) or True)
    w = reporter.ReporterWindow(tk_root, tmp_path, bad)
    path = w.save_report(tmp_path / "report.txt")
    assert "boom" in path.read_text(encoding="utf-8") and shown == [path]
    assert reporter.SUPPORT_EMAIL in w.status.cget("text")
    w.copy_address()
    assert tk_root.clipboard_get() == reporter.SUPPORT_EMAIL
    w.copy_details()
    assert "boom" in tk_root.clipboard_get()


def test_window_with_no_logs(tk_root, tmp_path):
    w = reporter.ReporterWindow(tk_root, tmp_path)
    assert w.selected() is None
    assert "No problems recorded" in w.headline.cget("text")


# ── launcher opens it only when a session fails ─────────────────────────────

def _spy(monkeypatch, reporter_ok=True):
    calls = {"reporter": [], "dialog": []}
    monkeypatch.setattr(launcher, "_open_reporter",
                        lambda p, *a, **k: calls["reporter"].append(p) or reporter_ok)
    monkeypatch.setattr(launcher, "_show_failure_dialog",
                        lambda t, f: calls["dialog"].append(t))
    return calls


@pytest.mark.parametrize("console", [True, False])
def test_failed_session_opens_reporter_on_its_log(tmp_path, monkeypatch, console):
    calls = _spy(monkeypatch)
    if not console:
        monkeypatch.setattr(launcher.sys, "stderr", None)
    code, log = _session(tmp_path, "raise RuntimeError('boom')")
    launcher.report(code, log)
    assert calls["reporter"] == [log] and calls["dialog"] == []


@pytest.mark.parametrize("code_src", ["pass", "import traceback\ntry:\n 1/0\nexcept "
                                              "Exception:\n traceback.print_exc()"])
def test_clean_close_does_not_open_reporter(tmp_path, monkeypatch, code_src):
    calls = _spy(monkeypatch)
    monkeypatch.setattr(launcher.sys, "stderr", None)
    code, log = _session(tmp_path, code_src)
    launcher.report(code, log)
    assert calls == {"reporter": [], "dialog": []}


def test_windows_shutdown_does_not_open_reporter(tmp_path, monkeypatch):
    calls = _spy(monkeypatch)
    monkeypatch.setattr(launcher.sys, "stderr", None)
    log = tmp_path / "x.log"
    log.write_text("")
    launcher.report(launcher.STATUS_CONTROL_C_EXIT, log)
    assert calls == {"reporter": [], "dialog": []}


def test_reporter_failure_falls_back_to_dialog_without_console(tmp_path, monkeypatch):
    calls = _spy(monkeypatch, reporter_ok=False)
    monkeypatch.setattr(launcher.sys, "stderr", None)
    code, log = _session(tmp_path, "raise RuntimeError('boom')")
    launcher.report(code, log)
    assert calls["reporter"] == [log] and len(calls["dialog"]) == 1


@pytest.mark.real_reporter
def test_open_reporter_fails_for_a_missing_module(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "REPORTER_MODULE", "no_such_module_xyz")
    assert launcher._open_reporter(tmp_path / "s.log") is False


def test_reporter_is_stdlib_only():
    import ast
    tree = ast.parse(Path(reporter.__file__).read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import)
            for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree)
             if isinstance(n, ast.ImportFrom) and n.module}
    assert not mods & {"PySide6", "PyQt5", "PyQt6", "numpy", "pandas"}
