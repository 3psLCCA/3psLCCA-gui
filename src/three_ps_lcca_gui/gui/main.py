import time as _tt; _T0 = _tt.perf_counter()  # startup clock for dev timing logs
import sys
import os
import platform
import ctypes
import faulthandler

# Sub-process worker mode for packaged executables (.exe / .sh)
if "--glossary-worker" in sys.argv:
    from three_ps_lcca_gui.gui.components.utils.doc_handler.webview_handler import run
    run()
    sys.exit(0)

# ── Global App Configuration ──────────────────────────────────────────────────
# This MUST happen before any other project imports to ensure paths are set correctly
from three_ps_lcca_gui.gui.version import APP_NAME, APP_AUTHOR, APP_DATA_NAME, VERSION
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine
from three_ps_lcca_core import get_version as core_version
SafeChunkEngine.APP_NAME = APP_NAME
SafeChunkEngine.APP_AUTHOR = APP_AUTHOR
SafeChunkEngine.APP_DATA_NAME = APP_DATA_NAME
SafeChunkEngine.APP_VERSION = VERSION
SafeChunkEngine.CORE_VERSION = core_version()

# Conda-forge's PySide6 build ships no Wayland platform plugin, so on a Wayland
# session Qt prints a "Could not find the Qt platform plugin wayland" warning
# before falling back to xcb (via XWayland) and working normally anyway. Skip
# straight to xcb to silence the noise; no-op if the user set their own
# QT_QPA_PLATFORM. See devtools/dev_notes_log/3psLCCA_wayland_plugin_warning.md.
if platform.system() == "Linux" and "QT_QPA_PLATFORM" not in os.environ:
    os.environ["QT_QPA_PLATFORM"] = "xcb"

from PySide6.QtWidgets import (
    QApplication,
    QSpinBox,
    QDoubleSpinBox,
    QComboBox,
    QLineEdit,
    QProxyStyle,
    QStyle,
    QTableView,
    QTableWidget,
    QWidget,
)
from PySide6.QtCore import QObject, QEvent, Qt, QTimer, QCoreApplication
from PySide6.QtGui import QFont, QFontDatabase, QIcon

# Only what the splash needs is imported at module level, so the splash can
# appear as early as possible. Everything heavy (ProjectManager, which pulls in
# the whole project window) is imported inside main() while the splash animates.
from three_ps_lcca_gui.gui.components.splash_screen import SplashScreen
from three_ps_lcca_gui.gui.themes import reapply as _reapply
from three_ps_lcca_gui.gui.theme import FONT_FAMILY, FS_MD
from three_ps_lcca_gui.launcher import SESSION_ENV
from three_ps_lcca_gui.gui import zoom
from three_ps_lcca_gui.gui import error_handler

# Set in main() - used by _TableHeaderWordWrapFilter.
GroupedHeaderView = WordWrapHeaderView = None


_GUI_DIR = os.path.abspath(os.path.dirname(__file__))
_ASSETS_DIR = os.path.join(_GUI_DIR, "assets")

# ── Global UI Behavior Overrides ──────────────────────────────────────────────


class _ComboItemStyle(QProxyStyle):
    """Enforces minimum item height in combo popups and removes the harsh OS drop shadow."""

    _MIN_H = 36

    def sizeFromContents(self, ct, opt, sz, widget=None):
        size = super().sizeFromContents(ct, opt, sz, widget)
        if ct == QStyle.ContentsType.CT_ItemViewItem and size.height() < self._MIN_H:
            size.setHeight(self._MIN_H)
        return size

    def styleHint(self, hint, opt=None, widget=None, returnData=None):
        if hint == QStyle.SH_ComboBox_Popup:
            return 0  # keep combobox-popup: 0 behaviour
        return super().styleHint(hint, opt, widget, returnData)

    def drawComplexControl(self, cc, opt, p, widget=None):
        super().drawComplexControl(cc, opt, p, widget)
        # Remove OS drop shadow from the popup view after it is shown
        if cc == QStyle.CC_ComboBox and widget is not None:
            view = getattr(widget, "view", None)
            if callable(view):
                v = view()
                if v and v.window():
                    w = v.window()
                    flags = w.windowFlags()
                    if not (flags & Qt.NoDropShadowWindowHint):
                        w.setWindowFlags(flags | Qt.NoDropShadowWindowHint)
                        w.show()


