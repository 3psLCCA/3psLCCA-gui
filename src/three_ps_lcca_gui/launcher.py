"""
launcher.py

Starts the app in a child process and saves everything it prints (print,
logging, tracebacks, Qt messages, faulthandler dumps of native crashes) to
one log file per session. The launcher itself stays alive while the app
runs, so it also records how the session ended, even when the app is killed
by a crash in Qt, sqlite or another native library.

Standard library and platformdirs only (no Qt or the app's other
dependencies): this must keep working when those are broken. The launcher must never
stop the app from starting: if the log cannot be written, the app still runs.

    python -m three_ps_lcca_gui.launcher [app args...]
"""

import ctypes
import datetime
import os
import platform
import queue
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
from importlib import metadata
from pathlib import Path

import platformdirs

if os.name == "nt":
    from ctypes import wintypes

from three_ps_lcca_gui.gui.version import APP_AUTHOR, APP_NAME, VERSION
from three_ps_lcca_gui.gui.components.utils.system_open import open_path

APP_MODULE = "three_ps_lcca_gui.gui.main"
REPORTER_MODULE = "three_ps_lcca_gui.reporter"
KEEP_SESSIONS = 5                   # newest session logs kept
MAX_LOG_BYTES = 20 * 1024 * 1024    # a longer log keeps its head and tail
_HEAD_BYTES = 2 * 1024 * 1024
SESSION_ENV = "THREEPSLCCA_SESSION_LOG"  # tells the app where its log is
ERROR_PREFIX = "[app error #"  # both markers start with it
ERROR_MARK = "[app error #{}]"  # gui/error_handler.py writes it before each error; reporter --error N finds it
ERROR_END = "[app error #{} end]"  # ... and this after it
REPORTER_READY_SECONDS = 60         # longest wait for the reporter window

# Windows status when the console window is closed or the user signs out or
# shuts down: the app was stopped from outside, it did not crash.
STATUS_CONTROL_C_EXIT = 0xC000013A

# Set when the computer is shutting down, the user is signing out, the
# console window is being closed, or (Linux/macOS) the launcher was told to
# stop. The app ending then is not a crash, and no window may open.
_ENDING = threading.Event()


def log_dir() -> Path:
    """Per-user log folder:
    Windows  %LOCALAPPDATA%\\threepslcca\\ThreepsLCCA\\Logs
    Linux    ~/.local/state/ThreepsLCCA/log
    macOS    ~/Library/Logs/ThreepsLCCA
    """
    path = Path(platformdirs.user_log_dir(APP_NAME, APP_AUTHOR))
    path.mkdir(parents=True, exist_ok=True)
    return path


def app_version() -> str:
    """The version the app shows (gui/version.py), with the installed
    package version when there is one."""
    try:
        return f"{VERSION} (package {metadata.version('three_ps_lcca_gui')})"
    except Exception:
        return VERSION


# ── How a session ended ──────────────────────────────────────────────────────

def describe_exit(code: int | None) -> str:
    if code is None or (code != 0 and _ENDING.is_set()):
        if os.name == "nt":
            return "stopped (Windows shut down or the user signed out)"
        return "stopped (the system asked it to close)"
    if code == 0:
        return "closed normally"
    if code < 0:
        return f"crashed (signal {-code})"
    if code == STATUS_CONTROL_C_EXIT:
        return "stopped (console closed or Windows shut down)"
    if code > 0xFFFF:  # Windows NTSTATUS, e.g. 0xC0000005 access violation
        return f"crashed (code 0x{code & 0xFFFFFFFF:08X})"
    if code == 3 and os.name == "nt":  # abort(), e.g. a Qt fatal error
        return "crashed (aborted)"
    return f"exited with code {code}"


def session_ok(code: int | None) -> bool:
    """True when the app closed by itself (exit code 0). Anything else (a
    Python exception, a native crash, being killed) is a failed session."""
    return code == 0


def session_status(code: int | None) -> str:
    if session_ok(code):
        return "OK"
    if code is None or code == STATUS_CONTROL_C_EXIT or _ENDING.is_set():
        return "STOPPED"
    return "FAILED"


TRACEBACK = "Traceback (most recent call last):"
_CHAINED = ("During handling of the above exception",
            "The above exception was the direct cause")
# faulthandler's dump of a native crash
_FATAL = ("Fatal Python error", "Windows fatal exception")


_WIN_EXCEPTION = "Windows fatal exception"


