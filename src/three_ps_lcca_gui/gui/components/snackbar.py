"""Snackbar: a short message at the bottom-right of a window that hides by itself.

    Snackbar.show_message(window, "Saved")
    Snackbar.show_message(window, "Row deleted", "Undo", on_undo)

Up to 3 show at once, stacked: the newest at the bottom, nearest the corner,
older ones above it. More messages wait their turn, and a "+N more" line on
top of the stack says how many; each comes in as a shown one closes. A message
without an action that is the same as one showing, or the last one waiting, is
not added again (the one showing gets its full time again).

Each message hides after 4 s, or 8 s when it has an action button, so there is
time to click it. The countdown pauses while the mouse is over that bar.
timeout_ms <= 0 keeps the message until the user closes it (x).

The last 20 messages are kept in memory for this session only (history(),
shown in the Notifications panel, notifications_panel.py); nothing is written
to disk. "+N more" and View > Notifications open the panel. While it is open
no snackbar pops up; new messages go into the panel.

Every snackbar is 450 px wide (less in a smaller window), like VS Code's
toasts. The text wraps; past 5 lines it is cut, and the last line ends in
"... Show more", a link (fit_link(), used by the panel too). It expands the
snackbar where it is, up to half the window's height or the room left above
the others (then the text scrolls), with "Show less" at the end. Only one is
expanded at a time; an expanded snackbar stays until it is closed.

It looks like a card of the panel. Colours and corners come from main.qss
(#snackbar, #snackbarText, #snackbarScroll, #snackbarAction, #snackbarClose,
#snackbarOverflow); links (Show more, Show less) are the theme's $primary.
"""

import html
from collections import deque
from itertools import count
from datetime import datetime

import shiboken6

from PySide6.QtCore import QEvent, QObject, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QStatusBar, QWidget,
)

# the panel imports this module too: a module import, used only inside functions, works either way round
from three_ps_lcca_gui.gui.components import notifications_panel
from three_ps_lcca_gui.gui.theme import (
    SNACKBAR_EXPANDED_MAX, SNACKBAR_GAP, SNACKBAR_MARGIN, SNACKBAR_MAX_LINES, SNACKBAR_MAX_SHOWN,
    SNACKBAR_TIMEOUT_ACTION_MS, SNACKBAR_TIMEOUT_MS, SNACKBAR_W, SP2, SP3,
)
from three_ps_lcca_gui.gui.themes import get_token, is_dark, theme_manager

# Last 20 messages, all windows, this session only: never saved, gone when the app closes.
_HISTORY = deque(maxlen=20)


def history():
    """Messages of this session, newest first: dicts with time, text, window
    (window_key() of the window it was shown in), and action / callback / used
    for a message with a button (Open, Undo)."""
    return list(reversed(_HISTORY))


ZWSP = "\u200b"  # zero-width space: lets a long path break; take it out again on copy
_LONG_WORD = 30   # words longer than this (paths, links) may break anywhere


def breakable(text):
    """text with a zero-width space between the letters of very long words, so
    a label can wrap them; ordinary words wrap only at spaces."""
    text = text.strip().replace("\r\n", "\n")
    return "\n".join(" ".join(ZWSP.join(w) if len(w) > _LONG_WORD else w for w in line.split(" "))
                     for line in text.split("\n"))


def to_html(text):
    """Plain text as rich text: names with <...> show as typed, lines kept."""
    return html.escape(text).replace("\n", "<br>")


def link(text, href):
    """An <a> in the theme's colour (built in: refit on a theme change); its words do not wrap apart."""
    return (f'<a href="{href}" style="color:{get_token("primary")}; text-decoration:none;">'
            f'{html.escape(text).replace(" ", "&nbsp;")}</a>')