class _TableRowSelectFilter(QObject):
    """Enforces row selection and hover tracking on all TableViews."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Polish and isinstance(obj, QTableView):
            obj.setSelectionMode(QTableView.SingleSelection)
            obj.setSelectionBehavior(QTableView.SelectRows)
            obj.setMouseTracking(True)
        return super().eventFilter(obj, event)



class _TitleBarColorFilter(QObject):
    """Colours the native title bar of every top-level window when it is shown."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Show and isinstance(obj, QWidget) and obj.isWindow():
            from three_ps_lcca_gui.gui.themes import apply_title_bar_color
            apply_title_bar_color(obj)
        return super().eventFilter(obj, event)


class _FitScreenFilter(QObject):
    """Keeps every window and dialog inside the screen when it opens: its
    size and minimum size shrink to fit (any zoom), and it moves on screen."""

    def eventFilter(self, obj, event):
        if (
            event.type() == QEvent.Show
            and not event.spontaneous()
            and isinstance(obj, QWidget)
            and obj.isWindow()
            and obj.windowType() in (Qt.Window, Qt.Dialog)
            and not obj.windowState() & (Qt.WindowMaximized | Qt.WindowFullScreen)
        ):
            self._fit(obj)
        return super().eventFilter(obj, event)

    @staticmethod
    def _fit(w):
        # The screen under the window's centre (safer with two monitors).
        screen = QApplication.screenAt(w.frameGeometry().center()) or w.screen()
        avail = screen.availableGeometry()
        # The real title bar and borders, already known when the window shows.
        fw = w.frameGeometry().width() - w.width()
        fh = w.frameGeometry().height() - w.height()
        max_w = avail.width() - fw
        max_h = avail.height() - fh
        mn = w.minimumSize()
        if mn.width() > max_w or mn.height() > max_h:
            w.setMinimumSize(min(mn.width(), max_w), min(mn.height(), max_h))
        if w.width() > max_w or w.height() > max_h:
            w.resize(min(w.width(), max_w), min(w.height(), max_h))
        # Pull it back if part of it is off screen (move() places the frame).
        x = max(avail.x(), min(w.x(), avail.x() + max_w - w.width()))
        y = max(avail.y(), min(w.y(), avail.y() + max_h - w.height()))
        if (x, y) != (w.x(), w.y()):
            w.move(x, y)


