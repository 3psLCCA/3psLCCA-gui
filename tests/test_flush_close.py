"""Closing a project: flush_project_window and the page preload.

- flush deletes the pages it takes out of the content stack (on PySide6
  6.11.2, leaving them to gc.collect() crashed the app on close);
- but not the Results page while its calculation thread is running:
  destroying a running QThread aborts the whole app (0xC0000409);
- a window closed while its project is still opening stops building pages.

The thread case kills the process when it fails, so it runs in a child
Python process and the test checks its exit code.
"""
import os
import subprocess
import sys
import textwrap
from types import SimpleNamespace

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from shiboken6 import Shiboken  # noqa: E402

# A ProjectWindow stand-in: a real widget with the attributes flush reads.
_FAKE_WINDOW = textwrap.dedent("""
    from PySide6.QtWidgets import QApplication, QStackedWidget, QWidget

    def make_window():
        win = QWidget()
        win.project_id = "test"
        win.controller = None
        win.content_stack = QStackedWidget(win)
        win.outputs_page = QWidget()
        win.logs_page = QWidget()
        win.widget_map = {"General Information": QWidget(),
                          "Results": win.outputs_page}
        win.outputs_page._calc_thread = None
        for p in (win.outputs_page, win.logs_page,
                  win.widget_map["General Information"]):
            win.content_stack.addWidget(p)
        return win
""")


@pytest.fixture(scope="module")
def app():
    return QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


def _make_window():
    ns = {}
    exec(_FAKE_WINDOW, ns)
    return ns["make_window"]()


def test_flush_deletes_removed_pages(app):
    from three_ps_lcca_gui.gui.flush import flush_project_window
    win = _make_window()
    pages = [win.outputs_page, win.logs_page,
             win.widget_map["General Information"]]
    flush_project_window(win)
    assert [Shiboken.isValid(p) for p in pages] == [False, False, False]
    assert win.content_stack.count() == 0
    assert win.widget_map == {}


def test_flush_runs_once(app):
    from three_ps_lcca_gui.gui.flush import flush_project_window
    win = _make_window()
    flush_project_window(win)
    flush_project_window(win)  # a second close must not touch deleted pages
    assert win._flushed is True


_CLOSE_DURING_CALC = _FAKE_WINDOW + textwrap.dedent("""
    import sys, time
    from PySide6.QtCore import QObject, QThread, Signal
    from shiboken6 import Shiboken
    from three_ps_lcca_gui.gui.flush import flush_project_window

    class Worker(QObject):          # like _LCCAWorker: one blocking call
        finished = Signal()
        def run(self):
            time.sleep(1.5)
            self.finished.emit()

    app = QApplication([])
    win = make_window()
    op = win.outputs_page
    op._calc_thread = QThread(op)   # the page owns its thread, as in the app
    worker = Worker()
    worker.moveToThread(op._calc_thread)
    op._calc_thread.started.connect(worker.run)
    worker.finished.connect(op._calc_thread.quit)
    op._calc_thread.start()
    while not op._calc_thread.isRunning():
        app.processEvents()
    time.sleep(0.2)                 # the worker is now inside run()

    flush_project_window(win)       # close while the calculation runs

    print("outputs_page kept:", Shiboken.isValid(op))
    print("logs_page deleted:", not Shiboken.isValid(win.logs_page))
    op._calc_thread.wait(5000)      # let the calculation end, then exit
    sys.stdout.flush()
""")


def test_close_during_calculation_does_not_abort():
    # pytest puts src/ on its own path (pyproject pythonpath); the child needs it too
    src = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen",
           "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    r = subprocess.run([sys.executable, "-X", "faulthandler", "-c", _CLOSE_DURING_CALC],
                       capture_output=True, text=True, timeout=60, env=env)
    assert r.returncode == 0, (
        f"exit code {r.returncode:#x}\nstdout:\n{r.stdout}\nstderr:\n{r.stderr}")
    assert "outputs_page kept: True" in r.stdout
    assert "logs_page deleted: True" in r.stdout


def test_preload_stops_after_window_closed():
    from three_ps_lcca_gui.gui.project_window import ProjectWindow
    cleared, built, completed = [], [], []
    other = SimpleNamespace(home_widget=SimpleNamespace(
        clear_card_loading=lambda: cleared.append(True)))
    closed = SimpleNamespace(
        _flushed=True, widget_map={},
        _get_or_create_widget=lambda name, **kw: built.append(name))
    closed.manager = SimpleNamespace(windows=[other, closed])
    closed.home_widget = SimpleNamespace(
        clear_card_loading=lambda: pytest.fail("touched the closed window"))

    ProjectWindow._do_preload(closed, ["General Information", "Bridge Data"], 0,
                              lambda: completed.append(True),
                              lambda *a: pytest.fail("progress after close"))

    assert built == [] and completed == []
    assert cleared == [True]   # the Home spinner was taken off
