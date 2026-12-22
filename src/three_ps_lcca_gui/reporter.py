"""
reporter.py

A small window that tells the user the app had a problem and helps them
report it: save a report text file and email it to the developers.
The launcher opens it when the app fails; it can also be started by hand:

    python -m three_ps_lcca_gui.reporter [session log]

tkinter and the standard library only, so it still works when Qt or the
app's other dependencies are broken. Nothing is sent automatically: the
user saves the file and emails it themselves. Everything the report
contains is redacted: the home folder is shown as ~, and the user name,
computer name and email addresses are hidden.
"""

import argparse
import ctypes
import datetime
import functools
import getpass
import locale
import os
import platform
import re
import shutil
import socket
import sys
import tempfile
import time
import urllib.parse
from importlib import metadata
from pathlib import Path

import tkinter as tk
from tkinter import filedialog, font, ttk

import platformdirs

from three_ps_lcca_gui.gui.version import APP_AUTHOR, APP_DATA_NAME, APP_NAME
from three_ps_lcca_gui.launcher import ERROR_MARK, ERROR_PREFIX, app_version, log_dir
from three_ps_lcca_gui.gui.components.utils.system_open import open_path, show_in_folder

# Where problem reports go. Interim email until a 3psLCCA address exists.
SUPPORT_EMAIL = "contact-osdag@fossee.in"

MAX_VIEW_BYTES = 1024 * 1024        # the window shows the end of a longer log
MAX_REPORT_LOG_BYTES = 2 * 1024 * 1024  # a longer log goes into the report by its end
ENDS_BYTES = 64 * 1024  # a session is listed from its first and last 64 KB
MAX_VIEW_LINE = 2000    # Tk's text box is very slow with long lines
REPORT_NAME = "3psLCCA-report.txt"   # one text file, the user attaches it
MAX_REPORT_LINE = 300   # longest error line in the report summary
RULE = "=" * 72

TRACEBACK = "Traceback (most recent call last):"
ENGINE_LOG = "SafeChunkEngine ["  # a SafeChunkEngine._log line in the session log
# faulthandler output: a native crash, or a frozen window (the app's watchdog)
DUMP_START = ("Fatal Python error", "Windows fatal exception", "Timeout (")
FOOTER_KEYS = ("session end", "duration", "exit code", "result", "status", "errors logged")


# ── Redaction ────────────────────────────────────────────────────────────────

def _short_path(path: str) -> str:
    """The Windows 8.3 form of *path* (C:\\Users\\JOHNSM~1), or ''."""
    if os.name != "nt":
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(path, buf, 1024)
        return buf.value if 0 < n < 1024 else ""
    except Exception:
        return ""


def _words() -> tuple:
    """The user name and the computer name, hidden wherever they appear as a
    whole word (UNC paths, WSL paths, prompts). Very short or generic names
    would hide ordinary words, so those are left alone."""
    names = set()
    for get in (getpass.getuser, lambda: Path.home().name):   # whole: john.smith
        try:
            names.add(get())
        except Exception:
            pass
    for get in (socket.gethostname, platform.node):   # pc.example.com -> pc
        try:
            names.add(get().split(".")[0])
        except Exception:
            pass
    generic = {"user", "users", "admin", "administrator", "root", "home", "public",
               "default", "guest", "test", "owner", "localhost", "desktop", "pc"}
    return tuple(n for n in names if len(n) >= 3 and n.lower() not in generic)


def _known_folders() -> list:
    """(folder, placeholder) pairs, most specific first. A folder's name can
    say who the user or their client is (E:\\Clients\\Acme\\.venv), so known
    folders become a placeholder and keep only what helps find the bug."""
    pairs = [(str(Path(__file__).resolve().parent.parent), "<app>"),   # src or site-packages
             (sys.prefix, "<python>"), (sys.base_prefix, "<python base>"),
             (str(Path.home()), "~"), (os.path.realpath(Path.home()), "~")]
    if os.name == "nt":                 # system folders: not private, and they matter
        pairs += [(os.environ[v], f"%{v}%") for v in
                  ("ProgramFiles", "ProgramFiles(x86)", "ProgramData", "SystemRoot")
                  if os.environ.get(v)]
    seen, out = set(), []
    for folder, placeholder in pairs:
        if folder and folder not in (os.sep, "/") and folder.lower() not in seen:
            seen.add(folder.lower())
            out.append((folder, placeholder))
    return out


def _forms(folder: str) -> set:
    """Every way *folder* is printed: either slash, repr(), URL-encoded, 8.3."""
    out = set()
    for f in filter(None, (folder, _short_path(folder))):
        back, fwd = f.replace("/", "\\"), f.replace("\\", "/")
        out |= {back, fwd,
                back.replace("\\", "\\\\"),                   # repr() and JSON
                urllib.parse.quote(fwd, safe=""),            # %5C / %2F
                urllib.parse.quote(back, safe=""),
                urllib.parse.quote(fwd, safe="/:")}
    return out