class _TableHeaderWordWrapFilter(QObject):
    """Installs WordWrapHeaderView on every QTableWidget/QTableView that does not
    already use GroupedHeaderView (which handles word wrap itself)."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Polish and isinstance(obj, (QTableWidget, QTableView)):
            hdr = obj.horizontalHeader()
            if not isinstance(hdr, (GroupedHeaderView, WordWrapHeaderView)):
                # Defer header swap: calling setHorizontalHeader() synchronously
                # during Polish (which fires mid-reparent inside addWidget) causes
                # a segfault because the widget tree is in an inconsistent state.
                QTimer.singleShot(0, lambda o=obj: self._install_word_wrap_header(o))
        return super().eventFilter(obj, event)

    @staticmethod
    def _install_word_wrap_header(obj):
        try:
            hdr = obj.horizontalHeader()
        except RuntimeError:
            return
        if isinstance(hdr, (GroupedHeaderView, WordWrapHeaderView)):
            return
        count = hdr.count()
        modes        = [hdr.sectionResizeMode(i) for i in range(count)]
        sizes        = [hdr.sectionSize(i) for i in range(count)]
        hidden       = [hdr.isSectionHidden(i) for i in range(count)]
        stretch_last = hdr.stretchLastSection()
        min_size     = hdr.minimumSectionSize()
        should_be_visible = not hdr.isHidden()
        new_hdr = WordWrapHeaderView(Qt.Horizontal, parent=obj)
        obj.setHorizontalHeader(new_hdr)
        new_hdr.setVisible(should_be_visible)
        new_hdr.setStretchLastSection(stretch_last)
        new_hdr.setMinimumSectionSize(min_size)
        for i in range(count):
            new_hdr.setSectionResizeMode(i, modes[i])
            new_hdr.resizeSection(i, sizes[i])
            if hidden[i]:
                new_hdr.hideSection(i)


class DisableSpinBoxScroll(QObject):
    """Prevents mouse wheel from changing values in SpinBoxes/Combos."""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            if isinstance(obj, (QSpinBox, QDoubleSpinBox, QComboBox)):
                if obj.parent():
                    QApplication.instance().sendEvent(obj.parent(), event)
                return True
        return super().eventFilter(obj, event)


class SelectTextOnFocus(QObject):
    """Selects all text when a QLineEdit is clicked."""

    watching = None

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonRelease and isinstance(obj, QLineEdit):
            if self.watching != obj and obj.isEnabled():
                self.watching = obj
                obj.selectAll()
        return super().eventFilter(obj, event)


class _AppEventFilter(QObject):
    """The filters above in one app-wide filter. Every event in the app
    passes through each app filter, so read its type once and call only
    the filters that handle it."""

    def __init__(self, filters):
        super().__init__()
        self._filters = filters  # keep them alive
        self._by_type = {}
        for types, flt in filters:
            for t in types:
                self._by_type.setdefault(t, []).append(flt)

    def eventFilter(self, obj, event):
        for flt in self._by_type.get(event.type(), ()):
            if flt.eventFilter(obj, event):
                return True
        return False


# ── Main Entry Point ──────────────────────────────────────────────────────────


def _setup_logging():
    import logging
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s  %(levelname)-7s  %(name)s — %(message)s",
        datefmt="%H:%M:%S",
    )
    # Quieten noisy third-party loggers
    for noisy in ("PIL", "matplotlib", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


HANG_SECONDS = 60  # seconds (1 min): a window frozen this long leaves its stack in the session log


def _watch_for_hangs(app):
    """When started by the launcher, a frozen window leaves the stack of what
    it is stuck in in the session log: a timer that only runs while the
    event loop runs keeps putting off faulthandler's dump. Nothing is ended;
    a long calculation just leaves one harmless dump."""
    if not os.environ.get(SESSION_ENV) or not faulthandler.is_enabled():
        return

    def rearm():
        faulthandler.dump_traceback_later(HANG_SECONDS, exit=False)

    rearm()
    timer = QTimer(app)
    timer.timeout.connect(rearm)
    timer.start(5000)  # milliseconds (5 s)
    app.aboutToQuit.connect(faulthandler.cancel_dump_traceback_later)


def main():
    from three_ps_lcca_gui.gui._CONFIG import DEV_MODE, ATTACH_LOGGER
    if not DEV_MODE:
        # print() is kept: when started through launcher.py its output goes to
        # the session log; started directly with pythonw there is no stdout
        # and print() writes nothing.
        import warnings
        warnings.filterwarnings("ignore")
    if ATTACH_LOGGER:
        _setup_logging()

    # Windows: set AppUserModelID before QApplication so Task Manager
    # shows the app icon instead of the Python interpreter icon.
    if platform.system() == "Windows":
        try:
            # Format: Organization.AppName
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
                f"{APP_AUTHOR}.{APP_NAME}"
            )
        except Exception:
            pass

    # Configure High DPI and Scaling
    os.environ["QT_ENABLE_HIGHDPI_SCALING"] = "1"
    os.environ["QT_SCALE_FACTOR"] = str(zoom.load())  # Zoom from Settings, saved
    QCoreApplication.setAttribute(
        Qt.ApplicationAttribute.AA_DontUseNativeMenuBar)

    app = QApplication(sys.argv)
    _watch_for_hangs(app)
    error_handler.install(app)  # uncaught errors: session log + red snackbar
    app.setApplicationName("3psLCCA")
    app.setOrganizationName("OSBridge")

    # Set Window Icon
    _ICON_PATH = os.path.join(_ASSETS_DIR, "logo", "logo-3psLCCA.ico")
    if os.path.exists(_ICON_PATH):
        app.setWindowIcon(QIcon(_ICON_PATH))

    # Linux: link to .desktop file so taskbar/task-manager uses the app icon
    if platform.system() == "Linux":
        app.setDesktopFileName("3psLCCA")

    # Initialize Style and Theme before showing Splash
    app.setStyle(_ComboItemStyle("Fusion"))
    _reapply(app)

    # Show Custom Splash Screen
    splash = SplashScreen()
    splash.show()
    app.processEvents()
    _tlog("splash shown")

    manager = None
    try:
        manager = _load_app(app, splash)
    finally:
        # Close the splash even if startup failed, so it never lingers.
        main_win = manager.windows[0] if manager and manager.windows else None
        splash.finish(main_win)
    _tlog("home shown")

    from three_ps_lcca_gui.gui._CONFIG import AUTO_OPEN_FIRST_PROJECT
    if AUTO_OPEN_FIRST_PROJECT and manager and manager.windows:
        _dev_open_first_project(manager)
    sys.exit(app.exec())


# ── Dev helpers (DEV_MODE only) ────────────────────────────────────────
def _tlog(what):
    """Print a startup timing line (dev mode only)."""
    from three_ps_lcca_gui.gui._CONFIG import DEV_MODE
    if not DEV_MODE:
        return
    sys.__stderr__.write(f"[TIMING] {what:<16} {_tt.perf_counter() - _T0:6.2f} s\n")
    sys.__stderr__.flush()


_DEV_OPEN_PROJECT_NAME = "Steel_35m_2L_F_Darbhanga (imported) - Copy"


def _dev_open_first_project(manager):
    """Open _DEV_OPEN_PROJECT_NAME (else the first Home project) and log how long it takes."""
    from PySide6.QtCore import QTimer
    from three_ps_lcca_gui.gui.project_window import ProjectWindow
    win = manager.windows[0]
    projects = getattr(win.home_widget, "_all_projects", []) or []
    proj = next((p for p in projects
                 if p.get("display_name") == _DEV_OPEN_PROJECT_NAME), None)
    if not proj:
        grid = win.home_widget.grid_list
        item = grid.item(0) if grid.count() else None
        proj = item.data(Qt.UserRole) if item else None
    if not proj:
        _tlog("no project")
        return
    orig = ProjectWindow.show_project_view

    def spv(self, *a, **k):
        r = orig(self, *a, **k)
        ProjectWindow.show_project_view = orig
        QTimer.singleShot(0, lambda: _tlog("project open"))
        return r
    ProjectWindow.show_project_view = spv

    _tlog(f"window title = {win.windowTitle()!r}")
    win.windowTitleChanged.connect(
        lambda t: _tlog(f"window title = {t!r}"))

    def go():
        _tlog("click open")
        sys.__stderr__.write(f"[TIMING] project = {proj.get('display_name')}\n")
        win.home_widget._safe_open_project(proj["project_id"])
    QTimer.singleShot(300, go)



def _load_app(app, splash):
    """Everything after the splash is on screen. Returns the ProjectManager."""
    global GroupedHeaderView, WordWrapHeaderView

    # Heavy imports - the splash keeps animating while they run.
    splash.set_stage(0.1, "Loading modules…")
    with splash.pumping_imports():
        from three_ps_lcca_gui.gui.components.utils.table_widgets import (
            GroupedHeaderView,
            WordWrapHeaderView,
        )
        from three_ps_lcca_gui.gui.components.utils.unit_resolver import load_custom_units
        from three_ps_lcca_gui.gui.project_manager import ProjectManager

    # Load Bundled Fonts
    _font_dir = os.path.join(_ASSETS_DIR, "themes", "Ubuntu_font")
    if os.path.exists(_font_dir):
        for _ttf in [
            "Ubuntu-Light.ttf",
            "Ubuntu-LightItalic.ttf",
            "Ubuntu-Regular.ttf",
            "Ubuntu-Italic.ttf",
            "Ubuntu-Medium.ttf",
            "Ubuntu-MediumItalic.ttf",
            "Ubuntu-Bold.ttf",
            "Ubuntu-BoldItalic.ttf",
        ]:
            QFontDatabase.addApplicationFont(os.path.join(_font_dir, _ttf))

    # Set app-level default font- body size, normal weight.
    # With font-size removed from the global QSS * rule, this becomes the
    # fallback for any widget that does not call setFont() explicitly.
    # Widgets that do call setFont(_f(...)) will use their own size correctly.
    app.setFont(QFont(FONT_FAMILY, FS_MD))

    # Load Custom Units (deferred to start of event loop)
    def _load_custom_units():
        try:

            load_custom_units()
        except Exception as _e:
            print(f"Warning: Could not load custom units: {_e}")

    QTimer.singleShot(0, _load_custom_units)

    # Install Global Event Filters
    # NOTE: named reference required - Python GC will collect anonymous instances
    app_filter = _AppEventFilter([
        ((QEvent.Wheel,), DisableSpinBoxScroll()),
        ((QEvent.Polish,), _TableRowSelectFilter()),
        ((QEvent.MouseButtonRelease,), SelectTextOnFocus()),
        ((QEvent.Polish,), _TableHeaderWordWrapFilter()),
        ((QEvent.Show,), _TitleBarColorFilter()),
        ((QEvent.Show,), _FitScreenFilter()),
    ])
    app.installEventFilter(app_filter)
    # Keep it alive after _load_app() returns.
    app._lcca_event_filters = app_filter

    # Runtime Theme Switching (Qt 6.5+)
    try:
        app.styleHints().colorSchemeChanged.connect(lambda s: _reapply(app))
    except AttributeError:
        pass

    # Handle First Launch Dialog
    import three_ps_lcca_gui.core.start_manager as sm

    # User-chosen projects folder (empty = default AppData location)
    projects_dir = sm.get_pref("projects_dir")
    if projects_dir and os.path.isdir(projects_dir):
        SafeChunkEngine.PROJECTS_DIR = projects_dir
    elif projects_dir:
        from PySide6.QtWidgets import QMessageBox
        splash.hide()
        QMessageBox.warning(
            None, "Projects Folder Not Found",
            f"The projects folder could not be found:\n{projects_dir}\n\n"
            "If it is on a removable or network drive, connect it and restart.\n"
            "The default folder will be used for this session.",
        )

    if sm.is_first_launch():
        from three_ps_lcca_gui.gui.components.first_launch_dialog import FirstLaunchDialog

        splash.hide()
        dlg = FirstLaunchDialog()
        if dlg.exec() == FirstLaunchDialog.Accepted:
            sm.set_name(dlg.get_name())
        else:
            sm.set_name("")  # Mark as seen

    # Start resource tracker (dev mode + logger only)
    from three_ps_lcca_gui.gui._CONFIG import DEV_MODE, ATTACH_LOGGER
    if DEV_MODE and ATTACH_LOGGER:
        from three_ps_lcca_gui.gui.sys_tracker import SysTracker
        SysTracker.instance().start()

    # Initialize Project Manager and build the Home window.
    # pump_splash() calls inside the Home build keep the splash animating.
    splash.set_stage(0.6, "Preparing workspace…")
    manager = ProjectManager()
    splash.set_stage(0.7, "Loading projects…")
    manager.open_project()
    return manager


if __name__ == "__main__":
    main()
