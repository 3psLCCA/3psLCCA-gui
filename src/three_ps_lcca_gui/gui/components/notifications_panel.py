"""Notifications panel: slides in from the right over the window, like the
Windows notification panel. Opened by View > Notifications and the snackbar
stack's "+N more".

It floats over the page like the sidebar drawer of a narrow project window
(_SidebarDrawerOverlay): the same area (the page below the menu row, above the
status bar), the same dimmed scrim over the rest of the page. It does not push
the layout. A click on the scrim closes it, as do x and Esc.

One card per message of this session (snackbar.history()), newest first, under
one time heading per group ("Just now", "5 min ago", "14:30"; the exact time is
in the card's tooltip, its HH:MM at the card's bottom left). A card shows up
to 5 lines, the last ending in "... Show more", a link (snackbar.fit_link). The
text is selectable and copies as it was written. A card's action link works
once for Undo-style actions, then shows as done; View on a saved file works
every time. Only the messages of this window are shown (its
project). While the panel is open no snackbar pops up; new messages appear here.

Keyboard: focus goes to x when it opens, Tab stays inside the panel, Up / Down
/ Page Up / Page Down / Home / End scroll, Esc closes, and focus goes back to
where it was.

Glass: the panel is see-through ($surface-glass), so the page shows faintly.
Colours from main.qss (#notificationsPanel, #notificationCard, ...).
"""

from datetime import datetime

import shiboken6

from PySide6.QtCore import QEasingCurve, QEvent, QPoint, QPropertyAnimation, QRect, Qt, QTimer
from PySide6.QtGui import QColor, QGuiApplication, QKeySequence, QPainter, QTextDocument
from PySide6.QtWidgets import (
    QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout,
    QLabel, QMainWindow, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QStatusBar, QVBoxLayout, QWidget,
)

from three_ps_lcca_gui.gui.components import snackbar
from three_ps_lcca_gui.gui.theme import NOTIF_PANEL_W, SP1, SP2, SP3
from three_ps_lcca_gui.gui.themes import is_dark, theme_manager

_SLIDE_MS = 180
_SCRIM = QColor(0, 0, 0, 85)  # same as the sidebar drawer's
_TICK_MS = 30_000  # "Just now" / "2 min ago" stay right while the panel is open


def _when(t, now):
    """Group heading for a message time."""
    secs = (now - t).total_seconds()
    if secs < 60:
        return "Just now"
    if secs < 3600:
        return f"{int(secs // 60)} min ago"
    return f"{t:%H:%M}" if t.date() == now.date() else f"{t:%d %b %H:%M}"


class _TextLabel(QLabel):
    """The message: wrapped, selectable, copies without the break marks;
    cut at SNACKBAR_MAX_LINES with "... Show more" (a link) until expanded."""

    _MORE, _LESS = "more", "less"

    def __init__(self, text, expanded, on_toggle, parent=None):
        super().__init__(parent)
        self._full = text
        self._text = snackbar.breakable(text)
        self._expanded = expanded
        self._width = -1  # width the text was last fitted to
        self.setObjectName("notificationText")
        self.setTextFormat(Qt.RichText)  # for the link; the text is escaped (snackbar.to_html)
        self.setWordWrap(True)
        self.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # width from the card
        self.linkActivated.connect(lambda _href: on_toggle())
        self._set(snackbar.to_html(self._text), False)
        theme_manager().theme_changed.connect(self._refit)  # the link's colour is in the text

    def _refit(self):
        self._width = -1
        self._fit()

    def _set(self, rich, has_link):
        self.setText(rich)
        flags = Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse
        if has_link:
            flags |= Qt.LinksAccessibleByKeyboard  # Tab reaches Show more, Enter opens it
        self.setTextInteractionFlags(flags)

    def set_expanded(self, expanded):
        self._expanded = expanded
        self._refit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self):
        w = self.width()
        if w <= 0 or w == self._width:
            return
        self._width = w
        rich, cut = snackbar.fit_link(self, self._text, w, snackbar.link("Show more", self._MORE))
        if cut and self._expanded:
            rich = snackbar.to_html(self._text) + "&nbsp; " + snackbar.link("Show less", self._LESS)
        self._set(rich, cut)

    # copy: the text as written, without the zero-width spaces
    def _copy(self):
        text = self.selectedText().replace("\xa0", " ")  # the link is written Show&nbsp;more
        for tail in ("Show more", "Show less"):  # a selection to the end takes the link too
            if text.endswith(tail):
                text = text[:-len(tail)].rstrip().rstrip("\u2026").rstrip()
        QGuiApplication.clipboard().setText((text or self._full).replace(snackbar.ZWSP, ""))

    def keyPressEvent(self, event):
        if event.matches(QKeySequence.Copy):
            self._copy()
            event.accept()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("Copy", self._copy)
        doc = QTextDocument()
        doc.setHtml(self.text())
        n = doc.characterCount() - 1  # the shown text's length: a longer selection is refused
        menu.addAction("Select all", lambda: self.setSelection(0, n))
        menu.exec(event.globalPos())