# Any other folder (a project's, a download's) keeps only the file name:
# E:\Clients\Acme\bridge.lcca -> <folder>\bridge.lcca, and on Linux/macOS
# /mnt/data/Acme/bridge.lcca -> <folder>/bridge.lcca. ~\AppData is the
# app's own data and stays. A / after a word, :, / or . (and/or, http://,
# ./x) does not start a path.
OTHER_FOLDER = re.compile(
    r"(?<![\w%<>])(?:[A-Za-z]:|\\\\[^\\/\s\"'<>|:*?]+|~(?![\\/]AppData(?![\w-]))"   # \\server
    r"|(?<![/:.~\\])(?=/[^\s/\\]))"                                                 # /mnt
    r"(?:[\\/](?:(?!\s~?[\\/])[^\\/\r\n\"'<>|:*?])+)*[\\/]")   # stop where another path starts


@functools.lru_cache(maxsize=1)
def _patterns() -> tuple:
    flags = re.IGNORECASE if os.name == "nt" else 0
    out = []
    for folder, placeholder in _known_folders():
        forms = _forms(folder)
        alts = "|".join(re.escape(f) for f in sorted(forms, key=len, reverse=True))
        # a whole folder: C:\Users\Ann, not C:\Users\Anna
        out.append((re.compile(f"(?:{alts})(?![\\w-])", flags), placeholder))
    out.append((OTHER_FOLDER, lambda m: "<folder>" + m.group(0)[-1]))
    out.append((re.compile(r"OneDrive - [^\\/\r\n\"'%]+"), "OneDrive - <organisation>"))
    out.append((re.compile(r"[\w.+-]+@(?:[\w-]+\.)+[A-Za-z]{2,}"), "<email>"))
    words = _words()
    if words:
        alts = "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True))
        out.append((re.compile(f"(?<![\\w-])(?:{alts})(?![\\w-])", re.IGNORECASE), "<user>"))
    return tuple(out)


def redact(text: str) -> str:
    """Hide the home folder (as ~, in every form a path is printed in), the
    folders of the app and of Python (as <app> and <python>), every other
    folder except the app's own data (as <folder>, keeping the file name),
    the user and computer names, and email addresses."""
    for pattern, repl in _patterns():
        text = pattern.sub(repl, text)
    return text


# ── Reading a session log ────────────────────────────────────────────────────

def _decode(data: bytes) -> str:
    # NUL bytes: what is left of a log whose data never reached the disk
    return data.replace(b"\x00", b"").decode("utf-8", "replace")


