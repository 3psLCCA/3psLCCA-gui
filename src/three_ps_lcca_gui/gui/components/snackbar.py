"""Snackbar: a short message at the bottom-right of a window that hides by itself.

    Snackbar.show_message(window, "Saved")
    Snackbar.show_message(window, "Row deleted", "Undo", on_undo)

One message shows at a time. Messages sent while one is showing wait their
turn, and a counter ("2/10") tells the user how many there are; the close
button (x) moves on to the next one. A message without an action that is the
same as the one showing, or the last one waiting, is not added again.

The countdown pauses while the mouse is over the bar. timeout_ms <= 0 keeps
the message until the user closes it.

The last 20 messages are kept in memory for this session only (history(),
shown by View > Notifications); nothing is written to disk.

A message too long for one line ends in "..." and gets a View button that
opens the full text in a dialog.

Colours and corners come from main.qss (#snackbar, #snackbarCount,
#snackbarText, #snackbarAction, #snackbarMore, #snackbarClose).
"""

from collections import deque
from datetime import datetime

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QMessageBox,
    QPushButton, QStatusBar, QWidget,
)

from three_ps_lcca_gui.gui.theme import SP2, SP3, SP6
from three_ps_lcca_gui.gui.themes import is_dark, theme_manager

_MARGIN = SP6  # gap between the snackbar and the window's bottom and right edges

# Last 20 messages, all windows, this session only: never saved, gone when the app closes.
_HISTORY = deque(maxlen=20)


def history():
    """Messages of this session, newest first: dicts with time, text and window."""
    return list(reversed(_HISTORY))


def _record(text, window, merge):
    """Add a message; a merged duplicate only moves the time of its entry forward."""
    last = _HISTORY[-1] if _HISTORY else None
    if merge and last and last["text"] == text and last["window"] == window.windowTitle():
        last["time"] = datetime.now()
        return
    _HISTORY.append({"time": datetime.now(), "text": text, "window": window.windowTitle()})