def count_errors(log_path: Path, code: int | None = None) -> int:
    """Python tracebacks, native crash dumps and errors marked by
    gui/error_handler.py ("[app error #N]", with or without a traceback)
    in the log, including ones the app survived. A chained exception counts once; read line by line,
    so a huge log does not have to fit in memory.

    With *code* 0 (the app closed by itself), "Windows fatal exception"
    dumps are not counted: on Windows, faulthandler prints one for every
    error exception raised, also ones Windows or Qt catch and handle (COM's
    0x8001010d while a window is shown), and a real one would have ended
    the app with another code."""
    handled = code is not None and session_ok(code)
    count, previous, marked = 0, "", False   # marked: between "[app error #N]" and its end
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if not line.strip():
                    continue
                at = line.find(ERROR_PREFIX)
                if at != -1:
                    # gui/error_handler.py: counted once here, not by its traceback;
                    # found anywhere in the line, in case another thread's text
                    # landed in front of it
                    marked = not line.endswith(" end]")
                    count += marked
                elif line == TRACEBACK and not previous.startswith(_CHAINED):
                    count += not marked
                elif line.startswith(_FATAL):
                    if not (handled and line.startswith(_WIN_EXCEPTION)):
                        count += 1
                previous = line
    except (OSError, MemoryError):
        pass
    return count


# ── The same problem is asked about once ─────────────────────────────────────

ANSWERED_FILE = "answered-problems.txt"   # in the log folder, one key per line
KEEP_ANSWERED = 100
_ADDRESS = re.compile(r"0x[0-9a-fA-F]{6,}")   # thread ids, addresses: differ per run


def _last_error_lines(log_path: Path) -> list:
    """The lines of the last Python traceback or faulthandler dump in the
    log (a dump's thread ids and addresses blanked), or []."""
    block, in_block = [], False
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.rstrip("\r\n")
                if line == TRACEBACK or line.startswith(_FATAL):
                    block, in_block = [line], True
                elif in_block and (line.startswith((" ", "\t", "Current thread", "Thread 0x",
                                                    "Stack (most recent"))
                                   or not line.strip()):
                    block.append(line)
                elif in_block:
                    if block[0] == TRACEBACK:
                        block.append(line)      # the "SomeError: message" line
                    in_block = False
    except (OSError, MemoryError):
        return []
    return [_ADDRESS.sub("0x?", l) for l in block if l.strip()]


def problem_key(log_path: Path, fields: dict | None = None) -> str:
    """What a session's problem was, so the same problem is recognised in
    the next session's log: the app version, how it ended and its last
    error. A new version asks again."""
    import hashlib
    fields = fields if fields is not None else footer_fields(log_path)
    version = ""
    try:
        with open(log_path, encoding="utf-8", errors="replace") as f:
            for _ in range(20):
                line = f.readline()
                if line.startswith("app version"):
                    version = line.partition(" : ")[2].strip()
                    break
    except OSError:
        pass
    parts = [version, fields.get("status", ""), fields.get("result", "")]
    text = "\n".join(parts + _last_error_lines(log_path))
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


def _answered(folder: Path) -> list:
    try:
        return (folder / ANSWERED_FILE).read_text(encoding="utf-8").split()
    except (OSError, ValueError):
        return []


def _remember_answered(log_path: Path):
    """The user answered the question about this session's problem (report
    it or just launch the app): do not ask about the same problem again."""
    try:
        folder = log_path.parent
        keys = [k for k in _answered(folder) if k]
        key = problem_key(log_path)
        if key in keys:
            return
        keys = (keys + [key])[-KEEP_ANSWERED:]
        (folder / ANSWERED_FILE).write_text("\n".join(keys) + "\n", encoding="utf-8")
    except Exception:
        pass


def summary(code: int, errors: int, log_path: Path) -> str:
    if session_ok(code):
        if errors:
            return (f"3PS LCCA closed normally, but {errors} error(s) were logged.\n"
                    f"Log: {log_path}")
        return f"3PS LCCA closed normally.\nLog: {log_path}"
    return (f"3PS LCCA {describe_exit(code)}.\n"
            f"A log of this session was saved:\n{log_path}")


# ── Log file ─────────────────────────────────────────────────────────────────

RULE = "=" * 72


def _header(cmd) -> str:
    lines = [
        f"session start : {datetime.datetime.now().isoformat(timespec='seconds')}",
        f"app version   : {app_version()}",
        f"os            : {platform.platform()}",
        f"python        : {sys.version.split()[0]} ({sys.executable})",
        f"install path  : {sys.prefix}",
        f"command       : {subprocess.list2cmdline([str(c) for c in cmd])}",
    ]
    return RULE + "\n" + "\n".join(lines) + "\n" + RULE + "\n"


def _footer(code: int | None, seconds: float, errors: int = 0) -> str:
    return (
        "\n" + RULE + "\n"
        f"session end   : {datetime.datetime.now().isoformat(timespec='seconds')}\n"
        f"duration      : {seconds:.0f} s\n"
        f"exit code     : {'-' if code is None else code}\n"
        f"result        : {describe_exit(code)}\n"
        f"status        : {session_status(code)}\n"
        f"errors logged : {errors}\n"
        + RULE + "\n"
    )