def read_log(path: Path, limit: int | None = None) -> str:
    """The log's text (undecodable bytes replaced). With *limit*, only the
    last *limit* bytes, starting at a line."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if limit is not None and size > limit:
            f.seek(size - limit)
            data = f.read()
            nl = data.find(b"\n")
            if nl != -1:
                data = data[nl + 1:]
            return f"[... start of log not shown ({size - len(data)} bytes) ...]\n" \
                + _decode(data)
        return _decode(f.read())


def read_ends(path: Path, keep: int = ENDS_BYTES) -> str:
    """The first and last *keep* bytes of the log, cut at line ends: enough
    for the header, the footer and the last error, without reading a huge log."""
    with open(path, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        if size <= 2 * keep:
            return _decode(f.read())
        head = f.read(keep)
        f.seek(size - keep)
        tail = f.read()
    nl = head.rfind(b"\n")
    if nl != -1:
        head = head[:nl + 1]
    nl = tail.find(b"\n")
    if nl != -1:
        tail = tail[nl + 1:]
    cut = size - len(head) - len(tail)
    return _decode(head) + f"[... {cut} bytes not shown ...]\n" + _decode(tail)


def _fields(lines, keys=None) -> dict:
    out = {}
    for line in lines:
        key, sep, value = line.partition(" : ")
        key = key.strip()
        if sep and key and (keys is None or key in keys):
            out[key] = value.strip()
    return out


def parse_log(text: str) -> dict:
    """Split a session log into header fields, footer fields and the body
    (what the app printed). The footer is found by its 'session end' line,
    so output written after it, or over its first rule, does not hide it.
    A log without a footer (the launcher itself was stopped) is UNKNOWN."""
    lines = text.splitlines()
    header, footer = {}, {}
    start, end = 0, len(lines)
    if lines and lines[0] == RULE and RULE in lines[1:]:
        close = lines.index(RULE, 1)
        header = _fields(lines[1:close])
        start = close + 1
    for i in range(len(lines) - 1, start - 1, -1):
        if lines[i].startswith("session end   :"):
            candidate = _fields(lines[i:i + len(FOOTER_KEYS)], FOOTER_KEYS)
            if "exit code" in candidate:
                footer, end = candidate, i
            break
    body = lines[start:end]
    if footer and body and body[-1].rstrip().endswith("=" * 20):
        rest = body[-1].rstrip().rstrip("=")    # the rule, maybe partly overwritten
        body = body[:-1] + ([rest] if rest.strip() else [])
    return {
        "header": header,
        "footer": footer,
        "body": "\n".join(body).strip("\n"),
        "status": footer.get("status", "UNKNOWN"),
    }


def _traceback(lines, start, max_lines):
    end = start + 1
    while end < len(lines) and lines[end].startswith((" ", "\t")):
        end += 1
    end = min(end + 1, len(lines))      # the "SomeError: message" line
    picked = lines[start:end]
    if len(picked) > max_lines:
        picked = picked[:5] + ["  ..."] + picked[-(max_lines - 6):]
    return picked


def _dump(lines, start, max_lines):
    """A faulthandler dump: its first line through the last thread's stack.
    When it is long, the current thread (the one that crashed) is kept."""
    end = start + 1
    while end < len(lines):
        line = lines[end]
        if not line.strip() or line.startswith(
                (" ", "\t", "Thread 0x", "Current thread", "Stack (most recent",
                 "Python runtime state", "Extension modules")):
            end += 1
        else:
            break
    picked = lines[start:end]
    while picked and not picked[-1].strip():
        picked.pop()
    if len(picked) > max_lines:
        current = next((i for i, l in enumerate(picked) if l.startswith("Current thread")), None)
        if current is not None and current > 2:
            picked = picked[:2] + ["  ..."] + picked[current:]
        picked = picked[:max_lines]
    return picked


def marked_error(text: str, number: int, max_lines: int = 40) -> str:
    """Everything gui/error_handler.py wrote between "[app error #number]"
    and "[app error #number end]" (or the next marker, or the end of text),
    without engine log lines another thread printed in between. So a chained
    exception, a thread's "Exception in thread" line and a recorded message
    of several lines are all kept. "" when the marker is not in text.
    A marker is found at the end of a line, in case another thread's text
    landed in front of it."""
    lines = text.splitlines()
    mark = ERROR_MARK.format(number)
    for i, line in enumerate(lines):
        if not line.rstrip().endswith(mark):
            continue
        picked = []
        for line in lines[i + 1:]:
            if ERROR_PREFIX in line:   # its end marker, or the next error's
                break
            if line.startswith(ENGINE_LOG):
                continue
            picked.append(line)
        while picked and not picked[-1].strip():
            picked.pop()
        if len(picked) > max_lines:
            picked = picked[:5] + ["  ..."] + picked[-(max_lines - 6):]
        return "\n".join(picked)
    return ""


def last_error(body: str, max_lines: int = 40) -> str:
    """The last Python traceback or faulthandler dump (native crash, frozen
    window) in the body; otherwise its last lines."""
    lines = body.splitlines()
    for i in range(len(lines) - 1, -1, -1):
        if lines[i].startswith(TRACEBACK):
            return "\n".join(_traceback(lines, i, max_lines))
        if lines[i].startswith(DUMP_START):
            return "\n".join(_dump(lines, i, max_lines))
    return "\n".join(lines[-15:])


class Session:
    def __init__(self, path: Path):
        self.path = path
        self.doing = ""      # what the user says they were doing, if anything
        self.error = ""      # the error to report, when Report on a snackbar named one
        try:
            text = read_ends(path)
        except (OSError, MemoryError) as e:
            text = f"Could not read this log: {e}"
        self.info = parse_log(text)

    def override(self, status: str | None = None, result: str | None = None,
                 code: str | None = None, error: int | None = None):
        """What the launcher saw, which counts over the log's own footer (that
        can be missing on a full disk, or overwritten)."""
        footer = self.info["footer"]
        if status:
            footer["status"] = self.info["status"] = status
        if result:
            footer["result"] = result
        if code is not None:
            footer["exit code"] = str(code)
        if error is not None:
            # the whole log: the body read for the list may have cut the block
            try:
                self.error = marked_error(read_log(self.path), error)
            except (OSError, MemoryError):
                self.error = ""

    @property
    def status(self) -> str:
        return self.info["status"]

    @property
    def started(self) -> str:
        value = self.info["header"].get("session start", "")
        try:
            return datetime.datetime.fromisoformat(value).strftime("%d %b %Y  %H:%M")
        except ValueError:
            return self.path.stem

    @property
    def errors(self) -> str:
        return self.info["footer"].get("errors logged", "?")

    @property
    def result(self) -> str:
        return self.info["footer"].get("result", "ended without a record (launcher stopped)")

    def error_lines(self) -> list:
        lines = (self.error or last_error(self.info["body"])).splitlines()
        return [l if len(l) <= MAX_REPORT_LINE else l[:MAX_REPORT_LINE] + " ..." for l in lines]

    def details(self) -> str:
        """The summary at the top of the report file, redacted."""
        h, f = self.info["header"], self.info["footer"]
        lines = [
            f"What happened: 3psLCCA {self.result}.",
            "",
            f"What I was doing: {self.doing or '(please describe)'}",
            "",
            f"- app version: {h.get('app version', 'unknown')}",
            f"- os: {h.get('os', platform.platform())}",
            f"- python: {h.get('python', '').split(' ')[0] or sys.version.split()[0]}",
            f"- session: {h.get('session start', '?')}, {f.get('duration', '?')}",
            f"- exit code: {f.get('exit code', '?')}, status {self.status}, "
            f"errors logged {self.errors}",
            "",
            "Last error:",
            *self.error_lines(),
        ]
        return redact("\n".join(lines))


def find_sessions(folder: Path) -> list:
    """Session logs in *folder*, newest first."""
    def mtime(p):
        try:
            return p.stat().st_mtime
        except OSError:
            return 0.0
    try:
        logs = sorted(folder.glob("session-*.log"), key=lambda p: (mtime(p), p.name),
                      reverse=True)
    except OSError:
        logs = []
    return [Session(p) for p in logs]


# ── Reporting ────────────────────────────────────────────────────────────────

def _app_version() -> str:
    return app_version()


def _install_kind() -> str:
    prefix = Path(sys.prefix)
    if getattr(sys, "frozen", False):
        return "frozen executable"
    if (prefix / "conda-meta").is_dir():
        return "conda environment"
    if sys.prefix != sys.base_prefix:
        return "virtual environment (venv)"
    if "WindowsApps" in sys.executable:
        return "Microsoft Store Python"
    return "system Python"


def _install_place() -> str:
    """Where Python is installed, in words: the path itself is hidden."""
    prefix = os.path.normcase(os.path.realpath(sys.prefix))
    places = [(os.environ.get(v), text) for v, text in (
        ("ProgramFiles", "Program Files (all users)"),
        ("ProgramFiles(x86)", "Program Files (x86) (all users)"),
        ("ProgramData", "ProgramData (all users)"),
        ("LOCALAPPDATA", "the user's AppData"))]
    places.append((str(Path.home()), "the user's home folder"))
    for folder, text in places:
        if folder:
            folder = os.path.normcase(os.path.realpath(folder))
            if prefix == folder or prefix.startswith(folder.rstrip("\\/") + os.sep):
                return text
    return f"another folder on drive {os.path.splitdrive(prefix)[0] or '/'}"


def _is_admin() -> str:
    if os.name == "nt":
        return "yes" if ctypes.windll.shell32.IsUserAnAdmin() else "no"
    return "yes (root)" if os.geteuid() == 0 else "no"


def _writable(path) -> str:
    """Tries to create a file: on Windows os.access only reads the read-only
    flag and says yes for an All Users install in ProgramData. The file is
    deleted when closed, so nothing is left in the folder."""
    try:
        with tempfile.TemporaryFile(dir=path):
            return "yes"
    except OSError:
        return "no (read-only)"


def _memory() -> str:
    if os.name != "nt":
        pages, size = os.sysconf("SC_PHYS_PAGES"), os.sysconf("SC_PAGE_SIZE")
        return f"{pages * size / 2**30:.1f} GB total"

    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                    ("total", ctypes.c_ulonglong), ("free", ctypes.c_ulonglong),
                    ("rest", ctypes.c_ulonglong * 5)]
    m = MemoryStatus()
    m.length = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return f"{m.total / 2**30:.1f} GB total, {m.free / 2**30:.1f} GB free"


def _disk_free(path) -> str:
    return f"{shutil.disk_usage(path).free / 2**30:.1f} GB free"


def _display_scale() -> str:
    # the user's setting; GetDpiForSystem says 96 to a process that is not DPI aware
    import winreg               # Windows only
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                        r"Control Panel\Desktop\WindowMetrics") as key:
        return f"{winreg.QueryValueEx(key, 'AppliedDPI')[0] * 100 // 96}%"


def _user_data() -> str:
    """Where the app keeps projects and settings (the rule SafeChunkEngine
    uses, without creating anything)."""
    for name in dict.fromkeys([APP_DATA_NAME, APP_NAME]):        # pre-3.0.1 layout
        legacy = Path(platformdirs.user_data_dir(name)) / APP_AUTHOR / "user_projects"
        if legacy.is_dir():
            return f"{legacy.parent} (old layout, writable: {_writable(legacy)})"
    path = Path(platformdirs.user_data_dir(APP_DATA_NAME, APP_AUTHOR))
    if not path.is_dir():
        return f"{path} (not created yet)"
    return f"{path} (writable: {_writable(path)})"


def _package(name: str) -> str:
    return metadata.version(name)


def _probe(fn, *args) -> str:
    """One fact for the report; a failing probe must not stop the report."""
    try:
        return str(fn(*args))
    except Exception as e:
        return f"unknown ({type(e).__name__})"


def system_info(logs: Path | None = None) -> str:
    """Facts about this computer and install that help explain a problem.
    Redacted like the rest of the report; nothing about the user's projects."""
    package = Path(__file__).resolve().parent
    facts = [
        ("report made", datetime.datetime.now().isoformat(timespec="seconds")),
        ("app version", _probe(_app_version)),
        ("os", platform.platform()),
        ("os edition", _probe(platform.win32_edition) if os.name == "nt" else None),
        ("machine", f"{platform.machine()}, {platform.architecture()[0]}, "
                    f"{os.cpu_count()} CPUs"),
        ("memory", _probe(_memory)),
        ("display scale", _probe(_display_scale) if os.name == "nt" else None),
        ("admin rights", _probe(_is_admin)),
        ("install type", _probe(_install_kind)),
        ("install place", _probe(_install_place)),
        ("install path", sys.prefix),
        ("install writable", _probe(_writable, sys.prefix)),
        ("app folder", str(package)),
        ("user data", _probe(_user_data)),
        ("python", sys.version),
        ("executable", sys.executable),
        ("PySide6", _probe(_package, "PySide6")),
        ("core package", _probe(_package, "three_ps_lcca_core")),
        # the language only: the region part names the user's country
        ("locale", _probe(lambda: "{}, encoding {}".format(
            (locale.getlocale()[0] or "?").split("_")[0],
            locale.getpreferredencoding(False)))),
        ("logs folder", str(logs) if logs else None),
        ("disk (logs)", _probe(_disk_free, logs) if logs else None),
    ]
    return redact("\n".join(f"{label:<17}: {value}"
                            for label, value in facts if value is not None)) + "\n"