def fit_link(label, text, width, more, max_lines=SNACKBAR_MAX_LINES):
    """Rich text for label at this width: all of text if it fits max_lines,
    else text cut so that "... " + more (a link()) ends the last line.
    Returns (rich text, cut). text should already be breakable()."""
    probe = QLabel()  # measures like label: same QSS (object name) and font
    probe.setObjectName(label.objectName())
    probe.setTextFormat(Qt.RichText)
    probe.setWordWrap(True)
    probe.ensurePolished()
    probe.setFont(label.font())

    def height(rich):
        probe.setText(rich)
        return probe.heightForWidth(max(1, width))

    full = to_html(text)
    cap = height("<br>".join("x" * max_lines))
    if height(full) <= cap:
        return full, False
    tail = "\u2026&nbsp;" + more
    lo, hi = 0, len(text)
    while lo < hi:  # the longest start of text that fits with the tail
        mid = (lo + hi + 1) // 2
        if height(to_html(text[:mid].rstrip()) + tail) <= cap:
            lo = mid
        else:
            hi = mid - 1
    space = text.rfind(" ", 0, lo)
    if space > 0 and lo - space < 20:
        lo = space  # end on a whole word
    return to_html(text[:lo].rstrip()) + tail, True


_KEYS = count(1)


def window_key(window):
    """A number for this window that stays the same for its whole life (its title
    changes on rename, Save As or import), so the panel can pick its messages."""
    key = window.property("notificationsKey")
    if key is None:
        key = next(_KEYS)
        window.setProperty("notificationsKey", key)
    return key


def _record(text, window, action_text, on_action):
    """Add a message and return its entry; a duplicate without an action only
    moves the time of the last entry forward."""
    win = window_key(window)
    last = _HISTORY[-1] if _HISTORY else None
    if (on_action is None and last and last["callback"] is None
            and last["text"] == text and last["window"] == win):
        last["time"] = datetime.now()
        return last
    entry = {"time": datetime.now(), "text": text, "window": win,
             "action": action_text if on_action else None, "callback": on_action, "used": False}
    _HISTORY.append(entry)
    return entry


