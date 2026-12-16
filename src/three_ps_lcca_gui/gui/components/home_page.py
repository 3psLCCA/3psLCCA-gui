"""
gui/components/home_page.py

Home screen - Word 2024-inspired two-panel layout.
Left sidebar: nav + recent/pinned list.
Right panel: greeting, CTA cards, project grid.
"""

import os
import re
import json
import shutil
import hashlib
import zipfile
import getpass
from datetime import datetime

from three_ps_lcca_gui.gui.version import VERSION
try:
    from three_ps_lcca_gui.gui._CONFIG import COMPARISON_MODE
except ImportError:
    COMPARISON_MODE = True
from PySide6.QtCore import Qt, QSize, QPoint, QPointF, QRect, QRectF, QTimer, Signal, QStandardPaths, QObject, QEvent
from PySide6.QtGui import QFont, QColor, QPainter, QBrush, QPen, QPalette, QPolygonF, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QListWidget,
    QListWidgetItem,
    QFrame,
    QLineEdit,
    QMessageBox,
    QInputDialog,
    QFileDialog,
    QMenu,
    QApplication,
    QAbstractItemView,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QStyle,
    QDialog,
    QFormLayout,
    QSizePolicy,
    QScrollArea,
    QStackedWidget,
)
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine
import three_ps_lcca_gui.core.start_manager as sm
from three_ps_lcca_gui.launcher import report_running_session
from three_ps_lcca_gui.gui.theme import (
    FONT_FAMILY,
    SP2,
    SP3,
    SP4,
    SP5,
    SP6,
    SP8,
    SP10,
    RADIUS_SM,
    RADIUS_MD,
    RADIUS_LG,
    BTN_MD,
    BTN_LG,
    FS_SM,
    FS_SM,
    FS_MD,
    FS_MD,
    FS_MD,
    FS_DISP,
    FW_LIGHT,
    FW_NORMAL,
    FW_MEDIUM,
    FW_SEMIBOLD,
    FW_BOLD,
)
from three_ps_lcca_gui.gui.themes import get_token, theme_manager
from three_ps_lcca_gui.gui.styles import (
    font as _f,
    btn_primary,
    btn_ghost,
    btn_ghost_checkable,
)
from three_ps_lcca_gui.gui.components.settings_dialog import SettingsDialog
from three_ps_lcca_gui.gui.components.sponsors_footer import SponsorsFooter
from three_ps_lcca_gui.gui.components.history_tab import (
    _HomeTabBar, _ComparisonHistoryTab,
)

_GUI_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_ASSETS_DIR = os.path.join(_GUI_DIR, "assets")


# ── Layout constants ──────────────────────────────────────────────────────────
SIDEBAR_W = 76  # fixed sidebar width
CARD_H_NORM = 78  # card height - normal projects
CARD_H_WARN = 90  # card height - crashed / corrupted (extra line)

# ── Helpers ───────────────────────────────────────────────────────────────────


def _relative_time(dt_str: str) -> str:
    """Return a human-friendly relative date string like Word's recent list."""
    if not dt_str:
        return ""
    try:
        dt = datetime.fromisoformat(dt_str[:19])
    except ValueError:
        return dt_str[:10]
    now = datetime.now()
    diff = now - dt
    secs = int(diff.total_seconds())
    if secs < 60:
        return "Just now"
    if secs < 3600:
        m = secs // 60
        return f"{m} min ago" if m > 1 else "1 min ago"
    if secs < 86400:
        h = secs // 3600
        return f"{h} hrs ago" if h > 1 else "1 hr ago"
    if secs < 172800:
        return "Yesterday"
    if secs < 604800:
        d = secs // 86400
        return f"{d} days ago"
    if secs < 2592000:
        w = secs // 604800
        return f"{w} wks ago" if w > 1 else "1 wk ago"
    # Older: show "Mon DD" or "Mon DD, YYYY" if not current year
    fmt = "%b %d" if dt.year == now.year else "%b %d, %Y"
    return dt.strftime(fmt)


def _greeting() -> str:
    """Returns a time-based greeting string (no name)."""
    hour = datetime.now().hour
    if 5 <= hour < 12:
        return "Good Morning"
    elif 12 <= hour < 17:
        return "Good Afternoon"
    elif 17 <= hour < 21:
        return "Good Evening"
    else:
        return "Hello"


def get_status_config(status: str) -> dict:
    """Return dynamic status config resolved from the active theme."""
    configs = {
        "ok": {"label": "OK", "token": "success"},
        "crashed": {"label": "Needs recovery", "token": "danger"},
        "locked": {"label": "Open", "token": "info"},
        "in_use": {"label": "Open", "token": "text_disabled"},
        "corrupted": {"label": "Corrupted", "token": "warning"},
    }
    cfg = configs.get(status, configs["ok"])
    return {"label": cfg["label"], "color": get_token(cfg["token"])}


# ── Sidebar icon nav button ────────────────────────────────────────────────────


class _NavButton(QWidget):
    """Custom-painted sidebar nav button - icon drawn with QPainter for crisp results."""

    clicked = Signal()

    HOME = "home"
    NEW = "new"
    OPEN = "open"
    COMPARE = "compare"
    SETTINGS = "settings"

    def __init__(
        self, icon_type: str, label: str = "", selected: bool = False, parent=None
    ):
        super().__init__(parent)
        self._icon_type = icon_type
        self._label = label
        self._selected = selected
        self._hover = False
        self.setFixedHeight(60)
        self.setCursor(Qt.PointingHandCursor)
        theme_manager().theme_changed.connect(self.update)

    # ── Painting ──────────────────────────────────────────────────────────────

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        cx = w // 2

        # Background
        if self._selected:
            p.fillRect(self.rect(), QColor(get_token("primary", "focus")))
        elif self._hover:
            p.fillRect(self.rect(), self.palette().midlight())

        # Icon & text colour
        if self._selected:
            col = QColor(get_token("primary"))
        elif self._hover:
            col = QColor(get_token("text"))
        else:
            col = QColor(get_token("text_secondary"))

        # Left accent bar for selected
        if self._selected:
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(get_token("primary")))
            p.drawRoundedRect(0, 10, 3, 40, RADIUS_SM, RADIUS_SM)

        pen = QPen(col, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.NoBrush)

        iy = 22  # icon vertical centre
        if self._icon_type == self.HOME:
            self._draw_home(p, cx, iy)
        elif self._icon_type == self.NEW:
            self._draw_new(p, cx, iy)
        elif self._icon_type == self.OPEN:
            self._draw_open(p, cx, iy)
        elif self._icon_type == self.COMPARE:
            self._draw_compare(p, cx, iy)
        elif self._icon_type == self.SETTINGS:
            self._draw_settings(p, cx, iy)

        # Label
        if self._label:
            p.setPen(col)
            weight = FW_SEMIBOLD if self._selected else FW_MEDIUM
            p.setFont(_f(FS_SM, weight))
            p.drawText(QRect(0, 42, w, 14), Qt.AlignCenter, self._label)

        p.end()

    @staticmethod
    def _draw_home(p: QPainter, cx: int, cy: int):
        # Roof
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(cx - 11, cy + 1),
                    QPointF(cx, cy - 10),
                    QPointF(cx + 11, cy + 1),
                ]
            )
        )
        # Left wall
        p.drawLine(QPointF(cx - 9, cy + 1), QPointF(cx - 9, cy + 12))
        # Right wall
        p.drawLine(QPointF(cx + 9, cy + 1), QPointF(cx + 9, cy + 12))
        # Floor
        p.drawLine(QPointF(cx - 9, cy + 12), QPointF(cx + 9, cy + 12))
        # Door
        p.drawRect(QRectF(cx - 3.5, cy + 5, 7, 7))

    @staticmethod
    def _draw_new(p: QPainter, cx: int, cy: int):
        # Page with folded top-right corner
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(cx - 8, cy - 11),
                    QPointF(cx + 3, cy - 11),  # fold notch
                    QPointF(cx + 9, cy - 5),
                    QPointF(cx + 9, cy + 11),
                    QPointF(cx - 8, cy + 11),
                    QPointF(cx - 8, cy - 11),
                ]
            )
        )
        # Fold crease
        p.drawLine(QPointF(cx + 3, cy - 11), QPointF(cx + 3, cy - 5))
        p.drawLine(QPointF(cx + 3, cy - 5), QPointF(cx + 9, cy - 5))

    @staticmethod
    def _draw_open(p: QPainter, cx: int, cy: int):
        # Folder body
        p.drawRect(QRectF(cx - 11, cy - 2, 22, 13))
        # Folder tab (top-left)
        p.drawPolyline(
            QPolygonF(
                [
                    QPointF(cx - 11, cy - 2),
                    QPointF(cx - 11, cy - 7),
                    QPointF(cx - 3, cy - 7),
                    QPointF(cx, cy - 2),
                ]
            )
        )

    @staticmethod
    def _draw_compare(p: QPainter, cx: int, cy: int):
        # Two pairs of bars suggesting side-by-side comparison
        # Left pair
        p.drawRect(QRectF(cx - 11, cy - 6, 4, 14))  # tall
        p.drawRect(QRectF(cx - 6,  cy - 1, 4,  9))  # short
        # Right pair
        p.drawRect(QRectF(cx + 2,  cy - 3, 4, 11))  # medium
        p.drawRect(QRectF(cx + 7,  cy - 6, 4, 14))  # tall

    @staticmethod
    def _draw_settings(p: QPainter, cx: int, cy: int):
        import math

        # Gear: 8 rectangular teeth + centre hole
        N = 8  # number of teeth
        r_out = 9.0  # tooth tip radius
        r_in = 6.5  # tooth root (valley) radius
        r_hole = 3.5  # centre hole radius
        half_t = math.radians(8)  # half tooth angular width

        pts = []
        for i in range(N):
            base = math.radians(i * 360 / N) - math.pi / 2
            for ang, r in [
                (base - half_t, r_in),
                (base - half_t, r_out),
                (base + half_t, r_out),
                (base + half_t, r_in),
            ]:
                pts.append(QPointF(cx + r * math.cos(ang),
                           cy + r * math.sin(ang)))

        p.drawPolygon(QPolygonF(pts))
        p.drawEllipse(QRectF(cx - r_hole, cy - r_hole, r_hole * 2, r_hole * 2))

    # ── Events ────────────────────────────────────────────────────────────────

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def enterEvent(self, event):
        if not self._selected:
            self._hover = True
            self.update()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if not self._selected:
            self._hover = False
            self.update()
        super().leaveEvent(event)

    def set_selected(self, v: bool):
        self._selected = v
        self._hover = False
        self.update()