def report_text(session: Session, others: list = ()) -> str:
    """The report file: a summary, system info and the session log(s), all
    redacted. Contains no project data."""
    parts = ["3psLCCA problem report", RULE, session.details(), "",
             "System", RULE, system_info(session.path.parent)]
    for s in [session, *[o for o in others if o.path != session.path]]:
        try:
            log = redact(read_log(s.path, MAX_REPORT_LOG_BYTES))
        except (OSError, MemoryError) as e:
            log = f"Could not read this log: {e}"
        parts += ["", f"Log: {s.path.name}", RULE, log]
    return "\n".join(parts) + "\n"


def downloads_folder() -> Path:
    downloads = Path(platformdirs.user_downloads_dir())   # also when the user moved it
    return downloads if downloads.is_dir() else Path.home()


def _copy_windows(text: str) -> bool:
    """Put *text* on the Windows clipboard itself. Tk only hands its copy
    over when someone pastes, so it is gone once the window closes."""
    from ctypes import wintypes  # Windows only
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    GMEM_MOVEABLE, CF_UNICODETEXT = 0x0002, 13

    data = text.replace("\r\n", "\n").replace("\n", "\r\n").encode("utf-16-le") + b"\0\0"
    for _ in range(20):                 # another app may hold it for a moment
        if user32.OpenClipboard(None):
            break
        time.sleep(0.05)
    else:
        return False
    try:
        user32.EmptyClipboard()
        handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not handle:
            return False
        ptr = kernel32.GlobalLock(handle)
        if not ptr:
            kernel32.GlobalFree(handle)
            return False
        ctypes.memmove(ptr, data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(CF_UNICODETEXT, handle):
            kernel32.GlobalFree(handle)
            return False
        return True                     # the clipboard owns the memory now
    finally:
        user32.CloseClipboard()


def _cut_long_lines(text: str) -> str:
    return "\n".join(l if len(l) <= MAX_VIEW_LINE
                     else l[:MAX_VIEW_LINE] + f"  [... {len(l) - MAX_VIEW_LINE} more characters]"
                     for l in text.splitlines())


# ── Window ───────────────────────────────────────────────────────────────────

STATUS_TEXT = {
    "OK": "closed normally",
    "FAILED": "failed",
    "INTERRUPTED": "interrupted",
    "STOPPED": "stopped",
    "UNKNOWN": "unknown",
    "RUNNING": "still running",
}
PLEASE_REPORT = ("FAILED", "INTERRUPTED")
PROBLEM_RED = "#c62828"
FINE_GREEN = "#2e7d32"
GREY = "#555"
WRAP = 470
KEEP_IN_REPORT = 5   # problems in one report when the box is ticked
MAX_DOING = 500      # what the user typed; short enough for an email link


HELP_US = ("Your report helps us find the cause and make 3psLCCA better for everyone. "
           "It only takes a minute.")


def summary(s: Session) -> tuple:
    """Plain words for a session: (headline, why and what to do, is it a problem)."""
    if s.status == "FAILED":
        return ("3psLCCA closed because of a problem",
                "We're sorry, this should not have happened. " + HELP_US, True)
    if s.status == "RUNNING":               # opened from Help > Report a Problem
        return ("Report a problem",
                "Is something stuck or not working, such as a calculation that keeps "
                "loading? " + HELP_US, True)
    if s.status == "INTERRUPTED":
        return ("3psLCCA was closed unexpectedly",
                "The computer restarted or lost power while 3psLCCA was open, so unsaved "
                "work may be lost. If there was no power cut or restart, a short report "
                "helps us find the cause.", True)
    if s.status == "UNKNOWN":
        return ("3psLCCA did not close normally",
                "We're sorry for the trouble. " + HELP_US, True)
    if s.status == "OK" and s.errors not in ("0", "?"):
        return ("3psLCCA ran into errors",
                f"It kept running, but {s.errors} error(s) were recorded. If something "
                "did not work as expected, a short report helps us fix it.", True)
    if s.status == "STOPPED":
        return ("3psLCCA was closed by Windows",
                "Windows shut down or you signed out. There is nothing to report.", False)
    return ("3psLCCA closed normally", "There is nothing to report.", False)


def mark_canvas(parent):
    """A 44 px square for the mark, on the window's own background."""
    bg = ttk.Style().lookup("TFrame", "background") or parent.winfo_toplevel().cget("background")
    return tk.Canvas(parent, width=44, height=44, highlightthickness=0, background=bg)


def draw_mark(c, problem: bool):
    """A red circle with ! for a problem, a green one with a tick otherwise."""
    c.delete("all")
    c.create_oval(2, 2, 42, 42, fill=PROBLEM_RED if problem else FINE_GREEN, outline="")
    if problem:
        c.create_rectangle(19, 10, 25, 28, fill="white", outline="")
        c.create_oval(18.5, 31, 25.5, 38, fill="white", outline="")
    else:
        c.create_line(12, 23, 19, 30, 32, 15, fill="white", width=5,
                      capstyle="round", joinstyle="round")


class ReporterWindow:
    def __init__(self, root, folder: Path, select: Path | None = None,
                 override: dict | None = None):
        self.tk, self.ttk = tk, ttk
        self.title_font = title_font = font.nametofont("TkDefaultFont").copy()
        title_font.configure(size=title_font.cget("size") + 4, weight="bold")
        self.bold_font = bold = font.nametofont("TkDefaultFont").copy()
        bold.configure(weight="bold")
        self.root, self.folder = root, folder
        sessions = find_sessions(folder)
        if select is not None and override:
            for s in sessions:
                if _same(s.path, select):
                    s.override(**override)
        # the session to report: the one the launcher named, else the latest problem
        self.problems = [s for s in sessions if summary(s)[2]]
        self.session = next((s for s in sessions if select is not None
                             and _same(s.path, select)), None) \
            or (self.problems[0] if self.problems else None)
        self.earlier = [s for s in self.problems if s is not self.session][:KEEP_IN_REPORT - 1]
        # an error in a button must not vanish (pythonw has no console)
        root.report_callback_exception = \
            lambda exc, value, tb: self._say(f"Something went wrong: {value}")

        root.title("3psLCCA - Report a problem")
        root.minsize(560, 0)

        outer = ttk.Frame(root, padding=18)
        outer.pack(fill="both", expand=True)

        # what happened: a coloured mark and plain words
        top = ttk.Frame(outer)
        top.pack(fill="x")
        self.icon = mark_canvas(top)
        self.icon.pack(side="left", anchor="n", padx=(0, 14))
        words = ttk.Frame(top)
        words.pack(side="left", fill="x", expand=True)
        self.headline = ttk.Label(words, font=title_font, wraplength=WRAP)
        self.headline.pack(anchor="w")
        self.subline = ttk.Label(words, wraplength=WRAP)
        self.subline.pack(anchor="w", pady=(4, 0))
        self.fact = ttk.Label(words, foreground=GREY, wraplength=WRAP)
        self.fact.pack(anchor="w", pady=(4, 0))

        # how to report: three numbered steps
        steps = ttk.LabelFrame(outer, text=" How to report ", padding=(12, 8))
        steps.pack(fill="x", pady=(16, 0))
        steps.columnconfigure(1, weight=1)

        def number(row, text):
            ttk.Label(steps, text=text, font=bold).grid(row=row, column=0, sticky="nw",
                                                        padx=(0, 10), pady=3)

        number(0, "1")
        ttk.Label(steps, text="What were you doing when it happened? (optional)").grid(
            row=0, column=1, columnspan=2, sticky="w", pady=3)
        self.doing = tk.Text(steps, height=3, width=40, wrap="word", font="TkDefaultFont",
                             relief="solid", borderwidth=1, padx=4, pady=3)
        self.doing.grid(row=1, column=1, columnspan=2, sticky="ew", pady=(0, 6))
        self.doing.bind("<Tab>", lambda e: (e.widget.tk_focusNext().focus(), "break")[1])

        number(2, "2")
        ttk.Label(steps, text="Save the report file to your computer").grid(
            row=2, column=1, sticky="w")
        self.save_btn = ttk.Button(steps, text="Save report...", command=self.save_report)
        self.save_btn.grid(row=2, column=2, sticky="ew", pady=3)
        self.include_earlier = tk.BooleanVar(value=False)
        n = len(self.earlier)
        self.earlier_box = ttk.Checkbutton(
            steps, variable=self.include_earlier,
            text="Also include the earlier problem" if n == 1
            else f"Also include the {n} earlier problems")
        self.earlier_box.grid(row=3, column=1, columnspan=2, sticky="w", pady=(0, 6))

        number(4, "3")
        ttk.Label(steps, text="Write an email to the developers and attach the file").grid(
            row=4, column=1, columnspan=2, sticky="w", pady=3)
        self.address = tk.StringVar(value=SUPPORT_EMAIL)   # kept: Tk forgets a lost one
        ttk.Entry(steps, textvariable=self.address, state="readonly").grid(
            row=5, column=1, sticky="ew", pady=3)
        self.copy_btn = ttk.Button(steps, text="Copy address", command=self.copy_address)
        self.copy_btn.grid(row=5, column=2, sticky="ew", padx=(6, 0), pady=3)
        media = ("Please also attach screenshots or a screen recording of the problem, "
                 "if you can.")
        ttk.Label(steps, text=media, wraplength=WRAP).grid(
            row=6, column=1, columnspan=2, sticky="w", pady=(3, 0))

        ttk.Label(steps, foreground=GREY, wraplength=WRAP, text=(
            "Nothing is sent automatically. Your name, user folder and email are hidden, "
            "and project files are not included. To see the log that goes into the "
            "file, open Technical details."
        )).grid(row=7, column=0, columnspan=3, sticky="w", pady=(8, 0))

        self.status = ttk.Label(outer, foreground=GREY, wraplength=WRAP + 60)
        self.status.pack(anchor="w", pady=(10, 0))

        bottom = ttk.Frame(outer)
        bottom.pack(fill="x", pady=(10, 0))
        self.details_btn = ttk.Button(bottom, text="Show technical details",
                                      command=self.toggle_details)
        self.details_btn.pack(side="left")
        ttk.Button(bottom, text="Close", command=root.destroy).pack(side="right")
        self.bottom = bottom

        # technical details: hidden until asked for
        self.details = ttk.Frame(outer)
        ttk.Label(self.details, text="Log of this session (as it goes into the file)").pack(
            anchor="w", pady=(10, 2))
        box = ttk.Frame(self.details)
        box.pack(fill="both", expand=True)
        self.text = tk.Text(box, wrap="none", font="TkFixedFont", width=40, height=12,
                            relief="flat", borderwidth=1, padx=6, pady=4)
        ys = ttk.Scrollbar(box, orient="vertical", command=self.text.yview)
        xs = ttk.Scrollbar(box, orient="horizontal", command=self.text.xview)
        self.text.configure(yscrollcommand=ys.set, xscrollcommand=xs.set, state="disabled")
        self.text.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        box.rowconfigure(0, weight=1)
        box.columnconfigure(0, weight=1)
        tools = ttk.Frame(self.details)
        tools.pack(fill="x", pady=(6, 0))
        ttk.Button(tools, text="Copy details", command=self.copy_details).pack(side="left")
        ttk.Button(tools, text="Open log folder", command=self.open_folder).pack(
            side="left", padx=(6, 0))

        self._show()

    def toggle_details(self):
        if self.details.winfo_manager():
            self.details.pack_forget()
            self.details_btn.configure(text="Show technical details")
            self.root.geometry("")              # back to its natural size
        else:
            self.details.pack(fill="both", expand=True, before=self.bottom)
            self.details_btn.configure(text="Hide technical details")

    def _draw_icon(self, problem: bool):
        draw_mark(self.icon, problem)

    def selected(self) -> Session | None:
        """The session to report, carrying what the user typed in step 1."""
        s = self.session
        if s is not None:
            s.doing = self.doing.get("1.0", "end").strip()[:MAX_DOING]
        return s

    def _show(self):
        s = self.session
        if s is None:
            self._draw_icon(False)
            self.headline.configure(text="No problems recorded")
            self.subline.configure(text="3psLCCA has not recorded any problems recently.")
            self.fact.configure(text=f"Logs are saved in {redact(str(self.folder))}")
            self.save_btn.state(["disabled"])
        if not self.earlier:                        # first problem: nothing else to include
            self.earlier_box.state(["disabled"])
            self.earlier_box.grid_remove()
        if not s:
            return
        self.doing.focus_set()
        headline, advice, problem = summary(s)
        self._draw_icon(problem)
        self.headline.configure(text=headline)
        self.subline.configure(text=advice)
        self.fact.configure(text=f"Session started {s.started.replace('  ', ' at ')}. "
                                 f"Technical result: {s.result}.")
        try:
            text = _cut_long_lines(redact(read_log(s.path, MAX_VIEW_BYTES)))
        except (OSError, MemoryError) as e:
            text = f"Could not read this log: {e}"
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text)
        self.text.configure(state="disabled")
        self.text.see("end")

    def _say(self, msg: str):
        self.status.configure(text=msg)

    def open_folder(self):
        if not self.folder.exists():
            self._say("The log folder no longer exists.")
        elif not open_path(self.folder):
            self._say(f"Could not open the folder. It is at {redact(str(self.folder))}")

    def copy_details(self):
        s = self.selected()
        if s is None:
            return
        if self._copy(s.details()):
            self._say("Details copied. Paste them into your email.")
        else:
            self._say("Details copied. Keep this window open until you have pasted them.")

    def _copy(self, text: str) -> bool:
        """True when the text stays on the clipboard after this window closes."""
        if os.name == "nt" and _copy_windows(text):
            return True
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        return False

    def copy_address(self):
        kept = self._copy(SUPPORT_EMAIL)
        self._say(f"Address copied: {SUPPORT_EMAIL}. Paste it into your email and attach "
                  "the report file." + ("" if kept else " Keep this window open until you "
                                                         "have pasted it."))

    def save_report(self, path: Path | None = None) -> Path | None:
        """Save the report text file; asks where unless *path* is given."""
        s = self.selected()
        if s is None:
            return None
        if path is None:
            chosen = filedialog.asksaveasfilename(
                parent=self.root, title="Save the report file",
                initialdir=str(downloads_folder()), initialfile=REPORT_NAME,
                defaultextension=".txt", filetypes=[("Text file", "*.txt")])
            if not chosen:
                return None
            path = Path(chosen)
        others = self.earlier if self.include_earlier.get() else ()
        try:
            path.write_text(report_text(s, others), encoding="utf-8")
        except OSError as e:
            self._say(f"Could not save the report: {e}")
            return None
        self._say(f"Saved {path.name}. Now email it to {SUPPORT_EMAIL} (step 3).")
        show_in_folder(path)
        return path