def _open_append(path: Path):
    """The log opened for appending. On Windows the handle may only append,
    so every write lands at the end of the file, even from processes the app
    starts that share it (a plain handle writes at a shared position, and
    one process's output can overwrite another's). The file stays
    undeletable while open, so another instance cannot prune it."""
    if os.name != "nt":
        return open(path, "ab")
    try:
        import msvcrt           # Windows only
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.HANDLE]
        k32.CreateFileW.restype = wintypes.HANDLE
        FILE_APPEND_DATA, SYNCHRONIZE = 0x0004, 0x00100000
        FILE_SHARE_READ_WRITE, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL = 0x3, 4, 0x80
        handle = k32.CreateFileW(str(path), FILE_APPEND_DATA | SYNCHRONIZE,
                                 FILE_SHARE_READ_WRITE, None, OPEN_ALWAYS,
                                 FILE_ATTRIBUTE_NORMAL, None)
        if handle in (None, wintypes.HANDLE(-1).value):
            raise OSError(ctypes.get_last_error(), "CreateFileW failed", str(path))
        fd = msvcrt.open_osfhandle(handle, os.O_WRONLY | os.O_APPEND)
        return open(fd, "ab")
    except (ImportError, AttributeError, ValueError):
        return open(path, "ab")


def _footer_errors(log_path: Path):
    """The 'errors logged' number from the footer, or None."""
    try:
        with open(log_path, "rb") as f:
            f.seek(max(0, log_path.stat().st_size - 4096))
            tail = f.read().decode("utf-8", "replace")
        for line in reversed(tail.splitlines()):
            if line.startswith("errors logged :"):
                return int(line.split(":", 1)[1])
    except (OSError, ValueError):
        pass
    return None