class _Stack(QObject):
    """The snackbars of one window: which are shown, which wait, and where they sit."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setObjectName("snackbarStack")
        self._window = window
        self._bars = []  # shown, oldest first
        self._queue = deque()  # (text, action_text, on_action, timeout_ms, entry) waiting their turn
        self._overflow = QPushButton(window)  # "+N more" on top of the stack: opens the panel
        self._overflow.setObjectName("snackbarOverflow")
        self._overflow.setCursor(Qt.PointingHandCursor)
        self._overflow.setFocusPolicy(Qt.NoFocus)
        self._overflow.setAutoDefault(False)
        self._overflow.clicked.connect(lambda: notifications_panel.NotificationsPanel.open(window))
        self._overflow.hide()
        window.installEventFilter(self)  # follow the window when it resizes
        theme_manager().theme_changed.connect(self._on_theme)  # the Show more / Show less link colour

    @classmethod
    def of(cls, window):
        stack = window.findChild(_Stack, "snackbarStack", Qt.FindDirectChildrenOnly)
        return stack or cls(window)

    def add(self, text, action_text, on_action, timeout_ms):
        entry = _record(text, self._window, action_text, on_action)
        panel = self._window.findChild(QWidget, "notificationsOverlay", Qt.FindDirectChildrenOnly)
        if panel is not None and panel.isVisible():
            panel.refresh()  # the panel is open: the message goes there, no snackbar
            return None
        if on_action is None:  # with an action (e.g. Undo for one row) every copy matters
            key = (text, action_text)
            for bar in self._bars:
                if bar.key == key:
                    bar.arm(timeout_ms)  # same as one showing: give it its full time again
                    return bar
            if self._queue and self._queue[-1][:2] == key:
                return None  # already waiting
        self._queue.append((text, action_text, on_action, timeout_ms, entry))
        return self._fill()

    def clear(self):
        """Close every snackbar and drop the waiting ones (the panel opened; all are in it)."""
        self._queue.clear()
        for bar in list(self._bars):
            bar.close_bar()
        self._overflow.hide()

    def closed(self, bar):
        self._bars.remove(bar)
        bar.deleteLater()
        self._fill()

    def _fill(self):
        """Show waiting messages while there is room; returns the last one shown."""
        bar = None
        while self._queue and len(self._bars) < SNACKBAR_MAX_SHOWN:
            bar = Snackbar(self._window, self, *self._queue.popleft())
            self._bars.append(bar)
        self._layout()
        return bar

    def _layout(self):
        w = self._window
        # sit above the status bar (ProjectWindow has one), not on it
        # a window can hold a hidden old status bar too (setStatusBar keeps it), so use the visible one
        bottom = w.height()
        for sb in w.findChildren(QStatusBar, "", Qt.FindDirectChildrenOnly):
            sb.installEventFilter(self)  # the window lays it out after its own resize; once per bar
            if sb.isVisible():
                bottom = sb.y()
        width = min(SNACKBAR_W, max(0, w.width() - 2 * SNACKBAR_MARGIN))
        if self._queue:
            self._overflow.setText(f"+{len(self._queue)} more")
            self._overflow.adjustSize()
        # the others first: the expanded one (at most one) gets the room left above them
        room = bottom - 2 * SNACKBAR_MARGIN
        if self._queue:
            room -= self._overflow.height() + SNACKBAR_GAP
        for bar in self._bars:
            if not bar.expanded:
                bar.fit(width)
                room -= bar.height() + SNACKBAR_GAP
        max_h = min(int(w.height() * SNACKBAR_EXPANDED_MAX), room)
        y = bottom - SNACKBAR_MARGIN
        for bar in reversed(self._bars):  # newest first, nearest the corner
            if bar.expanded:
                bar.fit(width, max_h)
            y -= bar.height()
            bar.move(w.width() - bar.width() - SNACKBAR_MARGIN, y)
            bar.raise_()
            bar.show()
            y -= SNACKBAR_GAP
        if self._queue:
            self._overflow.move(w.width() - self._overflow.width() - SNACKBAR_MARGIN,
                                y - self._overflow.height())
            self._overflow.raise_()
            self._overflow.show()
        else:
            self._overflow.hide()

    def _on_theme(self):
        if not self._bars or not shiboken6.isValid(self._window):
            return
        for bar in self._bars:
            bar.refit()  # new link colour and QSS sizes
        self._layout()

    def eventFilter(self, obj, event):
        # the status bar still sends events while the window is being destroyed
        if not self._bars or not shiboken6.isValid(self._window):
            return False
        if obj is self._window:
            if event.type() == QEvent.Resize:
                self._layout()
        elif isinstance(obj, QStatusBar) and event.type() in (
            QEvent.Move, QEvent.Resize, QEvent.Show, QEvent.Hide
        ):
            self._layout()
        return False


class Snackbar(QFrame):
    """One message in the stack. Create them with Snackbar.show_message()."""

    def __init__(self, window: QWidget, stack: _Stack, text, action_text, on_action, timeout_ms,
                 entry):
        super().__init__(window)
        self.setObjectName("snackbar")
        self.setAttribute(Qt.WA_StyledBackground, True)
        self._stack = stack

        self._text = QLabel()
        self._text.setObjectName("snackbarText")
        self._text.setTextFormat(Qt.RichText)  # for the links; the text is escaped (to_html)
        self._text.setWordWrap(True)
        self._text.setAlignment(Qt.AlignLeft | Qt.AlignTop)
        self._text.setTextInteractionFlags(Qt.LinksAccessibleByMouse)
        self._text.setFocusPolicy(Qt.NoFocus)  # never takes focus from the field being edited
        self._text.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)  # width from fit()
        self._text.linkActivated.connect(self._toggle_more)
        # scrolls only when expanded text is taller than SNACKBAR_EXPANDED_MAX of the window
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("snackbarScroll")
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setWidgetResizable(True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.NoFocus)
        self._scroll.setWidget(self._text)
        self._action = self._make_button("snackbarAction", self._on_action_clicked)
        self._action.setText(action_text or "")
        self._action.setVisible(bool(action_text))
        self._close = self._make_button("snackbarClose", self.close_bar)
        self._close.setText("×")
        self._close.setToolTip("Close")

        lay = QHBoxLayout(self)
        lay.setContentsMargins(SP3, SP2, SP2, SP2)
        lay.setSpacing(SP2)
        lay.addWidget(self._scroll, 1)
        for b in (self._action, self._close):
            lay.addWidget(b, 0, Qt.AlignTop)  # on the first line when the text wraps

        # same shadow as the splash card; QSS cannot draw one
        self._shadow = QGraphicsDropShadowEffect(self)
        self._shadow.setBlurRadius(24)
        self._shadow.setOffset(0, 6)
        self.setGraphicsEffect(self._shadow)
        self._update_shadow()
        theme_manager().theme_changed.connect(self._update_shadow)  # theme switched while it shows

        self.key = (text, action_text)
        self._full_text = breakable(text)
        self._callback = on_action
        self._entry = entry  # its history entry: a used action shows as used in the panel
        self._has_action = bool(action_text)
        self._closed = False
        self.expanded = False  # Show more clicked: full text
        self._pinned = False  # Show more clicked once: stays until closed, a repeat does not re-arm
        self._fit_key = None  # what the text was last fitted to (width, expanded, height cap)
        self._remaining = 0  # ms left when the countdown is paused under the mouse
        self._timer = QTimer(self, singleShot=True, timeout=self.close_bar)
        self.hide()
        self.arm(timeout_ms)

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
    def show_message(cls, parent, text, action_text=None, on_action=None, timeout_ms=None):
        """Show text on parent's window. timeout_ms None: 4 s, or 8 s with an action.
        Returns the snackbar, or None if the message is waiting its turn."""
        return _Stack.of(parent.window()).add(text, action_text, on_action, timeout_ms)

    def arm(self, ms=None):
        """Start the countdown; paused if the mouse is already over the bar."""
        if self._pinned:
            return  # expanded once: stays until closed
        if ms is None:
            ms = SNACKBAR_TIMEOUT_ACTION_MS if self._has_action else SNACKBAR_TIMEOUT_MS
        self._timer.stop()
        self._remaining = 0
        if ms <= 0:
            return  # stays until closed
        if self.underMouse():
            self._remaining = ms  # starts when the mouse leaves
        else:
            self._timer.start(ms)

    def close_bar(self):
        if self._closed:
            return
        self._closed = True
        self._timer.stop()
        self.hide()
        self._stack.closed(self)

    # ── internals ─────────────────────────────────────────────────────────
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
        self._entry["used"] = True  # once: the panel then shows it as done
        self.close_bar()
        if callback:
            callback()

    def _toggle_more(self, href):
        """Show more / Show less: grow or shrink in place (the stack moves the others)."""
        self.expanded = href == "more"
        if self.expanded:
            for other in self._stack._bars:  # one at a time: the stack must fit in the window
                if other is not self:
                    other.expanded = False
        self.arm(0)  # being read: stays until closed
        self._pinned = True
        self._stack._layout()

    def refit(self):
        """Measure again at the next fit() (theme change)."""
        self._fit_key = None

    def fit(self, width, max_h=0):
        """Fixed width; the text wraps, and past SNACKBAR_MAX_LINES it is cut and ends in
        "... Show more". Expanded: all of it, the bar at most max_h high (the stack's
        room), then the text scrolls. Measuring is slow, so a fit like the last one is
        skipped (window resizes call this often)."""
        key = (width, self.expanded, max_h)
        if key == self._fit_key:
            return
        self._fit_key = key
        self.setFixedWidth(width)
        self.ensurePolished()
        self._text.ensurePolished()  # QSS font, so the measuring is right
        lay = self.layout()
        m, f = lay.contentsMargins(), self.contentsMargins()  # layout + frame border/padding
        chrome = m.top() + m.bottom() + f.top() + f.bottom()
        cap = max(self._text.fontMetrics().lineSpacing(), max_h - chrome)  # one line at least
        avail = width - (m.left() + m.right() + f.left() + f.right())
        for w in (self._action, self._close):
            if w.isVisibleTo(self):
                avail -= lay.spacing() + w.sizeHint().width()
        rich, cut = fit_link(self._text, self._full_text, avail, link("Show more", "more"))
        if cut and self.expanded:
            rich = to_html(self._full_text) + "&nbsp; " + link("Show less", "less")
        self._text.setText(rich)
        text_h = self._text.heightForWidth(avail)
        scrolls = self.expanded and text_h > cap
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn if scrolls else Qt.ScrollBarAlwaysOff)
        if not scrolls:
            self._scroll.verticalScrollBar().setValue(0)
        self._scroll.setFixedHeight(cap if scrolls else text_h)
        lay.invalidate()
        self.setFixedHeight(lay.totalSizeHint().height())  # the text's height is fixed just above