def _same(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return Path(a) == Path(b)


def log_folder() -> Path:
    try:
        return log_dir()
    except Exception:           # the folder could not be created
        return Path(platformdirs.user_log_dir(APP_NAME, APP_AUTHOR))


def _tell_launcher(word: str, last: bool = True):
    """One line on stdout for the launcher: 'asking' (the question is
    shown), then 'ready' (the window is shown) or 'declined' (the user chose
    to just launch the app). After the last one, let go of the pipe so the
    launcher can go on while this window stays open."""
    try:
        os.write(1, word.encode("ascii") + b"\n")
        if last:
            null = os.open(os.devnull, os.O_WRONLY)
            os.dup2(null, 1)
            os.close(null)
    except OSError:
        pass


def _problem_text(session: Session) -> str:
    """What happened last time, in plain words, with when."""
    when = session.started.replace("  ", " at ")
    if session.status == "OK":
        return f"It kept running, but {session.errors} error(s) were recorded ({when})."
    headline = summary(session)[0].replace("3psLCCA ", "It ", 1)
    return f"{headline} ({when})."


def ask_report(root, session: Session, on_shown=None) -> bool:
    """A small question shown at start-up: report the last session's
    problem, or just launch the app. True for report."""
    choice = {"report": False}
    root.title("3psLCCA")
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=18)
    frame.pack(fill="both", expand=True)
    title_font = font.nametofont("TkDefaultFont").copy()
    title_font.configure(size=title_font.cget("size") + 3, weight="bold")
    frame._title_font = title_font
    top = ttk.Frame(frame)
    top.pack(fill="x")
    draw_mark(mark_canvas(top), True)
    top.winfo_children()[0].pack(side="left", anchor="n", padx=(0, 14))
    words = ttk.Frame(top)
    words.pack(side="left", fill="x", expand=True)
    ttk.Label(words, text="3psLCCA had a problem last time",
              font=title_font).pack(anchor="w")
    ttk.Label(words, text=_problem_text(session), wraplength=380).pack(anchor="w", pady=(6, 0))
    ttk.Label(words, text="Would you like to help us improve 3psLCCA by reporting it? "
                          "It only takes a minute, and nothing is sent automatically.",
              wraplength=380, foreground=GREY).pack(anchor="w", pady=(6, 14))
    buttons = ttk.Frame(frame)
    buttons.pack(fill="x")

    def pick(report):
        choice["report"] = report
        frame.destroy()
        root.quit()

    ttk.Button(buttons, text="Launch app", command=lambda: pick(False)).pack(side="right")
    report_btn = ttk.Button(buttons, text="Report problem", command=lambda: pick(True))
    report_btn.pack(side="right", padx=(0, 6))
    report_btn.focus_set()
    root.bind("<Return>", lambda e: pick(True))
    root.bind("<Escape>", lambda e: pick(False))
    root.protocol("WM_DELETE_WINDOW", lambda: pick(False))
    root.lift()
    root.attributes("-topmost", True)
    root.after(500, lambda: root.attributes("-topmost", False))
    root.focus_force()
    if on_shown:
        root.update()
        on_shown()
    root.mainloop()
    root.unbind("<Return>")
    root.unbind("<Escape>")
    root.protocol("WM_DELETE_WINDOW", root.destroy)
    root.resizable(True, True)
    return choice["report"]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m three_ps_lcca_gui.reporter")
    parser.add_argument("log", nargs="?", type=Path, help="session log to select")
    parser.add_argument("--status", help="how the session ended, as the launcher saw it")
    parser.add_argument("--result", help="the launcher's description of the end")
    parser.add_argument("--code", help="the app's exit code")
    parser.add_argument("--error", type=int, help="report the error marked [app error #N] in the log")
    parser.add_argument("--ask", action="store_true",
                        help="first ask whether to report the session, or just launch the app")
    parser.add_argument("--ready", action="store_true",
                        help="tell the launcher on stdout what was shown (used by the launcher)")
    args = parser.parse_args(sys.argv[1:] if argv is None else argv)
    folder = args.log.parent if args.log is not None else log_folder()
    override = {"status": args.status, "result": args.result, "code": args.code,
                "error": args.error}
    tell = _tell_launcher if args.ready else (lambda word, last=True: None)

    root = tk.Tk()
    if args.ask and args.log is not None:
        session = Session(args.log)
        session.override(**override)
        if not ask_report(root, session, on_shown=lambda: tell("asking", last=False)):
            tell("declined")
            root.destroy()
            return 0
    ReporterWindow(root, folder, args.log, override)
    root.lift()
    root.attributes("-topmost", True)
    root.after(500, lambda: root.attributes("-topmost", False))
    root.focus_force()
    root.update()
    tell("ready")
    root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