def _cap_size(path: Path):
    """Keep the head and the tail of a log longer than MAX_LOG_BYTES.
    Written to a temporary file first, so a failure leaves the log intact.
    Both cuts are made at line ends, so no UTF-8 character is split."""
    size = path.stat().st_size
    if size <= MAX_LOG_BYTES:
        return
    with open(path, "rb") as f:
        head = f.read(_HEAD_BYTES)
        f.seek(size - (MAX_LOG_BYTES - _HEAD_BYTES))
        tail = f.read()
    nl = head.rfind(b"\n")
    if nl != -1:
        head = head[:nl + 1]
    nl = tail.find(b"\n")
    if nl != -1:
        tail = tail[nl + 1:]
    cut = size - len(head) - len(tail)
    tmp = path.with_suffix(".tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(head)
            f.write(f"\n[... {cut} bytes removed: log too long ...]\n\n".encode())
            f.write(tail)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def _prune(folder: Path, keep: int | None = None, current: Path | None = None):
    """Delete all but the newest *keep* session logs, oldest first by
    modification time. The *current* session's log is never deleted and
    counts as one of the kept logs. Files that cannot be deleted are skipped."""
    keep = KEEP_SESSIONS if keep is None else keep
    logs = [p for p in folder.glob("session-*.log") if p != current]
    logs.sort(key=lambda p: (_mtime(p), p.name))
    room = max(keep - (1 if current is not None else 0), 0)
    for old in logs[:max(len(logs) - room, 0)]:   # a negative end would count from the back
        try:
            old.unlink()
        except OSError:
            pass


# ── Sessions that ended without a record ─────────────────────────────────────
# Power loss, a blue screen, or the launcher being killed leave a log with
# no footer. The next start finds them, writes a footer, and offers to
# report the ones the computer did not survive.

def _has_footer(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
            tail = f.read().replace(b"\x00", b"")
    except OSError:
        return True             # unreadable: leave it alone
    return b"\nsession end   :" in tail or tail.startswith(b"session end   :")


def _pid_from_name(path: Path):
    m = re.fullmatch(r"session-\d{8}-\d{6}-(\d+)", path.stem)
    return int(m.group(1)) if m else None


def _pid_alive(pid: int) -> bool:
    if pid == os.getpid():
        return True
    if os.name == "nt":
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.OpenProcess.restype = ctypes.c_void_p
        handle = k32.OpenProcess(0x1000, False, pid)    # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5         # access denied: it exists
        try:
            code = ctypes.c_ulong()
            k32.GetExitCodeProcess(ctypes.c_void_p(handle), ctypes.byref(code))
            return code.value == 259                    # STILL_ACTIVE
        finally:
            k32.CloseHandle(ctypes.c_void_p(handle))
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def _in_use(path: Path) -> bool:
    """True when another process still has the log open (Windows: the app
    outlived a killed launcher and is still writing). Unknown elsewhere."""
    if os.name != "nt":
        return False
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                wintypes.HANDLE]
    k32.CreateFileW.restype = wintypes.HANDLE
    GENERIC_READ, OPEN_EXISTING = 0x80000000, 3
    handle = k32.CreateFileW(str(path), GENERIC_READ, 0, None, OPEN_EXISTING, 0, None)
    if handle in (None, wintypes.HANDLE(-1).value):
        return ctypes.get_last_error() == 32            # sharing violation
    k32.CloseHandle(handle)
    return False


def boot_time():
    """When the computer last started (seconds since the epoch), or None."""
    try:
        if os.name == "nt":
            k32 = ctypes.windll.kernel32
            k32.GetTickCount64.restype = ctypes.c_ulonglong
            return time.time() - k32.GetTickCount64() / 1000
        if sys.platform.startswith("linux"):
            with open("/proc/stat") as f:
                for line in f:
                    if line.startswith("btime"):
                        return float(line.split()[1])
        if sys.platform == "darwin":
            out = subprocess.run(["sysctl", "-n", "kern.boottime"], capture_output=True,
                                 text=True, timeout=5).stdout
            m = re.search(r"sec = (\d+)", out)
            if m:
                return float(m.group(1))
    except Exception:
        pass
    return None


def _trim_nuls(path: Path):
    """Drop the run of NUL bytes a power loss can leave at the end of a
    file (its size reached the disk, its data did not)."""
    with open(path, "r+b") as f:
        size = f.seek(0, 2)
        n = min(size, 1024 * 1024)
        f.seek(size - n)
        tail = f.read()
        kept = len(tail.rstrip(b"\x00"))
        if kept < len(tail):
            f.truncate(size - n + kept)


def _end_record(unexpected: bool, errors: int) -> str:
    if unexpected:
        result, status = "ended unexpectedly (the computer restarted or lost power)", \
            "INTERRUPTED"
    else:
        result, status = "ended without a record (the launcher was stopped)", "UNKNOWN"
    return (
        "\n" + RULE + "\n"
        f"session end   : unknown (found {datetime.datetime.now().isoformat(timespec='seconds')}"
        " without an end record)\n"
        "duration      : unknown\n"
        "exit code     : unknown\n"
        f"result        : {result}\n"
        f"status        : {status}\n"
        f"errors logged : {errors}\n"
        + RULE + "\n"
    )


def close_unfinished(folder: Path) -> list:
    """Write a footer into every session log that has none and whose
    session is over. Returns [(path, status)], status INTERRUPTED when the
    log ended before the computer last started (power loss, blue screen,
    hard reset), UNKNOWN when the launcher alone was stopped."""
    boot = boot_time()
    done = []
    for path in sorted(folder.glob("session-*.log"), key=_mtime):
        try:
            if _has_footer(path):
                continue
            pid = _pid_from_name(path)
            if pid is not None and _pid_alive(pid):
                continue                    # that launcher is still running
            if _in_use(path):
                continue                    # its app is still running
            st = path.stat()
            unexpected = boot is not None and st.st_mtime < boot
            _trim_nuls(path)
            with open(path, "a", encoding="utf-8") as f:
                f.write(_end_record(unexpected, count_errors(path)))
            os.utime(path, (st.st_atime, st.st_mtime))   # keeps its place in the list
            done.append((path, "INTERRUPTED" if unexpected else "UNKNOWN"))
        except Exception:
            continue
    return done


# ── Shutdown, sign-out, console close ────────────────────────────────────────

_on_end = None              # what the running session does when the system ends it
_watchers_started = False
_keep = []                  # ctypes callbacks and windows that must stay alive


def _session_ending():
    """Called from a watcher thread: the session is being ended from outside."""
    _ENDING.set()
    handler = _on_end
    if handler is not None:
        try:
            handler()
        except Exception:
            pass


def _windows_shutting_down() -> bool:
    try:
        return bool(ctypes.windll.user32.GetSystemMetrics(0x2000))   # SM_SHUTTINGDOWN
    except Exception:
        return False


def _console_handler():
    """Console window closed (and, without user32, sign-out or shutdown)."""
    HANDLER = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)
    CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN = 2, 5, 6

    def handle(event):
        if event in (CTRL_CLOSE, CTRL_LOGOFF, CTRL_SHUTDOWN):
            _session_ending()
            return True
        return False                    # Ctrl+C / Ctrl+Break: the usual handling

    callback = HANDLER(handle)
    _keep.append(callback)
    ctypes.windll.kernel32.SetConsoleCtrlHandler(callback, True)


def _end_session_window():
    """A hidden window, so Windows tells the launcher about sign-out and
    shutdown (WM_QUERYENDSESSION / WM_ENDSESSION) also when it has no
    console (pythonw). Runs its message loop in this thread."""
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT,
                                 wintypes.WPARAM, wintypes.LPARAM)
    WM_QUERYENDSESSION, WM_ENDSESSION = 0x0011, 0x0016
    user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT,
                                      wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT

    def proc(hwnd, msg, wparam, lparam):
        if msg == WM_QUERYENDSESSION:
            _ENDING.set()
            return 1
        if msg == WM_ENDSESSION:
            if wparam:
                _session_ending()       # the process may be ended after this returns
            else:
                _ENDING.clear()         # the shutdown was cancelled
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int),
                    ("hInstance", wintypes.HINSTANCE), ("hIcon", wintypes.HICON),
                    ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR)]

    k32.GetModuleHandleW.restype = wintypes.HMODULE
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                       wintypes.DWORD, ctypes.c_int, ctypes.c_int,
                                       ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                       wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
    user32.CreateWindowExW.restype = wintypes.HWND
    user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                                   wintypes.UINT, wintypes.UINT]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]

    callback = WNDPROC(proc)
    wc = WNDCLASSW()
    wc.lpfnWndProc = callback
    wc.hInstance = k32.GetModuleHandleW(None)
    wc.lpszClassName = f"ThreepsLCCALauncher{os.getpid()}"
    _keep.extend([callback, wc])
    if not user32.RegisterClassW(ctypes.byref(wc)):
        return
    hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "3psLCCA launcher", 0,
                                  0, 0, 0, 0, None, None, wc.hInstance, None)
    if not hwnd:
        return
    msg = wintypes.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.DispatchMessageW(ctypes.byref(msg))