class _Card(QFrame):
    def __init__(self, entry, parent=None):
        super().__init__(parent)
        self.setObjectName("notificationCard")
        self.setToolTip(f"{entry['time']:%H:%M:%S}")
        self._entry = entry
        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP3, SP2, SP3, SP2)
        lay.setSpacing(SP1)

        self._text = _TextLabel(entry["text"], entry.get("expanded", False), self._toggle_more)
        lay.addWidget(self._text)

        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        time = QLabel(f"{entry['time']:%H:%M}")
        time.setObjectName("notificationTime")
        row.addWidget(time)
        row.addStretch()
        self._action = None
        if entry.get("action"):
            self._action = QPushButton()
            self._action.setObjectName("notificationAction")
            self._action.setCursor(Qt.PointingHandCursor)
            self._action.setAutoDefault(False)
            self._action.clicked.connect(self._run)
            self._set_action_state()
            row.addWidget(self._action)
        lay.addLayout(row)

    def _toggle_more(self):
        self._entry["expanded"] = not self._entry.get("expanded", False)  # kept across refreshes
        self._text.set_expanded(self._entry["expanded"])

    def _set_action_state(self):
        used = self._entry["used"] and self._entry.get("once", True)
        self._action.setText(f"{self._entry['action']} (done)" if used else self._entry["action"])
        self._action.setEnabled(not used)

    def _run(self):
        if self._entry.get("once", True):
            self._entry["used"] = True  # once, like the snackbar's button
            self._set_action_state()  # only this card changes (a message it shows rebuilds the list, focus kept)
        try:
            self._entry["callback"]()
        except RuntimeError:  # what it acted on was closed meanwhile
            pass


