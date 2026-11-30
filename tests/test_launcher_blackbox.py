"""Black-box tests for three_ps_lcca_gui.launcher, written from the spec only.

Every child is a tiny ``python -c`` command; every session is run in a
worker thread with a timeout so a hanging launcher fails instead of
blocking the test run.
"""

import datetime as _dt
import os
import re
import sys
import threading
from pathlib import Path

import platformdirs
import pytest

from three_ps_lcca_gui import launcher as L

PY = sys.executable
RULE = "=" * 72
TIMEOUT = 60

HEADER_LABELS = [
    "session start : ",
    "app version   : ",
    "os            : ",
    "python        : ",
    "install path  : ",
    "command       : ",
]
FOOTER_LABELS = [
    "session end   : ",
    "duration      : ",
    "exit code     : ",
    "result        : ",
]


# ── helpers ───────────────────────────────────────────────────────────────

def _in_thread(fn, *args, timeout=TIMEOUT):
    box = {}

    def work():
        try:
            box["value"] = fn(*args)
        except BaseException as exc:  # noqa: BLE001 - re-raised below
            box["error"] = exc

    t = threading.Thread(target=work, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        pytest.fail(f"{getattr(fn, '__name__', fn)} did not finish within {timeout} s")
    if "error" in box:
        raise box["error"]
    return box["value"]


def session(code_or_cmd, folder, timeout=TIMEOUT):
    cmd = [PY, "-c", code_or_cmd] if isinstance(code_or_cmd, str) else code_or_cmd
    code, path = _in_thread(L.run_session, cmd, Path(folder), timeout=timeout)
    return code, Path(path)


def text(path):
    return Path(path).read_bytes().decode("utf-8", errors="replace")


def lines(path):
    return text(path).splitlines()


def call_main(argv, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["three_ps_lcca_gui.launcher", *argv])

    def run():
        try:
            return L.main()
        except SystemExit as exc:
            c = exc.code
            return 0 if c is None else c

    return _in_thread(run)


def session_logs(folder):
    return sorted(p.name for p in Path(folder).glob("session-*.log"))


# ── log file name, header, footer ─────────────────────────────────────────

def test_log_file_name_and_location(tmp_path):
    code, path = session("print('hi')", tmp_path)
    assert code == 0
    assert path.parent == tmp_path
    assert path.is_file()
    assert re.fullmatch(rf"session-\d{{8}}-\d{{6}}-{os.getpid()}\.log", path.name), path.name
    stamp = path.name.split("-")[1] + path.name.split("-")[2]
    _dt.datetime.strptime(stamp, "%Y%m%d%H%M%S")  # a real date/time


def test_header_and_footer_fields_in_order(tmp_path):
    code, path = session("print('BODY-LINE')", tmp_path)
    assert code == 0
    ls = lines(path)

    rules = [i for i, ln in enumerate(ls) if ln == RULE]
    assert len(rules) >= 4, f"expected header and footer rules, got {rules}"
    h0, h1, f0, f1 = rules[0], rules[1], rules[-2], rules[-1]

    header = ls[h0 + 1:h1]
    footer = ls[f0 + 1:f1]
    body = ls[h1 + 1:f0]

    # every header label appears, in the given order
    pos = [next(i for i, ln in enumerate(header) if ln.startswith(lab)) for lab in HEADER_LABELS]
    assert pos == sorted(pos), header
    pos = [next(i for i, ln in enumerate(footer) if ln.startswith(lab)) for lab in FOOTER_LABELS]
    assert pos == sorted(pos), footer

    assert any("BODY-LINE" in ln for ln in body)
    assert not any("BODY-LINE" in ln for ln in footer)
    # in the header it may appear only as part of the command line
    assert all(ln.startswith("command       : ") for ln in header if "BODY-LINE" in ln)

    def val(block, lab):
        return next(ln for ln in block if ln.startswith(lab))[len(lab):]

    start = _dt.datetime.fromisoformat(val(header, "session start : ").strip())
    end = _dt.datetime.fromisoformat(val(footer, "session end   : ").strip())
    assert end >= start
    assert val(header, "app version   : ").strip()
    assert val(header, "os            : ").strip()
    assert val(header, "python        : ").strip()
    assert val(header, "install path  : ").strip()
    cmdline = val(header, "command       : ")
    assert "BODY-LINE" in cmdline and "-c" in cmdline
    assert re.fullmatch(r"\d+(\.\d+)? s", val(footer, "duration      : ").strip())
    assert val(footer, "exit code     : ").strip() == "0"
    assert val(footer, "result        : ").strip() == "closed normally"


@pytest.mark.parametrize("rc", [0, 1, 2, 42])
def test_exit_code_passthrough(tmp_path, rc):
    code, path = session(f"import sys; print('x'); sys.exit({rc})", tmp_path)
    assert code == rc
    t = text(path)
    assert f"exit code     : {rc}" in t
    assert f"result        : {L.describe_exit(rc)}" in t


# ── child output ──────────────────────────────────────────────────────────

def test_stdout_and_stderr_both_captured_in_order(tmp_path):
    child = (
        "import sys, time\n"
        "for i in range(6):\n"
        "    s = sys.stdout if i % 2 == 0 else sys.stderr\n"
        "    s.write(f'MARK-{i}-' + ('out' if i % 2 == 0 else 'err') + '\\n'); s.flush()\n"
        "    time.sleep(0.05)\n"
    )
    code, path = session(child, tmp_path)
    assert code == 0
    t = text(path)
    idx = [t.find(f"MARK-{i}-") for i in range(6)]
    assert all(i >= 0 for i in idx), t
    assert idx == sorted(idx), "stdout/stderr interleaving not preserved"


def test_output_before_os_exit_is_present(tmp_path):
    child = "import os, sys; print('LAST-WORDS'); sys.stderr.write('ERR-WORDS\\n'); os._exit(42)"
    code, path = session(child, tmp_path)
    assert code == 42
    t = text(path)
    assert "LAST-WORDS" in t and "ERR-WORDS" in t


def test_output_before_abort_is_present(tmp_path):
    # no explicit flush: the child is unbuffered via PYTHONUNBUFFERED
    child = "import os; print('BEFORE-ABORT'); os.abort()"
    code, path = session(child, tmp_path)
    assert code != 0
    t = text(path)
    assert "BEFORE-ABORT" in t
    assert f"result        : {L.describe_exit(code)}" in t
    if sys.platform == "win32":
        # MSVC abort() exits with 3, or fails fast with 0xC0000409
        # (STATUS_STACK_BUFFER_OVERRUN), which CPython 3.13 does.
        assert code in (3, 0xC0000409), hex(code)
        assert ("crashed (aborted)" in t) if code == 3 else ("crashed (code 0xC0000409)" in t)
    else:
        assert code < 0
        assert "crashed (signal" in t


def test_child_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("BLACKBOX_INHERITED", "yes-inherited")
    monkeypatch.setenv("PYTHONIOENCODING", "latin-1")  # must be overridden
    child = (
        "import os\n"
        "for k in ('PYTHONUNBUFFERED','PYTHONIOENCODING','THREEPSLCCA_SESSION_LOG','BLACKBOX_INHERITED'):\n"
        "    print(f'ENV<{k}>=<{os.environ.get(k)}>')\n"
    )
    code, path = session(child, tmp_path)
    assert code == 0
    t = text(path)

    def env(k):
        m = re.search(rf"ENV<{k}>=<(.*?)>", t)
        assert m, f"{k} not printed\n{t}"
        return m.group(1)

    assert L.SESSION_ENV == "THREEPSLCCA_SESSION_LOG"
    assert env("PYTHONUNBUFFERED") == "1"
    assert env("PYTHONIOENCODING").lower().replace("-", "") == "utf8"
    assert env("BLACKBOX_INHERITED") == "yes-inherited"
    log_env = env("THREEPSLCCA_SESSION_LOG")
    assert log_env != "None"
    assert os.path.samefile(log_env, path)


def test_launcher_does_not_change_own_environment(tmp_path):
    before = os.environ.get("THREEPSLCCA_SESSION_LOG")
    session("pass", tmp_path)
    assert os.environ.get("THREEPSLCCA_SESSION_LOG") == before


def test_child_stdin_is_not_interactive(tmp_path):
    child = (
        "import sys\n"
        "data = sys.stdin.read() if sys.stdin is not None else None\n"
        "print('STDIN=' + repr(data))\n"
    )
    code, path = session(child, tmp_path, timeout=30)
    assert code == 0
    t = text(path)
    assert "STDIN=''" in t or "STDIN=None" in t, t


def test_missing_executable(tmp_path):
    missing = tmp_path / "does-not-exist" / "nope.exe"
    code, path = session([str(missing), "--flag"], tmp_path)
    assert code == 1
    assert path.is_file()
    assert "Could not start the app" in text(path)


def test_non_ascii_output(tmp_path):
    child = "print('héllo ✓ 日本語 ünïcødé')\nimport sys; sys.stderr.write('stderr ✓ ß\\n')"
    code, path = session(child, tmp_path)
    assert code == 0
    t = path.read_bytes().decode("utf-8")  # strict: all valid text
    assert "héllo ✓ 日本語 ünïcødé" in t
    assert "stderr ✓ ß" in t


def test_invalid_utf8_bytes_do_not_break_logging(tmp_path):
    child = (
        "import sys\n"
        "sys.stdout.buffer.write(b'BAD-START \\xff\\xfe\\x80 bad \\xc3 BAD-END\\n'); sys.stdout.flush()\n"
        "print('AFTER-BAD ✓')\n"
        "sys.exit(2)\n"
    )
    code, path = session(child, tmp_path)
    assert code == 2
    t = text(path)
    assert "BAD-START" in t and "BAD-END" in t
    assert "AFTER-BAD ✓" in t
    assert "exit code     : 2" in t


@pytest.mark.xfail(strict=False, reason=(
    "Ambiguity: spec says the log is UTF-8; if raw invalid bytes from the "
    "child are copied through, the file is not strictly valid UTF-8."))
def test_log_is_strict_utf8_even_with_invalid_child_bytes(tmp_path):
    child = "import sys; sys.stdout.buffer.write(b'x \\xff\\x80 y\\n')"
    _, path = session(child, tmp_path)
    path.read_bytes().decode("utf-8")


# ── size cap ──────────────────────────────────────────────────────────────

def test_large_log_is_capped_keeping_head_tail_header_footer(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MAX_LOG_BYTES", 200_000)
    monkeypatch.setattr(L, "_HEAD_BYTES", 20_000)
    child = (
        "import sys\n"
        "w = sys.stdout.write\n"
        "for i in range(40000): w(f'LINE {i:06d} ' + 'x'*20 + '\\n')\n"  # ~1.3 MB
        "w('THE-VERY-END\\n')\n"
    )
    code, path = session(child, tmp_path)
    assert code == 0
    size = path.stat().st_size
    assert size <= 200_000 + 8_192, size
    assert size >= 150_000, size
    t = text(path)
    assert "bytes removed" in t
    assert t.startswith(RULE)
    for lab in HEADER_LABELS + FOOTER_LABELS:
        assert lab in t, lab
    assert "LINE 000000" in t
    assert "LINE 039999" in t and "THE-VERY-END" in t
    assert "LINE 020000" not in t  # middle removed
    head, _, tail = t.partition("bytes removed")
    assert "session start" in head and "session end" in tail
    assert tail.rstrip().endswith(RULE)


def test_small_log_is_not_capped(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "MAX_LOG_BYTES", 200_000)
    monkeypatch.setattr(L, "_HEAD_BYTES", 20_000)
    code, path = session("print('small')", tmp_path)
    assert "bytes removed" not in text(path)


def test_default_limits():
    assert L.KEEP_SESSIONS == 5
    assert L.MAX_LOG_BYTES == 20 * 1024 * 1024
    assert L._HEAD_BYTES == 2 * 1024 * 1024


# ── pruning ───────────────────────────────────────────────────────────────

def _fake_sessions(folder, n):
    names = [f"session-2000{1 + i // 28:02d}{1 + i % 28:02d}-000000-1.log" for i in range(n)]
    for nm in names:
        (folder / nm).write_text("old", encoding="utf-8")
    return sorted(names)


def _others(folder):
    others = ["notes.txt", "app.log", "session-x.txt", "crash.dmp"]
    for nm in others:
        (folder / nm).write_text("keep me", encoding="utf-8")
    return others


def test_prune_keeps_exactly_newest_n(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "KEEP_SESSIONS", 5)
    old = _fake_sessions(tmp_path, 25)
    others = _others(tmp_path)
    _, path = session("pass", tmp_path)
    kept = session_logs(tmp_path)
    assert kept == sorted(old[-4:] + [path.name])
    for nm in others:
        assert (tmp_path / nm).read_text(encoding="utf-8") == "keep me"


def test_prune_default_keep_five(tmp_path):
    _fake_sessions(tmp_path, 30)
    _, path = session("pass", tmp_path)
    kept = session_logs(tmp_path)
    assert len(kept) == 5 and path.name in kept


def test_prune_keep_one_keeps_only_current(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "KEEP_SESSIONS", 1)
    _fake_sessions(tmp_path, 3)
    _others(tmp_path)
    _, path = session("pass", tmp_path)
    assert session_logs(tmp_path) == [path.name]
    assert (tmp_path / "notes.txt").exists()


def test_prune_keep_more_than_present_deletes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "KEEP_SESSIONS", 100)
    old = _fake_sessions(tmp_path, 3)
    _, path = session("pass", tmp_path)
    assert session_logs(tmp_path) == sorted(old + [path.name])


@pytest.mark.parametrize("n_old", range(8))
def test_prune_fewer_logs_than_keep(tmp_path, n_old):
    # 3 old logs and keep=5 used to delete 2 of them (a negative slice end)
    old = []
    for i in range(n_old):
        p = tmp_path / f"session-old-{i}.log"
        p.write_text("old", encoding="utf-8")
        os.utime(p, (1000 + i, 1000 + i))
        old.append(p.name)
    current = tmp_path / "session-current.log"
    current.write_text("now", encoding="utf-8")
    L._prune(tmp_path, keep=5, current=current)
    assert session_logs(tmp_path) == sorted(old[-4:] + [current.name])


def test_prune_keep_zero_does_not_crash(tmp_path, monkeypatch):
    # Ambiguous: KEEP_SESSIONS=0 may legitimately delete even this session's log.
    monkeypatch.setattr(L, "KEEP_SESSIONS", 0)
    _fake_sessions(tmp_path, 3)
    code, _ = session("import sys; sys.exit(2)", tmp_path)
    assert code == 2
    assert len(session_logs(tmp_path)) <= 1


def test_prune_skips_undeletable_entries(tmp_path, monkeypatch):
    monkeypatch.setattr(L, "KEEP_SESSIONS", 1)
    old = _fake_sessions(tmp_path, 4)
    # a directory matching the pattern cannot be removed with a file delete
    blocker_dir = tmp_path / "session-19990101-000000-1.log"
    blocker_dir.mkdir()
    (blocker_dir / "inner.txt").write_text("x", encoding="utf-8")
    held = None
    if sys.platform == "win32":
        # an open handle blocks deletion on Windows
        held = open(tmp_path / old[0], "rb")
    try:
        code, path = session("pass", tmp_path)
    finally:
        if held:
            held.close()
    assert code == 0
    assert path.exists()
    assert blocker_dir.is_dir()
    for nm in old[1:]:
        assert not (tmp_path / nm).exists(), nm
    if sys.platform == "win32":
        assert (tmp_path / old[0]).exists()


# ── same-second sessions ──────────────────────────────────────────────────

@pytest.mark.xfail(strict=True, reason=(
    "Spec finding: the log name is session-YYYYmmdd-HHMMSS-<launcher pid>.log, "
    "so two run_session calls from one process in the same second get the "
    "same name and the second overwrites the first. Real launches are "
    "separate processes (different pid), so this only bites in-process reuse."))
def test_two_sessions_in_same_second_do_not_overwrite(tmp_path):
    """Two run_session calls from the same process, started together."""
    barrier = threading.Barrier(2)
    results = {}

    def one(tag):
        barrier.wait()
        results[tag] = L.run_session([PY, "-c", f"print('TOKEN-{tag}')"], tmp_path)

    threads = [threading.Thread(target=one, args=(t,), daemon=True) for t in ("A", "B")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(TIMEOUT)
        assert not t.is_alive()
    (ca, pa), (cb, pb) = results["A"], results["B"]
    assert ca == cb == 0
    assert Path(pa) != Path(pb), f"both sessions wrote to {pa}"
    assert "TOKEN-A" in text(pa) and "TOKEN-B" not in text(pa)
    assert "TOKEN-B" in text(pb) and "TOKEN-A" not in text(pb)


@pytest.mark.xfail(strict=True, reason=(
    "Spec finding: the log name is session-YYYYmmdd-HHMMSS-<launcher pid>.log, "
    "so two run_session calls from one process in the same second get the "
    "same name and the second overwrites the first. Real launches are "
    "separate processes (different pid), so this only bites in-process reuse."))
def test_sequential_sessions_same_second_do_not_overwrite(tmp_path):
    for _attempt in range(5):
        for p in tmp_path.glob("*"):
            p.unlink()
        _, pa = session("print('TOKEN-1')", tmp_path)
        _, pb = session("print('TOKEN-2')", tmp_path)
        if pa.name.split("-")[1:3] == pb.name.split("-")[1:3] or pa == pb:
            break
    else:
        pytest.skip("could not get two sessions within one second")
    assert pa != pb, f"second session overwrote {pa.name}"
    assert "TOKEN-1" in text(pa)
    assert "TOKEN-2" in text(pb)


# ── describe_exit ─────────────────────────────────────────────────────────

@pytest.mark.parametrize("code, expected", [
    (0, "closed normally"),
    (1, "exited with code 1"),
    (2, "exited with code 2"),
    (42, "exited with code 42"),
    (255, "exited with code 255"),
    (0xFFFF, "exited with code 65535"),
    (-1, "crashed (signal 1)"),
    (-6, "crashed (signal 6)"),
    (-11, "crashed (signal 11)"),
    (0x10000, "crashed (code 0x00010000)"),
    (0xC0000005, "crashed (code 0xC0000005)"),
    (0xC0000409, "crashed (code 0xC0000409)"),
    (0xC000013A, "stopped (console closed or Windows shut down)"),
    (0xFFFFFFFF, "crashed (code 0xFFFFFFFF)"),
])
def test_describe_exit(code, expected):
    assert L.describe_exit(code) == expected


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only meaning of 3")
def test_describe_exit_3_on_windows():
    assert L.describe_exit(3) == "crashed (aborted)"


@pytest.mark.skipif(sys.platform == "win32", reason="non-Windows meaning of 3")
def test_describe_exit_3_elsewhere():
    assert L.describe_exit(3) == "exited with code 3"


def test_describe_exit_hex_is_uppercase_8_digits():
    s = L.describe_exit(0xDEADBEEF)
    assert re.fullmatch(r"crashed \(code 0x[0-9A-F]{8}\)", s), s


# ── app_command / log_dir ─────────────────────────────────────────────────

def test_app_command_shape():
    assert L.app_command([]) == [PY, "-X", "faulthandler", "-u", "-m",
                                 "three_ps_lcca_gui.gui.main"]


def test_app_command_args_passthrough():
    args = ["--open", "C:\\some path\\file name.3psLCCA", "ü", ""]
    cmd = L.app_command(args)
    assert cmd[:6] == L.app_command([])
    assert cmd[6:] == args


def test_log_dir():
    d = L.log_dir()
    assert isinstance(d, Path)
    assert d.is_dir()
    assert d == Path(platformdirs.user_log_dir("ThreepsLCCA", "threepslcca"))


# ── main() ────────────────────────────────────────────────────────────────

def _tiny_app(marker):
    def app_command(args):
        return [PY, "-c",
                "import sys, pathlib\n"
                f"pathlib.Path({str(marker)!r}).write_text(repr(sys.argv[1:]), encoding='utf-8')\n"
                "print('TINY-APP', sys.argv[1:])\n"
                "sys.exit(7)\n",
                *args]
    return app_command


def test_main_runs_app_logs_and_returns_exit_code(tmp_path, monkeypatch):
    logs = tmp_path / "logs"
    logs.mkdir()
    marker = tmp_path / "ran.txt"
    monkeypatch.setattr(L, "log_dir", lambda: logs)
    monkeypatch.setattr(L, "app_command", _tiny_app(marker))
    rc = call_main(["--alpha", "two words"], monkeypatch)
    assert rc == 7
    assert marker.read_text(encoding="utf-8") == repr(["--alpha", "two words"])
    found = list(logs.glob("session-*.log"))
    assert len(found) == 1
    t = text(found[0])
    assert "TINY-APP" in t and "exit code     : 7" in t


def test_main_without_log_dir_still_runs_app(tmp_path, monkeypatch):
    marker = tmp_path / "ran.txt"

    def broken():
        raise OSError("no log folder for you")

    monkeypatch.setattr(L, "log_dir", broken)
    monkeypatch.setattr(L, "app_command", _tiny_app(marker))
    rc = call_main(["--beta"], monkeypatch)
    assert rc == 7
    assert marker.read_text(encoding="utf-8") == repr(["--beta"])
    assert not list(tmp_path.rglob("session-*.log"))