def _watch_session_end():
    """Start, once per process, what tells the launcher the session is being
    ended from outside. Best effort: a failure here changes nothing else."""
    global _watchers_started
    if _watchers_started or os.name != "nt":
        return
    _watchers_started = True
    try:
        _console_handler()
    except Exception:
        pass
    try:
        threading.Thread(target=_end_session_window, name="end-session-watcher",
                         daemon=True).start()
    except Exception:
        pass


# ── Running the app ──────────────────────────────────────────────────────────

def _wait(proc) -> int:
    """Wait for the app. Ctrl+C in the console reaches the app too, so the
    launcher keeps waiting (however often it is pressed) and records how the
    app ended."""
    while True:
        try:
            return proc.wait()
        except KeyboardInterrupt:
            continue


def _forward_signals(proc):
    """On Linux/macOS pass SIGTERM and SIGHUP on to the app, so it is not
    left running when the launcher is told to stop. Returns a function that
    restores the old handlers."""
    if os.name == "nt":
        return lambda: None
    old = {}

    def forward(signum, _frame):
        _ENDING.set()               # stopped from outside, not a crash
        try:
            proc.send_signal(signum)
        except OSError:
            pass

    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            old[sig] = signal.signal(sig, forward)
        except (ValueError, OSError):  # not the main thread
            pass

    def restore():
        for sig, handler in old.items():
            try:
                signal.signal(sig, handler)
            except (ValueError, OSError):
                pass
    return restore


def _child_env(log_path: Path) -> dict:
    env = dict(os.environ)
    env["PYTHONUNBUFFERED"] = "1"       # last lines before a crash are not lost
    env["PYTHONIOENCODING"] = "utf-8"
    env["QT_FORCE_STDERR_LOGGING"] = "1"  # Qt messages to the log, not the debugger
    env[SESSION_ENV] = str(log_path)
    return env


def run_session(cmd, folder: Path) -> tuple[int, Path]:
    """Run *cmd*, write its output to a new session log in *folder*.
    Returns (exit code, log path). Raises OSError only when the log cannot
    be created; the app has not been started then."""
    global _on_end
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    log_path = folder / f"session-{stamp}-{os.getpid()}.log"
    _ENDING.clear()

    with open(log_path, "w", encoding="utf-8") as f:
        f.write(_header(cmd))

    start = time.monotonic()
    lock = threading.Lock()
    finished = []

    def finish(code):
        """Write the footer once, from the main thread or a shutdown watcher.
        A full disk or a locked file only costs the footer."""
        with lock:
            if finished:
                return
            finished.append(code)
            try:
                errors = count_errors(log_path, code)
                with _open_append(log_path) as f:
                    f.write(_footer(code, time.monotonic() - start, errors).encode("utf-8"))
            except Exception:
                pass

    code = 1
    try:
        with _open_append(log_path) as out:
            proc = subprocess.Popen(
                cmd, stdin=subprocess.DEVNULL, stdout=out,
                stderr=subprocess.STDOUT, env=_child_env(log_path),
                creationflags=_no_window_flag(),
            )

        def on_end():
            # the system is ending the session: give the app a moment to
            # close, then write the footer before this process is ended too
            try:
                ended = proc.wait(timeout=3)
            except Exception:
                ended = None
            finish(ended)

        _on_end = on_end
        _watch_session_end()
        restore = _forward_signals(proc)
        try:
            code = _wait(proc)
        finally:
            restore()
            _on_end = None
        if code != 0 and os.name == "nt" and _windows_shutting_down():
            _ENDING.set()
    except Exception as e:  # the app could not even be started
        try:
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"\nCould not start the app: {e!r}\n")
        except OSError:
            pass
        code = 1

    # Nothing below may hide the app's exit code.
    finish(code)
    try:
        _cap_size(log_path)
    except Exception:
        pass
    try:
        _prune(folder, current=log_path)
    except Exception:
        pass
    return code, log_path


def run_unlogged(cmd) -> int:
    """Start the app without a log (no writable log folder)."""
    try:
        proc = subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL,
            creationflags=_no_window_flag(),
        )
    except Exception:
        return 1
    restore = _forward_signals(proc)
    try:
        return _wait(proc)
    finally:
        restore()