class NotificationsPanel(QWidget):
    """The overlay over the window; holds the sliding panel."""

    @classmethod
    def open(cls, window):
        panel = window.findChild(cls, "notificationsOverlay", Qt.FindDirectChildrenOnly)
        (panel or cls(window)).slide_in()

    @classmethod
    def toggle(cls, window):
        panel = window.findChild(cls, "notificationsOverlay", Qt.FindDirectChildrenOnly)
        if panel is not None and panel.isVisible():
            panel.slide_out()
        else:
            cls.open(window)

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setObjectName("notificationsOverlay")
        self.setAttribute(Qt.WA_NoSystemBackground, True)  # see-through; catches outside clicks
        self.setFocusPolicy(Qt.StrongFocus)  # for Esc
        self._window = window
        self._return_focus = None  # the widget that had focus before opening
        self.hide()

        self._panel = QFrame(self)
        self._panel.setObjectName("notificationsPanel")
        self._shadow = QGraphicsDropShadowEffect(self._panel)
        self._shadow.setBlurRadius(24)
        self._shadow.setOffset(-4, 0)
        self._panel.setGraphicsEffect(self._shadow)
        self._update_shadow()
        theme_manager().theme_changed.connect(self._update_shadow)

        # title and group headings start where the cards' text starts
        text_x = SP3 + SP3  # list margin + card padding

        self._title = QLabel("Notifications")
        self._title.setObjectName("notificationsTitle")
        self._close = QPushButton("×")
        self._close.setObjectName("notificationsClose")
        self._close.setCursor(Qt.PointingHandCursor)
        self._close.setAutoDefault(False)
        self._close.clicked.connect(self.slide_out)
        self._close.setToolTip("Close (Esc)")
        head = QHBoxLayout()
        head.setContentsMargins(text_x, SP2, SP3, 0)  # x lines up with the cards' right edge
        head.addWidget(self._title)
        head.addStretch()
        head.addWidget(self._close)

        self._body = QWidget()
        self._body.setObjectName("notificationsList")
        self._list = QVBoxLayout(self._body)
        self._list.setContentsMargins(SP3, 0, SP3, SP3)
        self._list.setSpacing(SP2)
        self._scroll = QScrollArea()
        self._scroll.setObjectName("notificationsScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)  # keys reach the overlay (scrolling below)
        self._scroll.setWidget(self._body)
        # with the scrollbar showing, it takes the cards' right gap, so both sides match
        self._scroll.verticalScrollBar().rangeChanged.connect(self._fit_right_gap)

        lay = QVBoxLayout(self._panel)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(SP2)
        lay.addLayout(head)
        lay.addWidget(self._scroll, 1)

        self._anim = QPropertyAnimation(self._panel, b"pos", self)
        self._anim.setDuration(_SLIDE_MS)
        self._anim.setEasingCurve(QEasingCurve.OutCubic)
        self._anim.finished.connect(self._slide_done)
        self._anim.valueChanged.connect(self.update)  # the scrim follows the panel
        self._closing = False

        self._tick = QTimer(self)
        self._tick.setInterval(_TICK_MS)
        self._tick.timeout.connect(self._update_headings)
        self._groups = []  # [(heading label, [entries])] as last built
        window.installEventFilter(self)  # follow the window when it resizes

    def _update_shadow(self):
        self._shadow.setColor(QColor(0, 0, 0, 110 if is_dark() else 50))

    def _fit_right_gap(self, _min, maximum):
        bar_w = self._scroll.verticalScrollBar().sizeHint().width()
        right = max(0, SP3 - bar_w) if maximum > 0 else SP3
        m = self._list.contentsMargins()
        if m.right() != right:
            self._list.setContentsMargins(m.left(), m.top(), right, m.bottom())

    # ── showing ───────────────────────────────────────────────────────────
    def _area(self):
        """The page area, where the sidebar drawer sits: a project window's splitter
        (below its menu row); otherwise between the menu bar and the status bar."""
        w = self._window
        sp = getattr(w, "splitter", None)
        if sp is not None and sp.isVisible():
            top = sp.mapTo(w, QPoint(0, 0)).y()
            return top, top + sp.height()
        top, bottom = 0, w.height()
        if isinstance(w, QMainWindow) and w.menuWidget() and w.menuWidget().isVisible():
            top = w.menuWidget().geometry().bottom() + 1
        for sb in w.findChildren(QStatusBar, "", Qt.FindDirectChildrenOnly):
            if sb.isVisible():
                bottom = sb.y()
        return top, bottom

    def _sync(self):
        top, bottom = self._area()
        self.setGeometry(0, top, self._window.width(), max(0, bottom - top))
        pw = min(NOTIF_PANEL_W, self.width())
        self._panel.resize(pw, self.height())
        if self._anim.state() != QPropertyAnimation.Running and not self._closing:
            self._panel.move(self.width() - pw, 0)

    def slide_in(self):
        snackbar._Stack.of(self._window).clear()  # all of them are in the panel
        self._closing = False
        opening = not self.isVisible()
        if opening:  # every opening starts at the top
            self._return_focus = QApplication.focusWidget()
        self.refresh()
        if opening:
            self._scroll.verticalScrollBar().setValue(0)
        self._sync()
        if opening:
            self._panel.move(self.width(), 0)
            self.show()
            self._anim.stop()
            self._anim.setStartValue(QPoint(self.width(), 0))
            self._anim.setEndValue(QPoint(self.width() - self._panel.width(), 0))
            self._anim.start()
            self._tick.start()
        self.raise_()
        self._close.setFocus()

    def slide_out(self):
        if not self.isVisible() or self._closing:
            return
        self._closing = True
        self._tick.stop()
        self._anim.stop()
        self._anim.setStartValue(self._panel.pos())
        self._anim.setEndValue(QPoint(self.width(), 0))
        self._anim.start()

    def _slide_done(self):
        if self._closing:
            self._closing = False
            self.hide()
            back, self._return_focus = self._return_focus, None
            if back is not None and shiboken6.isValid(back) and back.isVisible():
                back.setFocus()

    def refresh(self):
        bar = self._scroll.verticalScrollBar()
        keep = bar.value()  # rebuilding keeps the reader's place
        focus_on = self._focused_card()  # (entry, its action has focus) or None
        while self._list.count():
            item = self._list.takeAt(0)
            if item.widget():
                item.widget().hide()  # gone now, not when it is deleted
                item.widget().deleteLater()
        entries = self._entries()
        self._title.setText(f"Notifications ({len(entries)})" if entries else "Notifications")
        self._groups = []
        for when, group in self._grouped(entries):
            label = QLabel(when)
            label.setObjectName("notificationGroup")
            label.setIndent(SP3)  # starts where the cards' text starts
            self._list.addWidget(label)
            self._groups.append((label, group))
            for e in group:
                card = _Card(e)
                self._list.addWidget(card)
                if focus_on and focus_on[0] is e:  # focus stays on the same card
                    target = card._action if focus_on[1] else card._text
                    if target.isEnabled():
                        target.setFocus()
        if entries:
            self._list.addStretch()
        else:  # in the middle of the list, like Windows' "No new notifications"
            empty = QLabel("No notifications yet.")
            empty.setObjectName("notificationsEmpty")
            empty.setAlignment(Qt.AlignCenter)
            self._list.addStretch()
            self._list.addWidget(empty)
            self._list.addStretch()
        QTimer.singleShot(0, lambda: shiboken6.isValid(bar) and bar.setValue(keep))  # after layout

    def _focused_card(self):
        w = QApplication.focusWidget()
        while w is not None and w is not self._body:
            if isinstance(w, _Card):
                return w._entry, QApplication.focusWidget() is w._action
            w = w.parentWidget()
        return None

    @staticmethod
    def _grouped(entries):
        """[(heading, [entries])], one per time heading, in order."""
        now = datetime.now()
        groups = []
        for e in entries:
            when = _when(e["time"], now)
            if groups and groups[-1][0] == when:
                groups[-1][1].append(e)
            else:
                groups.append((when, [e]))
        return groups

    def _update_headings(self):
        """Every 30 s: only the heading texts change ("Just now" -> "1 min ago"),
        so the cards stay (focus, a text selection, an open right-click menu).
        When groups merge the list is rebuilt, but not while it is being used."""
        groups = self._grouped(self._entries())
        if [g for _, g in groups] == [g for _, g in self._groups]:
            for (label, _), (when, _) in zip(self._groups, groups):
                label.setText(when)
            return
        focus = QApplication.focusWidget()
        if QApplication.activePopupWidget() or (focus is not None and self._body.isAncestorOf(focus)):
            return  # try again at the next tick
        self.refresh()

    def _entries(self):
        key = snackbar.window_key(self._window)  # this window's (project's) messages only
        return [e for e in snackbar.history() if e["window"] == key]

    def paintEvent(self, event):
        """Dim the page beside the panel, like the sidebar drawer."""
        painter = QPainter(self)
        painter.fillRect(QRect(0, 0, max(0, self._panel.x()), self.height()), _SCRIM)
        painter.end()

    # ── keyboard: Tab stays inside, arrows scroll ─────────────────────────
    def focusNextPrevChild(self, next_):
        chain = [w for w in self._panel.findChildren(QWidget)
                 if w.isVisibleTo(self._panel) and w.isEnabled() and w.focusPolicy() & Qt.TabFocus]
        if not chain:
            return True
        cur = QApplication.focusWidget()
        i = chain.index(cur) if cur in chain else -1
        target = chain[(i + (1 if next_ else -1)) % len(chain)]
        target.setFocus(Qt.TabFocusReason if next_ else Qt.BacktabFocusReason)
        self._scroll.ensureWidgetVisible(target)
        return True

    _SCROLL_KEYS = {
        Qt.Key_Up: lambda b: b.setValue(b.value() - b.singleStep()),
        Qt.Key_Down: lambda b: b.setValue(b.value() + b.singleStep()),
        Qt.Key_PageUp: lambda b: b.setValue(b.value() - b.pageStep()),
        Qt.Key_PageDown: lambda b: b.setValue(b.value() + b.pageStep()),
        Qt.Key_Home: lambda b: b.setValue(b.minimum()),
        Qt.Key_End: lambda b: b.setValue(b.maximum()),
    }

    # ── closing: scrim click, Esc, window resize ──────────────────────────
    def mousePressEvent(self, event):
        if not self._panel.geometry().contains(event.position().toPoint()):
            self.slide_out()  # a click outside closes it (and does nothing else)
            event.accept()
        else:
            super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.slide_out()
            event.accept()
        elif event.key() in self._SCROLL_KEYS:
            self._SCROLL_KEYS[event.key()](self._scroll.verticalScrollBar())
            event.accept()
        else:
            super().keyPressEvent(event)

    def eventFilter(self, obj, event):
        if obj is self._window and event.type() == QEvent.Resize and self.isVisible():
            self._sync()
        return False
