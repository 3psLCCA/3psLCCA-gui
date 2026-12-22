"""Shows every error nobody caught, and every error recorded, as a red snackbar
that asks to report it.

    error_handler.install(app)   # once, right after QApplication
    error_handler.record("Could not save [...]", source="SafeChunkEngine")
    error_handler.record("Could not read the WPI file", exc=e)   # an error the code caught

record() is for errors the code handles itself (a try/except, an engine fault
from SafeChunkEngine.on_fault: the engine has no Qt, so it cannot call this),
so they can still be reported.

Each error is numbered: the line "[app error #N]" (launcher.ERROR_MARK) is
written to stderr, then its traceback (or, without one, "<source>: <message>"),
then "[app error #N end]" (launcher.ERROR_END).
Started by launcher.py, stderr is the session log. The red snackbar (kind="error")
on the active window says "Error: <type>: <message>. Report it?"; its Report
button opens the reporter on this session's log with --error N, so the report
shows that error, not just the last one. Closing the snackbar means no.

The same error shows once per session: a repeat (an error in a paint or
resize handler can happen hundreds of times) is still numbered and logged,
but no new snackbar opens.

An error on another thread (the engine's autosave) reaches the snackbar through
a queued signal, because widgets may only be touched on the main thread.
"""

import itertools
import sys
import threading
import traceback

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QMainWindow

from three_ps_lcca_gui.gui.components.snackbar import Snackbar
from three_ps_lcca_gui.launcher import ERROR_END, ERROR_MARK, report_running_session


class _Bridge(QObject):
    # (error number, snackbar text, widget or None); emitted from any thread,
    # the slot runs on the main thread
    raised = Signal(int, str, object)


_bridge = None
_numbers = itertools.count(1)
_lock = threading.Lock()   # numbers and their log lines stay in order across threads
_shown = set()             # snackbar texts already shown this session (main thread only)


def _window(parent=None):
    """The window to show the snackbar on: parent's, else the active one, else
    the first visible main window, else None (the error is still in the log)."""
    if parent is not None:
        return parent
    active = QApplication.activeWindow()
    if active is not None:
        return active
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMainWindow) and widget.isVisible():
            return widget
    return None


def _show(number, text, parent=None):
    if text in _shown:
        return  # already shown this session; this one is in the log as #number
    try:
        window = _window(parent)
        if window is not None:
            Snackbar.show_message(window, text, "Report",
                                  lambda: report_running_session(error=number),
                                  timeout_ms=0, kind="error")
            _shown.add(text)
    except Exception as e:
        # never raise from here: that would call the hook again; one line, no
        # traceback, so the launcher does not count it as another error; under
        # _lock so it cannot land inside another thread's numbered block
        with _lock:
            _write(f"error_handler: could not show the snackbar for error #{number}: {e!r}\n")


def _text(error):
    return f"Error: {error.rstrip('.')}. Report it?"


def _error(exc_type, exc_value):
    detail = str(exc_value)
    return f"{exc_type.__name__}: {detail}" if detail else exc_type.__name__


def _write(text):
    """To stderr, the session log; started with pythonw directly there is none,
    and the snackbar still shows."""
    if sys.stderr is not None:
        sys.stderr.write(text)
        sys.stderr.flush()


def _mark():
    """The next error number, its marker written to stderr."""
    number = next(_numbers)
    _write(ERROR_MARK.format(number) + "\n")
    return number


def _emit(number, text, parent):
    """To the snackbar; none before install() (tests, scripts) or once the
    QApplication is gone (an error during the final close): the log has it."""
    if _bridge is None:
        return
    try:
        _bridge.raised.emit(number, text, parent)
    except RuntimeError:
        pass  # the bridge was deleted with the QApplication


def record(message, source="app", exc=None, parent=None):
    """Records an error the code handled itself: numbered in the session log
    (with exc, its traceback), then the red snackbar asking to report it, on
    parent's window when given. Safe to call from any thread."""
    with _lock:
        number = _mark()
        _write(f"{source}: {message}\n")
        if exc is not None:
            _write("".join(traceback.format_exception(exc)))
        _write(ERROR_END.format(number) + "\n")
    _emit(number, _text(message), parent)


def install(app):
    """Installs the hooks for the main thread and every other thread."""
    global _bridge
    _bridge = _Bridge(app)
    _bridge.raised.connect(_show)
    previous_hook = sys.excepthook
    previous_thread_hook = threading.excepthook

    def hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            previous_hook(exc_type, exc_value, exc_tb)
            return
        with _lock:
            number = _mark()
            if sys.stderr is not None:
                previous_hook(exc_type, exc_value, exc_tb)  # traceback to the session log
            _write(ERROR_END.format(number) + "\n")
        _emit(number, _text(_error(exc_type, exc_value)), None)

    def thread_hook(args):
        if args.exc_type is SystemExit:
            previous_thread_hook(args)
            return
        with _lock:
            number = _mark()
            if sys.stderr is not None:
                previous_thread_hook(args)  # traceback to the session log
            _write(ERROR_END.format(number) + "\n")
        _emit(number, _text(_error(args.exc_type, args.exc_value)), None)

    sys.excepthook = hook
    threading.excepthook = thread_hook