def _no_window_flag() -> int:
    """Windows, started without a console (pythonw.exe from the shortcut):
    CREATE_NO_WINDOW, so the app gets a hidden console that pdflatex and
    other tools share instead of opening their own windows. Started from a
    terminal: 0, so the app shares that console and its output shows there."""
    if os.name != "nt":
        return 0
    try:
        if ctypes.windll.kernel32.GetConsoleWindow():
            return 0
    except Exception:
        pass
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _app_python() -> str:
    """Windows: prefer python.exe over pythonw.exe so the child app (started
    with CREATE_NO_WINDOW) owns a hidden console that tools like pdflatex
    inherit instead of flashing their own console windows."""
    if os.name == "nt":
        exe = Path(sys.executable)
        if exe.name.lower() == "pythonw.exe":
            console_exe = exe.with_name("python.exe")
            if console_exe.is_file():
                return str(console_exe)
    return sys.executable


def app_command(args) -> list:
    # -X faulthandler: a native crash dumps the Python stack into the log.
    # -u: unbuffered output.
    return [_app_python(), "-X", "faulthandler", "-u", "-m", APP_MODULE, *args]


def _quiet_crash_dialogs():
    """Windows: no "Python has stopped working" box for a native crash. The
    app inherits this, so it ends at once and its exit code reaches the log
    instead of waiting for someone to close that box."""
    if os.name != "nt":
        return
    try:
        k32 = ctypes.windll.kernel32
        SEM_FAILCRITICALERRORS, SEM_NOGPFAULTERRORBOX = 0x0001, 0x0002
        k32.SetErrorMode(k32.GetErrorMode() | SEM_FAILCRITICALERRORS | SEM_NOGPFAULTERRORBOX)
    except Exception:
        pass


# ── Telling the user ─────────────────────────────────────────────────────────

def _ask_windows(text: str, ask: bool) -> bool:
    MB_OK, MB_YESNO, MB_ICONERROR, IDYES = 0x0, 0x4, 0x10, 6
    MB_SETFOREGROUND, MB_TOPMOST = 0x10000, 0x40000
    flags = (MB_YESNO if ask else MB_OK) | MB_ICONERROR | MB_SETFOREGROUND | MB_TOPMOST
    return ctypes.windll.user32.MessageBoxW(None, text, "3PS LCCA", flags) == IDYES


def _ask_macos(text: str, ask: bool) -> bool:
    quoted = '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'
    buttons = '{"Close", "Open log folder"}' if ask else '{"Close"}'
    script = (f'display dialog {quoted} with title "3PS LCCA" '
              f'buttons {buttons} default button 1 with icon stop')
    result = subprocess.run(["osascript", "-e", script],
                            capture_output=True, text=True, timeout=3600)
    return "Open log folder" in result.stdout


def _ask_linux(text: str, ask: bool) -> bool:
    if shutil.which("zenity"):
        kind = "--question" if ask else "--error"
        return subprocess.run(["zenity", kind, "--title=3PS LCCA", f"--text={text}"],
                              timeout=3600).returncode == 0 and ask
    if shutil.which("kdialog"):
        kind = "--yesno" if ask else "--error"
        return subprocess.run(["kdialog", "--title", "3PS LCCA", kind, text],
                              timeout=3600).returncode == 0 and ask
    # Here, not at the top: the app imports this module and never needs Tk.
    import tkinter
    from tkinter import messagebox
    root = tkinter.Tk()
    root.withdraw()
    try:
        if ask:
            return messagebox.askyesno("3PS LCCA", text, icon="error")
        messagebox.showerror("3PS LCCA", text)
        return False
    finally:
        root.destroy()


def _show_failure_dialog(text: str, folder: Path | None):
    """Tell the user the app failed when the reporter window could not be
    shown, and offer to open the log folder when there is one."""
    ask = folder is not None
    if ask:
        text += "\n\nOpen the log folder?"
    try:
        if os.name == "nt":
            yes = _ask_windows(text, ask)
        elif sys.platform == "darwin":
            yes = _ask_macos(text, ask)
        else:
            yes = _ask_linux(text, ask)
    except Exception:
        return
    if yes and folder is not None:
        open_path(folder)


_reporters = []             # reporter windows left open after the launcher returns


def _reporter_envs():
    """The environment to start the reporter with, then one without the Tcl
    and Tk paths (another program's installer often sets them globally, and
    a wrong one stops Tk from starting)."""
    env = dict(os.environ)
    # it runs in the log folder (a stray tkinter.py in the user's working
    # folder cannot shadow the real one), so say where this package is
    package_root = str(Path(__file__).resolve().parent.parent)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (package_root, env.get("PYTHONPATH")) if p)
    yield env
    if "TCL_LIBRARY" in env or "TK_LIBRARY" in env:
        yield {k: v for k, v in env.items() if k not in ("TCL_LIBRARY", "TK_LIBRARY")}