class Snackbar(QFrame):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setObjectName("snackbar")
        self.setAttribute(Qt.WA_StyledBackground, True)

        self._count = QLabel(self)
        self._count.setObjectName("snackbarCount")
        self._text = QLabel(self)
        self._text.setObjectName("snackbarText")
        self._text.setTextFormat(Qt.PlainText)  # names with <...> show as typed
        self._more = self._make_button("snackbarMore", self._show_details)
        self._more.setText("View")
        self._action = self._make_button("snackbarAction", self._on_action_clicked)
        self._close = self._make_button("snackbarClose", self._next)
        self._close.setText("\u00d7")
        self._close.setToolTip("Close")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP3, SP2, SP2, SP2)
        lay.setSpacing(SP2)
        lay.addWidget(self._count)
        lay.addWidget(self._text)
        lay.addWidget(self._more)
        lay.addWidget(self._action)
        lay.addWidget(self._close)

        # same shadow as the splash card; QSS cannot draw one
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(24)
        self._shadow.setOffset(0, 6)
        self.setGraphicsEffect(self._shadow)
        self._update_shadow()
        theme_manager().theme_changed.connect(self._update_shadow)  # theme switched while it shows

        self._full_text = ""
        self._callback = None
        self._current_key = None  # (text, action_text) of the message showing
        self._remaining = 0  # ms left when the countdown is paused under the mouse
        self._queue = deque()  # messages waiting their turn
        self._shown = 0  # position of the current message in this run
        self._total = 0  # messages in this run: shown + waiting
        self._timer = QTimer(self, singleShot=True, timeout=self._next)
        parent.installEventFilter(self)  # follow the window when it resizes
        self.hide()

    def _update_shadow(self):
        self._shadow.setColor(QColor(0, 0, 0, 85 if is_dark() else 35))

    def _make_button(self, name, slot):
        b = QPushButton(self)
        b.setObjectName(name)
        b.setCursor(Qt.PointingHandCursor)
        b.setFocusPolicy(Qt.NoFocus)  # never takes focus from the field being edited
        b.setAutoDefault(False)  # Enter in a dialog does not press it
        b.clicked.connect(slot)
        return b

    # ── public ────────────────────────────────────────────────────────────
    @classmethod
    def show_message(cls, parent, text, action_text=None, on_action=None, timeout_ms=4000):
        """Show text on parent's window. One snackbar per window: if a message is
        showing, this one waits its turn and the counter goes up."""
        window = parent.window()
        bar = window.findChild(Snackbar, "snackbar", Qt.FindDirectChildrenOnly)
        if bar is None:
            bar = cls(window)
        _record(text, window, merge=on_action is None)
        if on_action is None:  # with an action (e.g. Undo for one row) every copy matters
            key = (text, action_text)
            if not bar.isHidden() and bar._current_key == key:
                bar._arm(timeout_ms)  # same as the one showing: give it its full time again
                return bar
            if bar._queue and bar._queue[-1][:2] == key:
                return bar  # already waiting
        bar._queue.append((text, action_text, on_action, timeout_ms))
        bar._total += 1
        if bar.isHidden():
            bar._next()
        else:
            bar._reposition()  # counter changed, e.g. 1/2 -> 1/3
        return bar

    # ── internals ─────────────────────────────────────────────────────────
    def _next(self):
        """Show the next waiting message, or hide when there is none."""
        self._timer.stop()
        self._remaining = 0
        if not self._queue:
            self.hide()
            self._current_key = None
            self._shown = self._total = 0  # the next message starts a new run
            return
        self._shown += 1
        self._show(*self._queue.popleft())

    def _show(self, text, action_text, on_action, timeout_ms):
        self._full_text = text
        self._current_key = (text, action_text)
        self._action.setText(action_text or "")
        self._action.setVisible(bool(action_text))
        self._callback = on_action
        self._reposition()
        self.raise_()
        self.show()
        self._arm(timeout_ms)

    def _arm(self, ms):
        """Start the countdown; paused if the mouse is already over the bar."""
        self._timer.stop()
        self._remaining = 0
        if ms <= 0:
            return  # stays until closed
        if self.underMouse():
            self._remaining = ms  # starts when the mouse leaves
        else:
            self._timer.start(ms)

    # pause while the mouse is over the bar, so it does not vanish while being read
    def enterEvent(self, event):
        if self._timer.isActive():
            self._remaining = max(1, self._timer.remainingTime())
            self._timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        if self._remaining:
            self._timer.start(self._remaining)
            self._remaining = 0
        super().leaveEvent(event)

    def _on_action_clicked(self):
        callback = self._callback
        self._next()
        if callback:
            callback()

    def _show_details(self):
        self._timer.stop()  # stays up behind the dialog, so new messages keep waiting their turn
        self._remaining = 0  # and moving the mouse to the dialog does not restart it
        box = QMessageBox(QMessageBox.Information, "Message", self._full_text,
                          QMessageBox.Ok, self.window())
        box.setTextFormat(Qt.PlainText)
        box.setTextInteractionFlags(Qt.TextSelectableByMouse)  # so it can be copied
        box.setAttribute(Qt.WA_DeleteOnClose)
        # open(), not exec(): no nested event loop, and if the window is closed meanwhile
        # the box and this connection go with it, so _next never runs on a deleted bar
        box.finished.connect(self._next)
        box.open()

    def _fit_text(self, max_w):
        """One line of text; if it does not fit in max_w, cut it with "..." and show View."""
        self.ensurePolished()
        self._text.ensurePolished()  # QSS font, so the measuring is right
        lay = self.layout()
        m, f = lay.contentsMargins(), self.contentsMargins()  # layout + frame border/padding
        used = m.left() + m.right() + f.left() + f.right()
        self._count.setText(f"{self._shown}/{self._total}")
        self._count.setVisible(self._total > 1)
        for w in (self._count, self._action, self._close):
            if w.isVisibleTo(self):
                used += lay.spacing() + w.sizeHint().width()

        fm = self._text.fontMetrics()
        one_line = " ".join(self._full_text.split())
        fits = "\n" not in self._full_text.strip() and used + fm.horizontalAdvance(one_line) <= max_w
        self._more.setVisible(not fits)
        if fits:
            self._text.setText(one_line)
        else:
            used += lay.spacing() + self._more.sizeHint().width()
            self._text.setText(fm.elidedText(one_line, Qt.ElideRight, max(0, max_w - used)))

    def _reposition(self):
        p = self.parentWidget()
        max_w = max(0, p.width() - 2 * _MARGIN)
        self.setMaximumWidth(max_w)
        self._fit_text(max_w)
        self.adjustSize()
        # sit above the status bar (ProjectWindow has one), not on it
        # a window can hold a hidden old status bar too (setStatusBar keeps it), so use the visible one
        bottom = p.height()
        for sb in p.findChildren(QStatusBar, "", Qt.FindDirectChildrenOnly):
            sb.installEventFilter(self)  # the window lays it out after its own resize; once per bar
            if sb.isVisible():
                bottom = sb.y()
        self.move(p.width() - self.width() - _MARGIN, bottom - self.height() - _MARGIN)

    def eventFilter(self, obj, event):
        if self.isHidden():
            return False
        if obj is self.parentWidget():
            if event.type() == QEvent.Resize:
                self._reposition()
        elif isinstance(obj, QStatusBar) and event.type() in (
            QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide
        ):
            self._reposition()
        return False
