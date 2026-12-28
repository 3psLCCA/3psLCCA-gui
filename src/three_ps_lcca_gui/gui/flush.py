"""
flush.py — Safe project window teardown.

Principles:
- Delete the pages taken out of the content stack (see step 8); force-delete
  nothing else
- Swallow all errors and warnings silently
- Run once per window (double-call safe)
- Log what it does, never crash the app
"""

from __future__ import annotations

import gc
import logging
import warnings
from functools import partial
from typing import TYPE_CHECKING

from three_ps_lcca_gui.core.safechunk_engine import FaultLevel
from three_ps_lcca_gui.gui import error_handler

if TYPE_CHECKING:
    from .project_window import ProjectWindow

log = logging.getLogger("flush")


def _record_fault(project, fault):
    """A closing project's fault. Its window is gone, so the snackbar shows on
    another one: the message names the project, so it is not read as that
    window's (nor taken as already shown when that project has the same fault)."""
    if fault.level == FaultLevel.WARNING:
        return  # not a bug; the engine already wrote it to the session log
    error_handler.record(f'{fault} (project "{project}")', source="SafeChunkEngine")


def _try(fn, label=""):
    """Call fn(), silently swallow any exception or RuntimeWarning."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)
        try:
            fn()
        except Exception as e:
            log.debug("[flush] %s: %s", label, e)


def _disconnect(sig, slot=None):
    """Disconnect a specific slot or all slots from a signal."""
    if slot is not None:
        _try(lambda: sig.disconnect(slot), f"disconnect slot from {sig!r}")
    else:
        _try(lambda: sig.disconnect(), f"disconnect all from {sig!r}")


def flush_project_window(window: "ProjectWindow"):
    """
    Gently release resources held by a ProjectWindow before it closes.
    Safe to call multiple times — only runs once per window.
    """
    if getattr(window, "_flushed", False):
        return
    window._flushed = True

    pid = getattr(window, "project_id", "?")
    log.info("[flush] start — project=%s", pid)

    ctrl = getattr(window, "controller", None)

    # 1. Disconnect controller → window signals (named slots)
    if ctrl is not None:
        _disconnect(ctrl.fault_occurred, getattr(window, "_on_fault", None))
        _disconnect(ctrl.project_loaded, getattr(window, "_on_project_loaded", None))
        _disconnect(ctrl.about_to_restore, getattr(window, "_unlock_for_restore", None))
        _disconnect(ctrl.sync_completed, getattr(window, "_on_saved", None))
        _disconnect(ctrl.dirty_changed, getattr(window, "_on_dirty_changed", None))
        _disconnect(ctrl.project_renamed, getattr(window, "_on_project_renamed", None))


    # 2. Disconnect outputs_page signals
    op = getattr(window, "outputs_page", None)
    calc_running = False
    if op is not None:
        for sig_name in ("navigate_requested", "calculation_completed",
                         "validate_requested", "compare_requested"):
            sig = getattr(op, sig_name, None)
            if sig is not None:
                _disconnect(sig)

        # Request calc thread stop — don't block or force
        thread = getattr(op, "_calc_thread", None)
        if thread is not None:
            try:
                if thread.isRunning():
                    log.info("[flush] requesting calc thread stop…")
                    _try(thread.quit, "calc_thread.quit")
                    calc_running = True
            except RuntimeError:
                pass  # C++ object already gone

    # 3. Disconnect theme manager — only this window's slot
    try:
        from .themes import theme_manager
        tm = theme_manager()
        slot = getattr(window, "_refresh_theme", None)
        if slot is not None:
            _disconnect(tm.theme_changed, slot)
        else:
            # No specific slot known — skip to avoid disconnecting other windows
            pass
    except Exception:
        pass

    # 4. Null engine callbacks (breaks circular refs without forcing anything)
    if ctrl is not None:
        engine = getattr(ctrl, "engine", None)
        if engine is not None:
            for attr in ("on_sync", "on_status", "on_dirty"):
                _try(lambda e=engine, a=attr: setattr(e, a, None), f"null {attr}")
            # a fault in the final save still reaches the error handler; it
            # holds no reference to the window
            _try(lambda e=engine: setattr(e, "on_fault", partial(_record_fault, e.display_name)),
                 "reset on_fault")

    # 5. Remove page widgets from content stack
    # Hide first: removing pages from a VISIBLE stack makes Qt show and lay
    # out each next page in turn (~1 s on close, plus ~1 s more on delete).
    # The window is closing anyway; signals are already disconnected above.
    _try(window.hide, "hide window")
    cs = getattr(window, "content_stack", None)
    wm = getattr(window, "widget_map", {})

    # removeWidget keeps the page's Qt parent but hands ownership to Python.
    removed = []

    # Named pages not in widget_map
    for attr in ("outputs_page", "logs_page"):
        w = getattr(window, attr, None)
        if w is not None and cs is not None:
            _try(lambda ww=w: cs.removeWidget(ww), attr)
            removed.append(w)

    # Lazily created pages in widget_map
    count = 0
    for name, widget in list(wm.items()):
        if cs is not None:
            _try(lambda w=widget: cs.removeWidget(w), f"removeWidget {name}")
            removed.append(widget)
        count += 1
    wm.clear()
    if count:
        log.info("[flush] removed %d widgets from widget_map", count)

    # 6. Close the engine cleanly
    if ctrl is not None and getattr(ctrl, "engine", None):
        _try(ctrl.close_project, "close_project")

    # 7. Delete the removed pages ourselves, before GC.
    # Left to gc.collect(), a page and its helpers are torn down in no set
    # order; on PySide6 6.11.2 that crashes (access violation) when Qt calls
    # into a helper whose Python side is already cleared. Deleting each page
    # first destroys it while all its helpers are still whole.
    # Not the Results page while its calculation is still running: the
    # thread belongs to that page, and destroying a running thread aborts
    # the app. That page is left to be freed later, as before.
    from shiboken6 import Shiboken
    for w in removed:
        if calc_running and w is op:
            log.info("[flush] calculation still running - not deleting %s",
                     type(w).__name__)
            continue
        if Shiboken.isValid(w):
            _try(lambda ww=w: Shiboken.delete(ww), f"delete {type(w).__name__}")
    removed.clear()

    # 8. Nudge GC
    gc.collect()

    log.info("[flush] done — project=%s", pid)