def _wait_ready(proc, seconds: float):
    """What the reporter says once it is up: 'ready' (its window is shown)
    or 'declined' (the user chose to just launch the app). While it says
    'asking', the user is answering the question, which takes as long as
    it takes. None when it exits first (no Tk, no display) or does not show
    anything within *seconds*."""
    lines = queue.Queue()

    def read():
        for raw in iter(proc.stdout.readline, b""):
            lines.put(raw.strip().decode("ascii", "replace"))
        lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    try:
        word = lines.get(timeout=seconds)
        while word == "asking":
            word = lines.get()
    except queue.Empty:
        word = None
        proc.kill()
    if word not in ("ready", "declined"):
        return None
    return word


OFFERED = "report offered"   # a line after the footer: the user was asked once


def _mark_offered(log_path: Path):
    try:
        with _open_append(log_path) as f:
            stamp = datetime.datetime.now().isoformat(timespec="seconds")
            f.write(f"{OFFERED} : {stamp}\n".encode("utf-8"))
    except Exception:
        pass


def _open_reporter(log_path: Path, status: str | None = None, result: str | None = None,
                   code: int | None = None, ask: bool = False) -> bool:
    """Open the reporter window on this session's log (with *ask*, first a
    question whether to report it). It runs in its own process, so a broken
    Tk cannot take the launcher down, and the launcher does not wait for it
    to be closed: it returns once the window is shown, and marks the log so
    the user is not asked about it again (also when they chose to just
    launch the app). False when it could not be shown."""
    args = [sys.executable, "-m", REPORTER_MODULE, str(log_path), "--ready"]
    if ask:
        args += ["--ask"]
    if status:
        args += ["--status", status]
    if result:
        args += ["--result", result]
    if code is not None:
        args += ["--code", str(code)]
    for env in _reporter_envs():
        try:
            proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    env=env, cwd=str(log_path.parent))
        except Exception:
            return False
        word = _wait_ready(proc, REPORTER_READY_SECONDS)
        if word:
            _reporters.append(proc)
            _mark_offered(log_path)
            if ask and word in ("ready", "declined"):   # the user answered
                _remember_answered(log_path)
            return True
        if proc.poll() is None:
            proc.kill()
    return False


def report_running_session(error: int | None = None) -> bool:
    """Open the reporter on the log of the session that is running now, for
    Help > Report a Problem in the app (say a calculation keeps loading). Started
    without a log (the app was not started by the launcher), it shows the
    latest problem. With *error*, the report shows the error marked
    [app error #error] in the log (gui/error_handler.py). Does not wait for
    the window; False when it could not be started."""
    log = os.environ.get(SESSION_ENV)
    args = [sys.executable, "-m", REPORTER_MODULE]
    if log:
        args += [log, "--status", "RUNNING", "--result", "is still running"]
        if error is not None:
            args += ["--error", str(error)]  # the error marked [app error #N] in the log
    try:
        cwd = str(Path(log).parent) if log else str(log_dir())
        subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, env=next(_reporter_envs()), cwd=cwd,
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except Exception:
        return False
    return True


def _notify(code: int, text: str, folder: Path | None, log_path: Path | None = None):
    """Print to the console when there is one. When the session failed,
    open the reporter window on its log, or a plain dialog when that cannot
    be shown. Nothing opens after a clean close, or when the session was
    ended from outside (it would block a shutdown)."""
    if sys.stderr is not None:
        try:
            print(text, file=sys.stderr)
        except Exception:
            pass
    if session_status(code) != "FAILED":
        return
    if log_path is not None and _open_reporter(
            log_path, session_status(code), describe_exit(code), code):
        return
    _show_failure_dialog(text, folder)


def report(code: int, log_path: Path):
    """Say how the session ended. Uses the error count written in the
    footer, so the console and the log agree."""
    errors = _footer_errors(log_path)
    if errors is None:
        errors = count_errors(log_path, code)
    _notify(code, summary(code, errors, log_path), log_path.parent, log_path)


def footer_fields(path: Path) -> dict:
    """The fields of the log's footer (plus 'report offered' when the user
    was already asked about it), or {} when it has none."""
    try:
        with open(path, "rb") as f:
            f.seek(max(0, os.fstat(f.fileno()).st_size - 4096))
            tail = f.read().replace(b"\x00", b"").decode("utf-8", "replace").splitlines()
    except OSError:
        return {}
    for i in range(len(tail) - 1, -1, -1):
        if tail[i].startswith("session end   :"):
            fields = {}
            for line in tail[i:]:
                key, sep, value = line.partition(" : ")
                if sep:
                    fields[key.strip()] = value.strip()
            return fields
    return {}


def closed_cleanly(fields: dict) -> bool:
    """Closed normally with no error logged. A shutdown or sign-out with the
    app open (STOPPED) is not a problem either."""
    return (fields.get("status") == "OK" and fields.get("errors logged") == "0")         or fields.get("status") == "STOPPED"