# ── Right-panel grid card delegate ────────────────────────────────────────────


class _ResizeFilter(QObject):
    """Calls a callback whenever the watched widget is resized."""
    def __init__(self, callback, parent=None):
        super().__init__(parent)
        self._cb = callback

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Resize:
            self._cb()
        return False



class _OrderedSet:
    """Set that remembers insertion order (used for the comparison selection)."""

    def __init__(self):
        self._d: dict = {}

    def add(self, x):
        self._d[x] = None

    def discard(self, x):
        self._d.pop(x, None)

    def clear(self):
        self._d.clear()

    def __contains__(self, x):
        return x in self._d

    def __len__(self):
        return len(self._d)

    def __iter__(self):
        return iter(self._d)


class _GridCardDelegate(QStyledItemDelegate):
    RADIUS = RADIUS_LG

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mouse_pos    = QPoint(-1, -1)
        self._loading_pid  = None
        self._loading_dots = 0
        self._loading_text = None   # pill label while opening, e.g. "Almost ready"
        self._loading_progress = None  # 0..1 for the progress ring, None = no ring
        self.comparison_mode     = False
        self._comp_selected = _OrderedSet()   # pids selected for comparison, in click order

    def _card_h(self, status: str) -> int:
        return CARD_H_WARN if status in ("crashed", "corrupted") else CARD_H_NORM

    def sizeHint(self, option, index):
        data = index.data(Qt.UserRole)

        grid = self.parent()
        if isinstance(grid, QAbstractItemView):
            view_w = grid.viewport().width()
            view_h = grid.viewport().height()

            # If data is not a dict, it's the empty state item
            if not isinstance(data, dict):
                # Return full viewport height (min 400) so nothing is cut
                return QSize(view_w - 40, max(400, view_h - 40))

            # Regular project cards
            status = data.get("status", "ok")
            cols = min(2, max(1, view_w // 360))
            spacing = grid.spacing()
            margins = grid.viewportMargins()
            net_w = view_w - margins.left() - margins.right() - (spacing * (cols + 1))

            card_w = net_w // cols
            return QSize(card_w, self._card_h(status))

        return QSize(340, 78)

    def paint(self, painter: QPainter, option: QStyleOptionViewItem, index):
        data = index.data(Qt.UserRole)
        if not isinstance(data, dict):
            super().paint(painter, option, index)
            return

        painter.save()
        painter.setRenderHint(QPainter.Antialiasing)

        # Tighter adjustment for "full width" look
        rect = option.rect.adjusted(2, 2, -2, -2)
        pal = option.palette

        is_sel = bool(option.state & QStyle.State_Selected)
        is_hov = bool(option.state & QStyle.State_MouseOver)

        # ── Data ───────────────────────────────────────────────────────────
        name = data.get("display_name") or data.get("project_id") or "Unnamed"
        status = data.get("status", "ok")
        is_pinned = data.get("pinned", False)
        size_kb = data.get("size_kb")
        chunks = data.get("chunk_count")
        text_col = pal.text().color()
        muted_col = pal.placeholderText().color()
        R = rect.right()
        card_h = self._card_h(status)
        is_loading = (
            self._loading_pid is not None
            and data.get("project_id") == self._loading_pid
        )

        # ── Computed vertical anchors ──────────────────────────────────────
        cy = rect.top() + card_h // 2 - 4
        y_title = cy - 8
        y_meta = cy + 8
        y_warn = cy + 22

        # ── Background & Border (Solid, no shadow) ──────────────────────────
        painter.setPen(QPen(QColor(get_token("surface_mid")), 1))
        painter.setBrush(QBrush(pal.base().color()))
        painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

        # ── Loading state - early exit ──────────────────────────────────────
        if is_loading:
            tint = QColor(muted_col)
            tint.setAlpha(18)
            painter.setBrush(QBrush(tint))
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

            dots = "." * (self._loading_dots + 1)
            pill_label = self._loading_text or f"Opening{dots}"
            painter.setFont(_f(FS_SM, FW_MEDIUM))
            progress = self._loading_progress
            ring_d = 12
            ring_space = ring_d + 6 if progress is not None else 0
            pill_h = 22
            pill_w = max(72, painter.fontMetrics().horizontalAdvance(pill_label)
                         + 24 + ring_space)
            pill_x = R - 32 - SP2 - pill_w
            pill_y = rect.top() + (card_h - pill_h) // 2
            pill_rect = QRect(pill_x, pill_y, pill_w, pill_h)
            m = QColor(muted_col)
            m.setAlpha(160)
            painter.setPen(QPen(m, 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(pill_rect, pill_h // 2, pill_h // 2)

            # Progress ring: fills step by step (a spinner would freeze while
            # pages build on the main thread; a ring that pauses looks normal).
            if progress is not None:
                ring = QRectF(pill_x + 10, pill_y + (pill_h - ring_d) / 2,
                              ring_d, ring_d)
                track = QColor(muted_col)
                track.setAlpha(60)
                painter.setPen(QPen(track, 2))
                painter.drawEllipse(ring)
                arc_pen = QPen(QColor(get_token("primary")), 2)
                arc_pen.setCapStyle(Qt.RoundCap)
                painter.setPen(arc_pen)
                painter.drawArc(ring, 90 * 16, -int(360 * 16 * max(0.0, min(1.0, progress))))
                painter.setPen(QPen(m, 1))

            painter.setFont(_f(FS_SM, FW_MEDIUM))
            painter.drawText(pill_rect.adjusted(ring_space, 0, 0, 0),
                             Qt.AlignCenter, pill_label)

            painter.setFont(_f(FS_MD, FW_MEDIUM))
            dim = QColor(text_col)
            dim.setAlpha(100)
            painter.setPen(dim)
            nfm = painter.fontMetrics()
            title_x = rect.left() + SP4
            painter.drawText(
                QPoint(title_x, y_title),
                nfm.elidedText(name, Qt.ElideRight, pill_x - title_x - SP4),
            )
            painter.restore()  # Balanced
            return

        # Semantic surface tint
        tint_token = {
            "locked": "info",
            "crashed": "danger",
            "corrupted": "warning",
        }.get(status)

        if tint_token:
            tint = QColor(get_token(tint_token))
            tint.setAlpha(14)
            painter.setBrush(QBrush(tint))
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

        # Selection / hover tint
        if is_sel:
            tint = QColor(get_token("primary"))
            tint.setAlpha(22)
            painter.setBrush(QBrush(tint))
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
            painter.setPen(QPen(QColor(get_token("primary")), 1.5))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
        elif is_hov:
            tint = QColor(get_token("primary"))
            tint.setAlpha(14)
            painter.setBrush(QBrush(tint))
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)
            painter.setPen(QPen(QColor(get_token("primary")), 1))
            painter.setBrush(Qt.NoBrush)
            painter.drawRoundedRect(rect, self.RADIUS, self.RADIUS)

        # ── Pinned left accent bar ─────────────────────────────────────────
        if is_pinned:
            painter.setPen(Qt.NoPen)
            pin_bar = QColor(get_token("primary"))
            pin_bar.setAlpha(200)
            painter.setBrush(pin_bar)
            painter.drawRoundedRect(
                rect.left() + 1,
                rect.top() + 10,
                3,
                rect.height() - 20,
                RADIUS_SM,
                RADIUS_SM,
            )

        tx = rect.left() + SP4

        # ── Comparison mode: checkbox, no hover controls ───────────────────
        if self.comparison_mode:
            is_locked = (status == "locked")
            pid_here  = data.get("project_id", "")
            checked   = pid_here in self._comp_selected
            cb_size   = 16
            cb_x      = R - cb_size - SP3
            cb_y      = rect.top() + (card_h - cb_size) // 2
            cb_rect   = QRect(cb_x, cb_y, cb_size, cb_size)
            prim      = QColor(get_token("primary"))

            if is_locked:
                # Show the standard Return button even in comparison mode
                pill_label = "Return ›"
                pill_h, pill_w = 16, 64
                pill_x = R - SP4 - pill_w
                pill_y = rect.top() + (card_h - pill_h) // 2
                pill_rect = QRect(pill_x, pill_y, pill_w, pill_h)
                
                painter.setPen(QPen(prim, 1))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(pill_rect, pill_h // 2, pill_h // 2)
                painter.setFont(_f(FS_SM, FW_MEDIUM))
                painter.setPen(prim)
                painter.drawText(pill_rect, Qt.AlignCenter, pill_label)
                right_edge = pill_x - SP2
            elif checked:
                painter.setBrush(QBrush(prim))
                painter.setPen(Qt.NoPen)
                painter.drawRoundedRect(cb_rect, 3, 3)
                painter.setPen(QPen(QColor(get_token("base")), 1.8,
                                    Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
                painter.drawLine(cb_x + 3,  cb_y + 8,  cb_x + 6,  cb_y + 11)
                painter.drawLine(cb_x + 6,  cb_y + 11, cb_x + 13, cb_y + 4)
                right_edge = cb_x - SP2
            else:
                border_col = QColor(prim) if is_hov else QColor(muted_col)
                painter.setPen(QPen(border_col, 1.4))
                painter.setBrush(Qt.NoBrush)
                painter.drawRoundedRect(cb_rect, 3, 3)
                right_edge = cb_x - SP2

        # ── Normal mode: menu + hover controls ────────────────────────────
        else:
            menu_col = QColor(get_token("primary")) if is_sel else QColor(muted_col)
            menu_col.setAlpha(200 if is_hov else 150)
            painter.setPen(menu_col)
            painter.setFont(_f(FS_MD, FW_BOLD))
            painter.drawText(
                QRect(R - 28, rect.top(), 24, card_h),
                Qt.AlignCenter,
                "⋮",
            )

            is_locked = status == "locked"
            is_in_use = status == "in_use"
            is_open_anywhere = is_locked or is_in_use
            show_pill = is_hov or is_open_anywhere

            # ── Star slot ──────────────────────────────────────────────────
            # We always keep the star in a fixed position (R-58) if pinned
            # or hovered to prevent it from jumping.
            show_star = is_hov or is_pinned
            if show_star:
                star_rect   = QRect(R - 58, rect.top(), 26, card_h)
                star_hov    = is_hov and star_rect.contains(self._mouse_pos)
                show_filled = is_pinned or star_hov
                star_col    = QColor(get_token("primary"))
                star_col.setAlpha(220 if show_filled else 130)
                painter.setPen(star_col)
                painter.setFont(_f(FS_MD + 1 if is_hov else FS_MD, FW_NORMAL))
                painter.drawText(star_rect, Qt.AlignCenter,
                                 "★" if show_filled else "☆")

            if show_pill:
                if is_open_anywhere:
                    pill_label = "Return ›"
                    pill_w = 64
                else:
                    pill_label = "Open"
                    pill_w = 56

                pill_h = 22
                pill_x = R - 58 - SP2 - pill_w
                pill_y = rect.top() + (card_h - pill_h) // 2
                pill_rect = QRect(pill_x, pill_y, pill_w, pill_h)
                prim = QColor(get_token("primary"))
                pill_hov = is_hov and pill_rect.contains(self._mouse_pos)
                if pill_hov:
                    painter.setBrush(QBrush(prim))
                    painter.setPen(Qt.NoPen)
                    painter.drawRoundedRect(pill_rect, pill_h // 2, pill_h // 2)
                    painter.setPen(QColor(get_token("base")))
                else:
                    painter.setPen(QPen(prim, 1))
                    painter.setBrush(Qt.NoBrush)
                    painter.drawRoundedRect(pill_rect, pill_h // 2, pill_h // 2)
                    painter.setPen(prim)
                painter.setFont(_f(FS_SM, FW_MEDIUM))
                painter.drawText(pill_rect, Qt.AlignCenter, pill_label)
                right_edge = pill_x - SP2
            else:
                right_edge = (R - 58 - SP2) if show_star else (R - 32)

            dot_token = {
                "locked": "info",
                "crashed": "danger",
                "corrupted": "warning",
            }.get(status)

            if dot_token:
                dot_hex = get_token(dot_token)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(dot_hex))
                painter.drawEllipse(
                    right_edge - 8, rect.top() + (card_h - 7) // 2, 7, 7
                )
                right_edge -= 16

            if is_pinned and not is_hov:
                pass # Handled by fixed slot above

        # ── Title ──────────────────────────────────────────────────────────
        painter.setFont(_f(FS_MD, FW_MEDIUM))
        painter.setPen(text_col)
        nfm = painter.fontMetrics()
        painter.drawText(
            QPoint(tx, y_title),
            nfm.elidedText(name, Qt.ElideRight, right_edge - tx - 4),
        )

        # ── Meta line ─────────────────────────────────────────────────────
        painter.setFont(_f(FS_SM))
        painter.setPen(muted_col)
        meta = []
        if data.get("last_modified"):
            meta.append(_relative_time(data["last_modified"]))
        if size_kb:
            meta.append(f"{size_kb} KB")
        elif chunks:
            meta.append(f"{chunks} chunks")
        painter.drawText(
            QPoint(tx, y_meta),
            "   \u00b7   ".join(m for m in meta if m),
        )

        # ── Status dot for locked/crashed in comparison mode ──────────────
        if self.comparison_mode and status != "ok":
            dot_token = {
                "locked": "info",
                "crashed": "danger",
                "corrupted": "warning",
            }.get(status)
            if dot_token:
                dot_hex = get_token(dot_token)
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(dot_hex))
                painter.drawEllipse(
                    right_edge - 8, rect.top() + (card_h - 7) // 2, 7, 7
                )

        # ── Warning line ──────────────────────────────────────────────────
        if status == "crashed":
            warn_col = QColor(get_token("danger"))
            warn_col.setAlpha(210)
            painter.setPen(warn_col)
            painter.setFont(_f(FS_SM, FW_MEDIUM))
            painter.drawText(
                QPoint(tx, y_warn), "Needs recovery - last save may be incomplete"
            )
        elif status == "corrupted":
            warn_col = QColor(get_token("warning"))
            warn_col.setAlpha(210)
            painter.setPen(warn_col)
            painter.setFont(_f(FS_SM, FW_MEDIUM))
            painter.drawText(
                QPoint(tx, y_warn), "File may be damaged - restore from a checkpoint"
            )

        painter.restore()  # Balanced


class _GridList(QListWidget):
    menu_requested      = Signal(str, QPoint)
    open_requested      = Signal(str)
    pin_toggled         = Signal(str)
    comparison_toggled  = Signal(str, bool)   # (pid, is_now_selected)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.verticalScrollBar().setSingleStep(10)
        theme_manager().theme_changed.connect(self.viewport().update)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.count() == 1:
            it = self.item(0)
            if it and not isinstance(it.data(Qt.UserRole), dict):
                vw = self.viewport().width()
                vh = self.viewport().height()
                it.setSizeHint(QSize(max(200, vw - 40), max(400, vh - 40)))
        # Force re-layout of items to recalculate width from sizeHint
        self.doItemsLayout()

    def mouseMoveEvent(self, event):
        d = self.itemDelegate()
        if hasattr(d, "_mouse_pos"):
            d._mouse_pos = event.pos()
        super().mouseMoveEvent(event)
        index = self.indexAt(event.pos())
        if index.isValid():
            self.update(index)

    def leaveEvent(self, event):
        d = self.itemDelegate()
        if hasattr(d, "_mouse_pos"):
            d._mouse_pos = QPoint(-1, -1)
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        if event.button() in (Qt.RightButton, Qt.LeftButton):
            index = self.indexAt(event.pos())
            if index.isValid():
                item = self.item(index.row())
                data = item.data(Qt.UserRole) if item else None
                if isinstance(data, dict):
                    pid      = data["project_id"]
                    delegate = self.itemDelegate()
                    # ── Comparison mode: toggle checkbox, nothing else ──────
                    if getattr(delegate, "comparison_mode", False):
                        if event.button() == Qt.LeftButton:
                            is_locked = (data.get("status") == "locked")
                            if is_locked:
                                # Allow returning to project even in comparison mode
                                self.open_requested.emit(data["project_id"])
                                return
                            sel = delegate._comp_selected
                            if pid in sel:
                                sel.discard(pid)
                                self.comparison_toggled.emit(pid, False)
                            else:
                                sel.add(pid)
                                self.comparison_toggled.emit(pid, True)
                            self.viewport().update()
                        return
                    # Swallow all clicks on a card that is currently loading
                    if getattr(delegate, "_loading_pid", None) == pid:
                        return
                    gpos = self.viewport().mapToGlobal(event.pos())
                    if event.button() == Qt.RightButton:
                        self.menu_requested.emit(pid, gpos)
                        return
                    # left-click: check hit zones right-to-left
                    # rect = ir.adjusted(2,2,-2,-2), R = rect.right() = ir.right()-2
                    ir = self.visualItemRect(item)
                    R = ir.right() - 2
                    # ⋮ zone: R-28 .. R
                    if QRect(ir.right() - 34, ir.top(), 35, ir.height()).contains(
                        event.pos()
                    ):
                        self.menu_requested.emit(pid, gpos)
                        return
                    # star zone: R-58 .. R-32
                    if QRect(ir.right() - 68, ir.top(), 34, ir.height()).contains(
                        event.pos()
                    ):
                        self.pin_toggled.emit(pid)
                        return
                    # open pill zone: R-118 .. R-66
                    if QRect(ir.right() - 130, ir.top(), 62, ir.height()).contains(
                        event.pos()
                    ):
                        self.open_requested.emit(pid)
                        return
        super().mousePressEvent(event)


# ── Empty state widget ────────────────────────────────────────────────────────


class _EmptyState(QWidget):
    """Designed empty state - logo/icon + heading + subtext + optional CTA."""

    def __init__(
        self,
        heading: str | None,
        subtext: str,
        show_cta: bool = True,
        manager=None,
        parent=None,
    ):
        super().__init__(parent)
        self._manager = manager
        self._logo_widget = None  # QSvgWidget- swapped on theme change
        self._icon_lbl = None
        self._sub_lbl = None
        self._cta = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(SP10, SP10, SP10, SP10)
        layout.setSpacing(SP4)
        layout.setAlignment(Qt.AlignCenter)

        layout.addStretch()

        if not heading:
            # Brand logo- _refresh() swaps the SVG file when dark/light flips
            from three_ps_lcca_gui.gui.themes import is_dark
            logo_file = "logo-3psLCCA-dark.svg" if is_dark() else "logo-3psLCCA-light.svg"
            path = os.path.join(_ASSETS_DIR, "logo", logo_file)

            if os.path.exists(path):
                renderer = QSvgRenderer(path)
                if renderer.isValid():
                    h = 160
                    aspect = renderer.defaultSize().width() / max(1, renderer.defaultSize().height())
                    w = int(h * aspect)
                    self._logo_widget = QSvgWidget(path)
                    self._logo_widget.setFixedSize(w, h)
                    self._logo_widget.setStyleSheet(
                        "background: transparent; border: none;")
                    layout.addWidget(self._logo_widget, 0, Qt.AlignCenter)
                    layout.addSpacing(SP4)
        else:
            self._icon_lbl = QLabel("🗂")
            self._icon_lbl.setFont(_f(FS_DISP + 10, FW_NORMAL))
            self._icon_lbl.setAlignment(Qt.AlignCenter)
            layout.addWidget(self._icon_lbl)

            head_lbl = QLabel(heading)
            head_lbl.setFont(_f(FS_MD, FW_SEMIBOLD))
            head_lbl.setAlignment(Qt.AlignCenter)
            head_lbl.setWordWrap(True)
            layout.addWidget(head_lbl)

        self._sub_lbl = QLabel(subtext)
        self._sub_lbl.setFont(_f(FS_MD))
        self._sub_lbl.setAlignment(Qt.AlignCenter)
        self._sub_lbl.setWordWrap(True)
        layout.addWidget(self._sub_lbl)

        if show_cta and manager:
            layout.addSpacing(SP2)
            self._cta = QPushButton("+ New Project")
            self._cta.setFixedHeight(BTN_MD)
            self._cta.setFixedWidth(180)
            self._cta.setFont(_f(FS_MD, FW_MEDIUM))
            self._cta.setCursor(Qt.PointingHandCursor)
            self._cta.clicked.connect(
                lambda: manager.open_project(is_new=True))
            layout.addWidget(self._cta, 0, Qt.AlignCenter)

        layout.addStretch()

        self._refresh()
        theme_manager().theme_changed.connect(self._refresh)

    def _refresh(self):
        """Reapply all token-based styles. Called on init and on every theme change."""
        from three_ps_lcca_gui.gui.themes import is_dark
        disabled = get_token("text_disabled")

        if self._icon_lbl is not None:
            self._icon_lbl.setStyleSheet(f"color: {disabled};")
        if self._sub_lbl is not None:
            self._sub_lbl.setStyleSheet(f"color: {disabled};")
        if self._cta is not None:
            self._cta.setStyleSheet(btn_primary())
        if self._logo_widget is not None:
            logo_file = "logo-3psLCCA-dark.svg" if is_dark() else "logo-3psLCCA-light.svg"
            path = os.path.join(_ASSETS_DIR, "logo", logo_file)
            if os.path.exists(path):
                self._logo_widget.load(path)


# ── Home page ─────────────────────────────────────────────────────────────────


class HomePage(QWidget):

    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._active_project_id = None
        self._all_projects: list[dict] = []  # merged engine + recent + pinned
        self._open_windows: dict[frozenset, object] = {}  # tracked ComparisonResultWindows
        self._build_ui()

    # ── UI construction ───────────────────────────────────────────────────────

    def _build_ui(self):
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        from three_ps_lcca_gui.gui.components.splash_screen import pump_splash
        root.addWidget(self._make_sidebar())
        root.addWidget(self._make_divider_v())
        pump_splash()

        self._stack = QStackedWidget()
        right_panel = self._make_right_panel()
        pump_splash()
        self._stack.addWidget(right_panel)      # index 0: project grid
        pump_splash()
        # Wire history tab to this home page for window dedup & GC prevention
        self._history_tab.set_picker_panel(self)
        # Seed tab label count on first render
        self._refresh_history_count()
        root.addWidget(self._stack, stretch=1)

    # ── Left sidebar ──────────────────────────────────────────────────────────

    def _make_sidebar(self) -> QWidget:
        sidebar = QWidget()
        sidebar.setFixedWidth(SIDEBAR_W)
        sidebar.setObjectName("homeSidebar")
        sidebar.setStyleSheet("#homeSidebar { background: palette(window); }")

        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(0, SP4, 0, SP4)
        layout.setSpacing(0)

        # ── Home ──────────────────────────────────────────────────────────
        home_btn = _NavButton(_NavButton.HOME, "Home", selected=True)
        home_btn.setToolTip("Home")
        home_btn.clicked.connect(self._switch_to_home)
        self._nav_home = home_btn
        layout.addWidget(home_btn)

        # ── New ───────────────────────────────────────────────────────────
        new_btn = _NavButton(_NavButton.NEW, "New")
        new_btn.setToolTip("New Project")
        new_btn.clicked.connect(lambda: self.manager.open_project(is_new=True))
        layout.addWidget(new_btn)

        # ── Open ──────────────────────────────────────────────────────────
        open_btn = _NavButton(_NavButton.OPEN, "Open")
        open_btn.setToolTip("Open / Import a project file")
        open_btn.clicked.connect(self._load_shared_project)
        layout.addWidget(open_btn)

        if COMPARISON_MODE:
            compare_btn = _NavButton(_NavButton.COMPARE, "Compare")
            compare_btn.setToolTip("Compare Projects")
            compare_btn.clicked.connect(self._switch_to_compare)
            self._nav_compare = compare_btn
            layout.addWidget(compare_btn)

        layout.addStretch()

        # ── Settings (bottom anchor) ───────────────────────────────────────
        settings_btn = _NavButton(_NavButton.SETTINGS, "Settings")
        settings_btn.setToolTip("Settings & Preferences")
        settings_btn.clicked.connect(lambda: self._open_settings())
        layout.addWidget(settings_btn)

        return sidebar

    def _open_settings(self):
        dlg = SettingsDialog(self)
        if dlg.exec() == QDialog.Accepted:
            self._update_greeting()
            self.manager.refresh_all_home_screens()  # rescan if projects folder changed

    def _on_comp_toggle(self, pid: str, selected: bool):
        n = len(self.grid_list.itemDelegate()._comp_selected)
        if n >= 2:
            self._comp_fab.setText(f"Compare {n} Projects  →")
            self._comp_fab.show()
            self._apply_fab_style()
            self._reposition_comp_fab()
        else:
            self._comp_fab.hide()

    def _on_home_compare_clicked(self):
        from three_ps_lcca_gui.gui.components.outputs.comparison_page import (
            ComparisonResultWindow, _read_cache_from_disk, _sm as comp_sm
        )
        from pathlib import Path
        delegate = self.grid_list.itemDelegate()
        pids = list(delegate._comp_selected)
        if len(pids) < 2:
            return

        # Mutual exclusivity: filter out projects that are currently open for editing
        open_pids = [p for p in pids if self.manager.is_project_open(p)]
        if open_pids:
            by_pid = {p["project_id"]: p for p in self._all_projects}
            open_names = [by_pid.get(p, {}).get("display_name", p) for p in open_pids]
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, "Projects Open for Editing",
                "The following projects are currently open and cannot be included in a comparison:\n\n- " +
                "\n- ".join(open_names) +
                "\n\nPlease close them or use the 'Add to Comparison' shortcut from within the project."
            )
            return

        base   = Path(SafeChunkEngine.get_default_base_dir())
        caches = {p: _read_cache_from_disk(base, p) for p in pids}
        caches = {p: c for p, c in caches.items() if c.get("is_valid")}
        if len(caches) < 2:
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.warning(self, "Cannot Compare",
                "Some selected projects no longer have valid analyses.")
            return
        # Resolve display names from the project list
        by_pid = {p["project_id"]: p for p in self._all_projects}
        pid_list  = list(caches.keys())
        name_list = [by_pid.get(p, {}).get("display_name", p) for p in pid_list]

        project_set = frozenset(pid_list)

        # Raise existing window for the same group if already open
        existing = self._open_windows.get(project_set)
        if existing and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return

        win = ComparisonResultWindow(pids=pid_list, names=name_list,
                                     caches=caches, override_ap=0)
        # Store in self._open_windows to keep a Python reference alive
        # and prevent the window from being GC'd before its threads start.
        self._open_windows[project_set] = win
        win.show()

        label = "  ·  ".join(sorted(name_list))
        hist_id = comp_sm.add_comparison(label, pid_list, name_list, 0)
        # A conversion entered in this window is saved on its history entry only
        win.currency_settings_changed.connect(
            lambda s, hid=hist_id: comp_sm.set_comparison_currency(hid, s)
        )
        self._refresh_history_count()
        if self._home_content_stack.currentIndex() == 1:
            self._history_tab.refresh()

        # Clear selection and hide FAB
        delegate._comp_selected.clear()
        self._comp_fab.hide()
        self.grid_list.viewport().update()

    def _switch_to_home(self):
        if hasattr(self, "_nav_home"):
            self._nav_home.set_selected(True)
        if COMPARISON_MODE and hasattr(self, "_nav_compare"):
            self._nav_compare.set_selected(False)
        saved_sort = sm.get_pref("sort_order") or "recent"
        if saved_sort == "compare":
            saved_sort = "recent"
        for btn in self._sort_btns:
            btn.setChecked(btn.property("sort_key") == saved_sort)
        self._on_sort_btn()

    def open_compare_projects(self, preselect_pid: str = None):
        """Switch to Home project grid in Compare sort mode with preselected project."""
        if not COMPARISON_MODE:
            return

        if hasattr(self, "_nav_home"):
            self._nav_home.set_selected(False)
        if hasattr(self, "_nav_compare"):
            self._nav_compare.set_selected(True)

        for btn in self._sort_btns:
            btn.setChecked(btn.property("sort_key") == "compare")

        delegate = self.grid_list.itemDelegate()
        delegate.comparison_mode = True
        delegate._comp_selected.clear()
        if preselect_pid:
            delegate._comp_selected.add(preselect_pid)
        self.grid_list.setSelectionMode(QAbstractItemView.NoSelection)

        # Show tab bar in compare mode, ensure Projects tab (0) is selected
        self._home_tab_bar.show()
        self._tab_bar_sep.show()
        self._home_content_stack.setCurrentIndex(0)
        self._home_tab_bar.set_current(0)
        self._refresh_history_count()

        self._render_grid()

        n = len(delegate._comp_selected)
        if n >= 2:
            self._comp_fab.setText(f"Compare {n} Projects  →")
            self._comp_fab.show()
            self._apply_fab_style()
            self._reposition_comp_fab()
        else:
            self._comp_fab.hide()

        if preselect_pid:
            for i in range(self.grid_list.count()):
                it = self.grid_list.item(i)
                d = it.data(Qt.UserRole)
                if isinstance(d, dict) and d.get("project_id") == preselect_pid:
                    self.grid_list.scrollToItem(it)
                    break

    def switch_to_compare(self, preselect_pid: str = None):
        if not COMPARISON_MODE:
            return
        self.open_compare_projects(preselect_pid=preselect_pid)

    def _switch_to_compare(self):
        self.open_compare_projects()

    # ── Home content-tab switching (Projects / Comparison History) ────────────

    def _on_home_tab_changed(self, idx: int):
        """Switch between Projects page (0) and Comparison History page (1)."""
        self._home_content_stack.setCurrentIndex(idx)
        self._home_tab_bar.set_current(idx)
        if idx == 1:
            self._history_tab.refresh()
        self._refresh_history_count()

    def _refresh_history_count(self):
        """Update the History tab label with the live total comparison count."""
        count = sm.get_comparison_count()
        self._home_tab_bar.update_history_count(count)

    def _is_project_in_comparison(self, pid: str) -> bool:
        for project_set, win in self._open_windows.items():
            if pid in project_set and win.isVisible():
                return True
        return False

    def _safe_open_project(self, pid: str):
        if self._is_project_in_comparison(pid):
            from PySide6.QtWidgets import QMessageBox
            QMessageBox.information(
                self, "Project in Comparison",
                "This project is currently open in a comparison window.\n"
                "Close or finish that comparison before opening the project."
            )
            return
        self.manager.open_project(project_id=pid)

    # ── Right panel ───────────────────────────────────────────────────────────

    def _make_db_banner(self) -> QWidget | None:
        """A warning under the greeting when the user database had to be
        replaced or could not be written (start_manager.db_problem)."""
        sm.get_user_db_path()          # checks the file now if nothing has yet
        if not sm.db_problem:
            return None
        box = QFrame()
        box.setObjectName("warnBox")
        row = QHBoxLayout(box)
        row.setContentsMargins(SP3, SP2, SP3, SP2)
        row.setSpacing(SP2)
        icon = QLabel("!")
        icon.setObjectName("warnIcon")
        row.addWidget(icon, 0, Qt.AlignTop)
        text = QLabel(sm.db_problem)
        text.setObjectName("warnText")
        text.setWordWrap(True)
        row.addWidget(text, 1)
        report = QPushButton("Report a Problem")   # Home has no Help menu
        report.clicked.connect(self._report_db_problem)
        row.addWidget(report, 0, Qt.AlignVCenter)
        holder = QWidget()
        outer = QVBoxLayout(holder)
        outer.setContentsMargins(SP6, SP3, SP6, 0)
        outer.addWidget(box)
        return holder

    def _report_db_problem(self):
        if not report_running_session():
            QMessageBox.information(
                self, "Report a Problem",
                "The report window could not be opened.\n"
                "Please email contact-osdag@fossee.in and describe the problem.")

    def _make_right_panel(self) -> QWidget:
        panel = QWidget()
        self._right_panel = panel
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # ── Greeting bar ──────────────────────────────────────────────────
        greet_bar = QWidget()
        greet_bar.setFixedHeight(96)
        gb = QHBoxLayout(greet_bar)
        gb.setContentsMargins(SP6, 0, SP6, 0)

        self.greeting_lbl = QLabel()
        self.greeting_lbl.setTextFormat(Qt.RichText)
        self.greeting_lbl.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._update_greeting()

        self._greet_timer = QTimer(self)
        self._greet_timer.timeout.connect(self._update_greeting)
        self._greet_timer.start(60_000)

        gb.addWidget(self.greeting_lbl)
        gb.addStretch()

        self.logo_lbl = QLabel()
        gb.addWidget(self.logo_lbl)

        layout.addWidget(greet_bar)
        layout.addWidget(self._hline())

        banner = self._make_db_banner()
        if banner:
            layout.addWidget(banner)

        # ── Toolbar: section label + search + sort ────────────────────────
        toolbar = QWidget()
        toolbar.setFixedHeight(52)
        tl = QHBoxLayout(toolbar)
        tl.setContentsMargins(SP6, 0, SP6, 0)
        tl.setSpacing(SP2)

        self.grid_section_lbl = QLabel("Recent Projects")
        self.grid_section_lbl.setFont(_f(FS_SM, FW_SEMIBOLD))
        self.grid_section_lbl.setStyleSheet(
            f"color: {get_token('text_disabled')}; letter-spacing: 2px;"
        )
        tl.addWidget(self.grid_section_lbl, 0, Qt.AlignVCenter)

        tl.addSpacing(SP4)

        from three_ps_lcca_gui.gui.components.utils.icons import make_icon
        self.refresh_btn = QPushButton()
        self.refresh_btn.setIcon(make_icon("autorenew"))
        self.refresh_btn.setIconSize(QSize(12, 12))
        self.refresh_btn.setFixedSize(28, 28)
        self.refresh_btn.setToolTip("Refresh project list")
        self.refresh_btn.setCursor(Qt.PointingHandCursor)
        self.refresh_btn.clicked.connect(self.refresh_project_list)
        tl.addWidget(self.refresh_btn, 0, Qt.AlignVCenter)

        tl.addStretch()

        self._search_text = ""
        self.search_input = QLineEdit()
        self.search_input.setPlaceholderText("Search projects...")
        self.search_input.setFixedHeight(32)
        self.search_input.setMinimumWidth(80)
        self.search_input.setMaximumWidth(280)
        self.search_input.setSizePolicy(
            QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.search_input.setClearButtonEnabled(True)
        self.search_input.textChanged.connect(self._on_search)
        tl.addWidget(self.search_input, 0, Qt.AlignVCenter)

        tl.addSpacing(SP4)

        # Segmented sort buttons container (Recent / All / Starred / Compare)
        self.sort_container = QFrame()
        self.sort_container.setObjectName("sortSegmentedControl")
        self.sort_container.setFixedHeight(32)
        sc_layout = QHBoxLayout(self.sort_container)
        sc_layout.setContentsMargins(0, 0, 0, 0)
        sc_layout.setSpacing(0)

        self._sort_btns = []
        saved_sort = sm.get_pref("sort_order") or "recent"
        for label, key in [
            ("Recent", "recent"),
            ("All", "name"),
            ("Starred", "pinned"),
            *([("Compare", "compare")] if COMPARISON_MODE else []),
        ]:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setProperty("sort_key", key)
            btn.clicked.connect(self._on_sort_btn)
            btn.setChecked(key == saved_sort)
            sc_layout.addWidget(btn)
            self._sort_btns.append(btn)

        if not any(b.isChecked() for b in self._sort_btns):
            self._sort_btns[0].setChecked(True)

        tl.addWidget(self.sort_container, 0, Qt.AlignVCenter)

        layout.addWidget(toolbar)
        # ── Tab bar: Projects | Comparison History (N) (only shown in Compare mode) ──
        self._home_tab_bar = _HomeTabBar()
        self._home_tab_bar.tab_changed.connect(self._on_home_tab_changed)
        layout.addWidget(self._home_tab_bar)
        self._tab_bar_sep = self._hline()
        layout.addWidget(self._tab_bar_sep)

        # Initially hide tab bar unless compare mode is active
        self._home_tab_bar.hide()
        self._tab_bar_sep.hide()

        # ── Content stack (Projects page / History page) ───────────────────
        self._home_content_stack = QStackedWidget()

        # ── Projects page (index 0): grid + recent comparisons preview ─────
        _projects_page = QWidget()
        _proj_v = QVBoxLayout(_projects_page)
        _proj_v.setContentsMargins(0, 0, 0, 0)
        _proj_v.setSpacing(0)

        # ── Project grid list ─────────────────────────────────────────────
        self.grid_list = _GridList()
        self.grid_list.setItemDelegate(_GridCardDelegate(self.grid_list))
        self.grid_list.setMouseTracking(True)
        self.grid_list.setSelectionMode(QAbstractItemView.SingleSelection)
        self.grid_list.setFrameShape(QFrame.NoFrame)
        self.grid_list.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.grid_list.setViewportMargins(SP8, SP4, SP8, SP4)

        self.grid_list.setViewMode(QListWidget.IconMode)
        self.grid_list.setResizeMode(QListWidget.Adjust)
        self.grid_list.setMovement(QListWidget.Static)
        self.grid_list.setWrapping(True)
        self.grid_list.setSpacing(SP4)

        self.grid_list.setStyleSheet(
            "QListWidget { background: palette(window); border: none; }"
        )
        self.grid_list.itemDoubleClicked.connect(self._open_from_grid)
        self.grid_list.menu_requested.connect(self._show_grid_menu)
        self.grid_list.open_requested.connect(self._safe_open_project)
        self.grid_list.pin_toggled.connect(self._toggle_pin_by_id)
        self.grid_list.comparison_toggled.connect(self._on_comp_toggle)
        # Grid fills the projects page (not the root panel layout directly)
        _proj_v.addWidget(self.grid_list, 1)

        self._home_content_stack.addWidget(_projects_page)   # index 0

        # ── History page (index 1): search + paginated row list ────────────
        self._history_tab = _ComparisonHistoryTab(manager=self.manager)
        self._history_tab.history_changed.connect(self._refresh_history_count)
        self._home_content_stack.addWidget(self._history_tab)  # index 1

        layout.addWidget(self._home_content_stack, stretch=1)

        layout.addWidget(self._hline())
        self.footer = SponsorsFooter()
        layout.addWidget(self.footer)

        self._refresh_styles()
        theme_manager().theme_changed.connect(self._refresh_styles)

        # ── Floating Compare FAB (child of panel, not in layout) ──────────
        self._comp_fab = QPushButton("Compare Selected")
        self._comp_fab.setParent(panel)
        self._comp_fab.setFixedHeight(BTN_LG)
        self._comp_fab.setFont(_f(FS_MD, FW_SEMIBOLD))
        self._comp_fab.setCursor(Qt.PointingHandCursor)
        self._comp_fab.clicked.connect(self._on_home_compare_clicked)
        self._comp_fab.hide()
        self._comp_fab.adjustSize()
        self._apply_fab_style()

        self._panel_resize_filter = _ResizeFilter(self._reposition_comp_fab, panel)
        panel.installEventFilter(self._panel_resize_filter)

        # Ensure tab bar visibility matches saved sort order
        if self._is_compare_mode():
            self._home_tab_bar.show()
            self._tab_bar_sep.show()
        else:
            self._home_tab_bar.hide()
            self._tab_bar_sep.hide()

        return panel

    def _apply_fab_style(self):
        prim   = get_token("primary")
        base   = get_token("base")
        r      = BTN_LG // 2
        hover  = QColor(prim).darker(110).name()
        active = QColor(prim).darker(125).name()
        self._comp_fab.setStyleSheet(
            f"QPushButton {{"
            f"  background: {prim}; color: {base};"
            f"  border-radius: {r}px; border: none;"
            f"  padding: 0 {SP6}px;"
            f"}}"
            f"QPushButton:hover {{ background: {hover}; }}"
            f"QPushButton:pressed {{ background: {active}; }}"
        )

    def _reposition_comp_fab(self):
        if not hasattr(self, "_comp_fab") or not self._comp_fab.isVisible():
            return
        panel = self._right_panel
        self._comp_fab.adjustSize()
        w = self._comp_fab.sizeHint().width() + SP6 * 2
        h = BTN_LG
        self._comp_fab.setFixedSize(w, h)
        footer_h = self.footer.height()
        x = panel.width()  - w - SP8
        y = panel.height() - footer_h - h - SP5
        self._comp_fab.move(x, y)
        self._comp_fab.raise_()

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _set_svg_logo(self, label: QLabel, path: str, height: int):
        """Helper to render a crisp SVG logo into a QLabel with no background."""
        if not os.path.exists(path):
            label.hide()
            return

        label.show()
        label.setStyleSheet("background: transparent; border: none;")
        renderer = QSvgRenderer(path)
        if not renderer.isValid():
            return

        aspect = renderer.defaultSize().width() / max(1, renderer.defaultSize().height())
        width = int(height * aspect)

        pixmap = QPixmap(width * 2, height * 2)  # High DPI
        pixmap.fill(Qt.GlobalColor.transparent)

        painter = QPainter(pixmap)
        renderer.render(painter)
        painter.end()

        label.setPixmap(pixmap)
        label.setFixedSize(width, height)
        label.setScaledContents(True)

    def _set_themed_logo(self, label: QLabel, dark_path: str, light_path: str, height: int, is_dk: bool):
        """Pick dark or light SVG variant based on theme."""
        path = dark_path if is_dk else light_path
        self._set_svg_logo(label, path, height)

    def _refresh_styles(self):
        """Update theme-aware logos and dynamic QSS."""
        from three_ps_lcca_gui.gui.themes import is_dark
        is_dk = is_dark()

        # 1. Main Logo (Always the same file in this case)
        self._set_svg_logo(self.logo_lbl, os.path.join(
            _ASSETS_DIR, "logo", "logo-3psLCCA.svg"), 55)

        # 2. Footer
        if hasattr(self, "footer"):
            self.footer.refresh_theme()

        # 3. Refresh Button
        self.refresh_btn.setStyleSheet(
            f"QPushButton {{ border: 1px solid {get_token('surface_mid')}; border-radius: 14px; "
            f"padding: 0; min-width: 28px; max-width: 28px; min-height: 28px; max-height: 28px; background: transparent; }} "
            f"QPushButton:hover {{ border-color: {get_token('primary')}; background: {get_token('surface')}; }} "
            f"QPushButton:pressed {{ background: {get_token('surface_pressed')}; }}"
        )

        self.grid_section_lbl.setStyleSheet(
            f"color: {get_token('text_disabled')}; letter-spacing: 2px;")

        self.search_input.setStyleSheet(
            f"QLineEdit {{ min-height: 0px; height: 30px; border-radius: {RADIUS_MD}px; border: 1px solid palette(mid); padding: 0 8px; }}"
            f"QLineEdit:focus {{ border: 1px solid {get_token('primary')}; }}"
        )

        # Segmented sort buttons styling
        if hasattr(self, "sort_container"):
            bg_container = get_token("surface")
            border_container = get_token("surface_mid")
            active_bg = get_token("base")
            active_border = get_token("surface_mid")
            text_active = get_token("text")
            text_inactive = get_token("text_secondary")

            self.sort_container.setStyleSheet(
                f"#sortSegmentedControl {{"
                f"  background-color: {bg_container};"
                f"  border: 1px solid {border_container};"
                f"  border-radius: {RADIUS_MD}px;"
                f"  padding: 0px;"
                f"}}"
            )

            btn_style = (
                f"QPushButton {{"
                f"  min-height: 0px;"
                f"  height: 30px;"
                f"  background-color: transparent;"
                f"  border: none;"
                f"  margin: 0px;"
                f"  border-radius: {RADIUS_MD - 1}px;"
                f"  color: {text_inactive};"
                f"  padding: 0 10px;"
                f"  font-family: {FONT_FAMILY};"
                f"  font-size: {FS_MD}pt;"
                f"  font-weight: {FW_MEDIUM};"
                f"}}"
                f"QPushButton:hover:!checked {{"
                f"  color: {text_active};"
                f"}}"
                f"QPushButton:checked {{"
                f"  background-color: {active_bg};"
                f"  border: none;"
                f"  margin: 0px;"
                f"  color: {text_active};"
                f"  font-weight: {FW_SEMIBOLD};"
                f"}}"
            )
            for btn in self._sort_btns:
                btn.setStyleSheet(btn_style)


        if hasattr(self, "_comp_fab"):
            self._apply_fab_style()

        self._update_greeting()

    @staticmethod
    def _hline() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.HLine)
        line.setFrameShadow(QFrame.Plain)
        line.setStyleSheet("color: palette(mid);")
        line.setFixedHeight(1)
        return line

    @staticmethod
    def _make_divider_v() -> QFrame:
        line = QFrame()
        line.setFrameShape(QFrame.VLine)
        line.setFrameShadow(QFrame.Plain)
        line.setStyleSheet("color: palette(mid);")
        line.setFixedWidth(1)
        return line

    def _update_greeting(self):
        profile = sm.get_profile()
        name = profile.get("display_name", "").strip()
        if not name:
            try:
                name = getpass.getuser()
            except Exception:
                name = "User"
            name = name.strip().title() if name else "User"

        greet = _greeting()
        self.greeting_lbl.setText(
            f"<span style='font-size:{FS_MD}pt; font-weight:{FW_LIGHT};'>{greet},&nbsp;</span>"
            f"<span style='font-size:{FS_DISP}pt; font-weight:{FW_BOLD}; color:{get_token('primary')};'>{name}!</span>"
        )

    def _current_sort(self) -> str:
        for btn in self._sort_btns:
            if btn.isChecked():
                return btn.property("sort_key")
        return "recent"

    def _is_compare_mode(self) -> bool:
        return self._current_sort() == "compare"

    def _on_sort_btn(self):
        sender = self.sender()
        if sender in self._sort_btns:
            for btn in self._sort_btns:
                btn.setChecked(btn is sender)
        if not any(btn.isChecked() for btn in self._sort_btns):
            self._sort_btns[0].setChecked(True)
        key = self._current_sort()
        delegate = self.grid_list.itemDelegate()
        if key == "compare":
            if hasattr(self, "_nav_home"):
                self._nav_home.set_selected(False)
            if hasattr(self, "_nav_compare"):
                self._nav_compare.set_selected(True)
            delegate.comparison_mode = True
            delegate._comp_selected.clear()
            self.grid_list.setSelectionMode(QAbstractItemView.NoSelection)
            self._comp_fab.hide()   # hidden until ≥2 selected
            # Show tab bar in compare mode
            self._home_tab_bar.show()
            self._tab_bar_sep.show()
            self._home_content_stack.setCurrentIndex(0)
            self._home_tab_bar.set_current(0)
            self._refresh_history_count()
        else:
            if hasattr(self, "_nav_home"):
                self._nav_home.set_selected(True)
            if hasattr(self, "_nav_compare"):
                self._nav_compare.set_selected(False)
            delegate.comparison_mode = False
            delegate._comp_selected.clear()
            self.grid_list.setSelectionMode(QAbstractItemView.SingleSelection)
            self._comp_fab.hide()
            # Hide tab bar in all other modes (Recent, All, Starred)
            self._home_tab_bar.hide()
            self._tab_bar_sep.hide()
            self._home_content_stack.setCurrentIndex(0)
            self._home_tab_bar.set_current(0)
            sm.set_pref("sort_order", key)
        self._render_grid()

    def _on_search(self, text: str):
        self._search_text = text
        self._render_grid()

    # ── Public API ────────────────────────────────────────────────────────────

    def set_card_loading(self, pid: str):
        delegate = self.grid_list.itemDelegate()
        delegate._loading_pid = pid
        delegate._loading_dots = 0
        delegate._loading_text = None
        delegate._loading_progress = None
        if not hasattr(self, "_loading_timer"):
            self._loading_timer = QTimer(self)
            self._loading_timer.setInterval(600)
            self._loading_timer.timeout.connect(self._tick_loading_dots)
        self._loading_timer.start()
        self.grid_list.viewport().update()

    def _tick_loading_dots(self):
        delegate = self.grid_list.itemDelegate()
        delegate._loading_dots = (delegate._loading_dots + 1) % 3
        self.grid_list.viewport().update()

    def set_card_loading_text(self, text: str, progress: float | None = None):
        """Show the current open step (and a 0..1 progress ring) on the loading
        card and paint it now (the main thread is about to be busy, so a queued
        update would wait)."""
        delegate = self.grid_list.itemDelegate()
        if delegate._loading_pid is None:
            return
        delegate._loading_text = text
        delegate._loading_progress = progress
        if self.grid_list.isVisible():
            self.grid_list.viewport().repaint()

    def clear_card_loading(self):
        if hasattr(self, "_loading_timer"):
            self._loading_timer.stop()
        delegate = self.grid_list.itemDelegate()
        delegate._loading_pid = None
        delegate._loading_dots = 0
        delegate._loading_text = None
        delegate._loading_progress = None
        self.grid_list.viewport().update()

    def set_active_project(self, project_id: str | None):
        self._active_project_id = project_id

    def refresh_project_list(self):
        engine_projects = SafeChunkEngine.list_all_projects()
        by_id: dict[str, dict] = {p["project_id"]
            : dict(p) for p in engine_projects}
        open_windows = {
            win.project_id: win for win in self.manager.windows if win.project_id is not None}
        for pid, win in open_windows.items():
            if pid in by_id:
                # Differentiate between "Open in THIS window" and "Open in OTHER window"
                if pid == self._active_project_id:
                    by_id[pid]["status"] = "locked"
                else:
                    by_id[pid]["status"] = "in_use"

                mem_name = win.controller.active_display_name
                if mem_name:
                    by_id[pid]["display_name"] = mem_name
        for pid, proj in by_id.items():
            if proj.get("status") == "locked" and pid not in open_windows:
                proj["status"] = "in_use"
        recent_map = {r["project_id"]: r for r in sm.get_recent()}
        for pid, rdata in recent_map.items():
            if pid in by_id:
                by_id[pid]["open_count"] = rdata["open_count"]
                by_id[pid]["last_opened_at"] = rdata["last_opened_at"]
        pinned_ids = set(sm.get_pinned())
        for pid in by_id:
            by_id[pid]["pinned"] = pid in pinned_ids
        self._all_projects = list(by_id.values())

        # Explicitly re-apply current sort and filter
        self._render_grid()
        if hasattr(self, "_home_tab_bar"):
            self._refresh_history_count()

    def _render_grid(self):
        self.grid_list.clear()
        sort_key = self._current_sort()
        projects = list(self._all_projects)
        delegate = self.grid_list.itemDelegate()
        comp_selected = getattr(delegate, "_comp_selected", set())
        if sort_key == "compare" and COMPARISON_MODE:
            projects = [p for p in projects
                        if p.get("user_meta", {}).get("fit_for_comparison")
                        or p.get("project_id") in comp_selected]
            projects.sort(key=lambda p: (p.get("display_name") or "").lower())
            self.grid_section_lbl.setText("Ready to Compare")
        elif sort_key == "pinned":
            projects = [p for p in projects if p.get("pinned")]
            self.grid_section_lbl.setText("Starred Projects")
        elif sort_key == "name":
            projects.sort(key=lambda p: (p.get("display_name") or "").lower())
            self.grid_section_lbl.setText("All Projects - A-Z")
        else:
            def get_latest_time(p):
                t1 = p.get("last_opened_at") or ""
                t2 = p.get("last_modified") or ""
                return max(t1, t2)
            projects.sort(key=lambda p: (get_latest_time(p),
                          (p.get("display_name") or "").lower()), reverse=True)
            self.grid_section_lbl.setText("Recent Projects")
        q = getattr(self, "_search_text", "").strip().lower()
        if q:
            projects = [p for p in projects if q in (
                p.get("display_name") or p.get("project_id", "")).lower()]
            raw_q = getattr(self, "_search_text", "").strip()
            self.grid_section_lbl.setText(
                f"Results for \u201c{raw_q}\u201d")
        # ── Handle Empty States ──────────────────────────────────────────
        if not projects:
            item = QListWidgetItem()
            item.setFlags(Qt.NoItemFlags)

            # Use viewport dimensions for the empty state item
            vw = self.grid_list.viewport().width()
            vh = self.grid_list.viewport().height()

            # Use a larger minimum height (450px) to ensure no clipping
            item.setSizeHint(QSize(max(300, vw - 40), max(450, vh - 40)))
            self.grid_list.addItem(item)

            has_any = len(self._all_projects) > 0

            # Logic: Only show the center CTA if we are in 'Recent' view and have 0 projects total
            if sort_key == "compare":
                head = "No projects ready"
                sub = "Run and lock an analysis on at least two projects to compare them."
                show_cta = False
            elif q:
                head = "No matches found"
                sub = f'We couldn\'t find any projects matching "{q}". Try adjusting your search.'
                show_cta = False
            elif sort_key == "pinned":
                head = "Keep your favorites close"
                sub = "Click the star icon \u2606 on any project card to pin it for quick access."
                show_cta = False
            elif sort_key == "name":
                head = "No projects found"
                sub = "There are no projects in your database yet."
                show_cta = has_any == False
            else:
                # This is the default 'Recent' view
                if has_any:
                    head = "No recent projects"
                    sub = "Your most recently opened projects will appear here."
                    show_cta = False
                else:
                    head = None  # Triggers Logo display in _EmptyState
                    sub = "Start your bridge life cycle cost analysis by creating a new project."
                    show_cta = True

            empty = _EmptyState(
                head, sub, show_cta=show_cta, manager=self.manager)
            self.grid_list.setItemWidget(item, empty)
            return

        for p in projects:
            item = QListWidgetItem()
            item.setData(Qt.UserRole, p)
            # Placeholder, delegate handles real size
            item.setSizeHint(QSize(0, 78))
            self.grid_list.addItem(item)

    def _selected_pid_grid(self) -> str | None:
        item = self.grid_list.currentItem()
        data = item.data(Qt.UserRole) if item else None
        return data.get("project_id") if isinstance(data, dict) else None

    def _open_from_grid(self):
        pid = self._selected_pid_grid()
        if pid:
            self._safe_open_project(pid)

    def _show_grid_menu(self, pid: str, pos: QPoint):
        self._show_project_menu(pid, pos)

    def _show_project_menu(self, pid: str, pos: QPoint):
        by_id = {p["project_id"]: p for p in self._all_projects}
        proj = by_id.get(pid, {})
        display = proj.get("display_name") or pid
        is_pin = sm.is_pinned(pid)
        menu = QMenu(self)
        menu.addAction(
            "Open", lambda: self._safe_open_project(pid))
        menu.addSeparator()
        if is_pin:
            menu.addAction("Unpin", lambda: self._toggle_pin(pid, False))
        else:
            menu.addAction("📌 Pin to top", lambda: self._toggle_pin(pid, True))
        menu.addSeparator()
        menu.addAction(
            "Copy Name", lambda: QApplication.clipboard().setText(display))
        menu.addAction("Share",
                       lambda: self._share_project(pid, display))
        menu.addAction("Rename", lambda: self._rename_by_pid(pid, display))
        menu.addAction(
            "Duplicate", lambda: self._duplicate_project(pid, display))
        menu.addAction("Info", lambda: self._show_project_info(pid))
        menu.addSeparator()
        menu.addAction("Delete", lambda: self._delete_pid(pid, display))
        menu.exec(pos)

    def _toggle_pin(self, pid: str, pin: bool):
        if pin:
            sm.pin(pid)
        else:
            sm.unpin(pid)
        self.manager.refresh_all_home_screens()

    def _toggle_pin_by_id(self, pid: str):
        if sm.is_pinned(pid):
            sm.unpin(pid)
        else:
            sm.pin(pid)
        self.manager.refresh_all_home_screens()

    def _delete_pid(self, pid: str, display: str):
        if self.manager.is_project_open(pid) or self._is_project_in_comparison(pid):
            QMessageBox.warning(self, "Cannot Delete", "Close project first.")
            return
        if QMessageBox.warning(self, "Delete Project", f"Delete '{display}'?", QMessageBox.Ok | QMessageBox.Cancel) == QMessageBox.Ok:
            engine, _ = SafeChunkEngine.open(pid)
            if engine:
                engine.delete_project(confirmed=True)
            sm.unpin(pid)
            self.manager.refresh_all_home_screens()

    def _rename_by_pid(self, pid: str, current_name: str):
        if self.manager.is_project_open(pid) or self._is_project_in_comparison(pid):
            QMessageBox.warning(self, "Cannot Rename", "Close project first.")
            return
        new_name, ok = QInputDialog.getText(
            self, "Rename Project", "New name:", text=current_name)
        if not ok or not new_name.strip() or new_name == current_name:
            return
        engine, status = SafeChunkEngine.open(pid)
        if status == "SUCCESS" and engine:
            engine.rename(new_name.strip())
            engine.detach()
            self.manager.refresh_all_home_screens()

    def _duplicate_project(self, pid: str, current_name: str):
        """Create a clone of the project with ' - Copy' appended to name."""
        if self.manager.is_project_open(pid) or self._is_project_in_comparison(pid):
            QMessageBox.warning(self, "Cannot Duplicate",
                                "Please close the project before duplicating.")
            return

        new_display_name = f"{current_name} - Copy"
        # Generate a unique ID based on the new name
        timestamp = datetime.now().strftime("%H%M%S")
        new_pid = re.sub(
            r"[^\w\-]", "_", new_display_name)[:30].strip("_") + f"_{timestamp}"

        # 1. Open source to get all data
        src_engine, status = SafeChunkEngine.open(pid)
        if status != "SUCCESS" or not src_engine:
            QMessageBox.warning(self, "Duplicate Failed",
                                "Could not read source project.")
            return

        try:
            # 2. Create target project
            dest_engine, d_status = SafeChunkEngine.new(
                project_id=new_pid, display_name=new_display_name)
            if d_status != "SUCCESS" or not dest_engine:
                QMessageBox.warning(self, "Duplicate Failed",
                                    "Could not create new project entry.")
                src_engine.detach()
                return

            # 3. Clone all chunks and blobs
            # We use the internal engine structures to copy files safely
            src_dir = src_engine.project_path
            dest_dir = dest_engine.project_path

            # Copy chunks and blobs folders
            for sub in ["chunks", "blobs"]:
                s = src_dir / sub
                d = dest_dir / sub
                if s.exists():
                    shutil.copytree(s, d, dirs_exist_ok=True)

            # Finalize: detach both
            src_engine.detach()
            dest_engine.detach()

            # 4. Briefly open the NEW one to update its last_modified timestamp
            # and register it in the recent list so it appears at the top.
            final_engine, _ = SafeChunkEngine.open(new_pid)
            if final_engine:
                sm.record_open(new_pid)
                final_engine.detach()

            self.manager.refresh_all_home_screens()
            QMessageBox.information(
                self, "Success", f"Project duplicated as:\n{new_display_name}")

        except Exception as e:
            QMessageBox.warning(self, "Duplicate Failed",
                                f"Error during copy: {str(e)}")
            if 'src_engine' in locals():
                src_engine.detach()

    def _share_project(self, pid: str, display: str):
        if self.manager.is_project_open(pid) or self._is_project_in_comparison(pid):
            QMessageBox.warning(self, "Cannot Export", "Close project first.")
            return
        
        # Set default directory to Documents
        default_dir = QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation)
        default_path = os.path.join(default_dir, f"{display}.3ps")

        dest, _ = QFileDialog.getSaveFileName(
            self, "Export Project", default_path, "3ps Archive (*.3ps)")
        if not dest:
            return
        engine, status = SafeChunkEngine.open(pid)
        if status == "SUCCESS" and engine:
            zip_name = engine.create_checkpoint(
                label="export", include_blobs=True)
            if zip_name:
                shutil.copy2(str(engine.checkpoint_manual / zip_name), dest)
                QMessageBox.information(
                    self, "Export Complete", f"Exported to:\n{dest}")
            engine.detach()

    def _load_shared_project(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Load Project", "", "3ps Archive (*.3ps *.3psLCCA)")
        if not path:
            return
        try:
            with zipfile.ZipFile(path, "r") as zf:
                # 1. Try to find the original display name
                original_name = "Imported Project"

                # Check version.json (best source for existing archives)
                if "version.json" in zf.namelist():
                    try:
                        ver_data = json.loads(
                            zf.read("version.json").decode("utf-8"))
                        if ver_data.get("display_name"):
                            original_name = ver_data["display_name"]
                    except:
                        pass

                # Fallback to checkpoint_meta.json
                if original_name == "Imported Project":
                    try:
                        meta = json.loads(
                            zf.read("checkpoint_meta.json").decode("utf-8"))
                        original_name = meta.get(
                            "display_name", meta.get("project_id", original_name))
                    except:
                        pass

                # 2. Prepare new identity
                final_display_name = f"{original_name} (imported)"
                project_id = re.sub(
                    r"[^\w\-]", "_", final_display_name)[:40].strip("_")

                # 3. Create and restore
                engine, status = SafeChunkEngine.new(
                    project_id=project_id, display_name=final_display_name)
                if engine:
                    copy = engine.checkpoint_manual / os.path.basename(path)
                    try:
                        shutil.copy2(path, copy)
                        restored = engine.restore_checkpoint(copy.name)
                    except OSError:
                        restored = False
                    if restored:
                        copy.unlink()  # only needed to restore from
                        engine.detach()
                    else:
                        engine.delete_project(confirmed=True)  # made just now and empty: leave nothing behind
                        QMessageBox.warning(
                            self, "Load Failed", f"Could not load the project from:\n{path}")
                    self.manager.refresh_all_home_screens()
                else:
                    QMessageBox.warning(self, "Load Failed", status)
        except Exception as e:
            QMessageBox.warning(self, "Load Failed", str(e))

    def _show_project_info(self, pid: str):
        info = SafeChunkEngine.get_project_info(pid)
        if not info:
            return
        dlg = QDialog(self)
        dlg.setWindowTitle("Project Info")
        dlg.setMinimumWidth(360)
        layout = QVBoxLayout(dlg)
        form = QFormLayout()
        for k, v in [("ID", info.get("project_id")), ("Name", info.get("display_name")), ("Status", info.get("status")),
                     ("Created", info.get("created_at")), ("Modified", info.get("last_modified")), ("Size", f"{info.get('size_kb')} KB")]:
            lbl = QLabel(str(v))
            lbl.setTextInteractionFlags(Qt.TextSelectableByMouse)
            form.addRow(f"{k}:", lbl)
        layout.addLayout(form)
        btn = QPushButton("Close")
        btn.clicked.connect(dlg.accept)
        layout.addWidget(btn)
        dlg.exec()