def delete_clean_logs(folder: Path) -> list:
    """Delete the logs of sessions that closed normally with no error, so
    the folder (and the reporter) keeps only sessions that went wrong.
    Returns what was deleted."""
    deleted = []
    for path in folder.glob("session-*.log"):
        fields = footer_fields(path)
        if fields.get("status") == "OK" and fields.get("errors logged") == "0":
            try:
                path.unlink()
                deleted.append(path)
            except OSError:
                pass
    return deleted


def last_unclean_session(folder: Path):
    """The last finished session's log when it did not close cleanly and
    the user has not been asked about it, or about the same problem in an
    earlier session; otherwise None."""
    finished = [(p, f) for p in folder.glob("session-*.log") if (f := footer_fields(p))]
    if not finished:
        return None
    path, fields = max(finished, key=lambda pf: (_mtime(pf[0]), pf[0].name))
    if closed_cleanly(fields) or OFFERED in fields:
        return None
    if problem_key(path, fields) in _answered(folder):
        return None
    return path


def check_last_session(folder: Path):
    """At start-up, before the app starts: close earlier logs left without
    a footer (power loss, blue screen, killed launcher); if the last session
    did not close cleanly, ask the user to report it or just launch the app
    (the reporter window then stays open next to the app); then delete the
    logs of clean sessions."""
    try:
        close_unfinished(folder)
    except Exception:
        pass
    try:
        last = last_unclean_session(folder)
        if last is not None:
            _open_reporter(last, ask=True)
    except Exception:
        pass
    try:
        delete_clean_logs(folder)
    except Exception:
        pass


FONT_RETRY_SECONDS = 60     # a crash this soon after start counts as a start-up crash
START_ATTEMPTS = 2          # app starts at most this often; then the reporter opens
FONT_CACHE_CLEARED = "font cache cleared"   # a line after the footer


def _font_cache() -> Path:
    """The user's fontconfig cache: $XDG_CACHE_HOME/fontconfig, by default
    ~/.cache/fontconfig."""
    return platformdirs.user_cache_path() / "fontconfig"


def _clear_font_cache(code: int | None, seconds: float) -> Path | None:
    """Linux only. A crash at start-up is most often a font cache written by
    the buggy fontconfig 2.18.0/2.18.1 (any conda program can have written
    it, and every fontconfig version that reads it crashes in Qt). Delete
    that cache, so the next start rebuilds it. Returns the deleted folder,
    or None when the app should not be started again."""
    if not sys.platform.startswith("linux") or _ENDING.is_set():
        return None
    if code not in (-11, -7) or seconds > FONT_RETRY_SECONDS:   # SIGSEGV, SIGBUS on Linux
        return None
    cache = _font_cache()
    if not cache.is_dir():
        return None
    shutil.rmtree(cache, ignore_errors=True)
    return None if cache.exists() else cache


def _mark_font_cache_cleared(log_path: Path, cache: Path):
    try:
        with _open_append(log_path) as f:
            f.write(f"{FONT_CACHE_CLEARED} : {cache}, app started again\n".encode("utf-8"))
    except Exception:
        pass


def _ensure_conda_path():
    """Windows: prepend conda Library\\bin and Scripts to PATH when missing."""
    if os.name != "nt":
        return
    prefix = Path(sys.prefix)
    extra = [str(p) for p in (prefix / "Library" / "bin", prefix / "Scripts") if p.is_dir()]
    if not extra:
        return
    current = os.environ.get("PATH", "")
    parts = [p for p in current.split(os.pathsep) if p]
    existing = {os.path.normcase(p) for p in parts}
    missing = [p for p in extra if os.path.normcase(p) not in existing]
    if missing:
        os.environ["PATH"] = os.pathsep.join([*missing, *parts])


def main() -> int:
    _ensure_conda_path()
    _quiet_crash_dialogs()
    cmd = app_command(sys.argv[1:])
    try:
        folder = log_dir()
        check_last_session(folder)
        for attempt in range(1, START_ATTEMPTS + 1):
            start = time.monotonic()
            code, log = run_session(cmd, folder)
            if attempt == START_ATTEMPTS:
                break
            cache = _clear_font_cache(code, time.monotonic() - start)
            if cache is None:
                break
            # the crashed session's log is kept; log names have one-second
            # steps, so wait for the next second
            _mark_font_cache_cleared(log, cache)
            time.sleep(1.1)
    except Exception:
        # No writable log: still start the app, just without a log.
        for attempt in range(1, START_ATTEMPTS + 1):
            start = time.monotonic()
            code = run_unlogged(cmd)
            if attempt == START_ATTEMPTS or _clear_font_cache(
                    code, time.monotonic() - start) is None:
                break
        if not session_ok(code):
            _notify(code, f"3PS LCCA {describe_exit(code)}.\n"
                          "No log could be saved for this session.", None)
        return code
    report(code, log)
    return code


if __name__ == "__main__":
    sys.exit(main())
