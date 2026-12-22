"""Snackbar: a short message at the bottom-right of a window that hides by itself.

    Snackbar.show_message(window, "Saved")
    Snackbar.show_message(window, "Row deleted", "Undo", on_undo)

Up to 3 show at once, stacked: the newest at the bottom, nearest the corner,
older ones above it. More messages wait their turn, and a "+N more" line on
top of the stack says how many; each comes in as a shown one closes. A message
without an action that is the same as one showing, or the last one waiting, is
not added again (the one showing gets its full time again).

Each message hides after 10 s, with or without an action button, so there is
time to click it. The countdown pauses while the mouse is over that bar.
A shorter timeout_ms is raised to 10 s.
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

It is glass, like the panel: see-through, solid under the mouse. Colours and corners come from main.qss
(#snackbar, #snackbarText, #snackbarScroll, #snackbarAction, #snackbarClose,
#snackbarOverflow); links (Show more, Show less) are the theme's $primary.
kind="success" gives the card the theme's $success border, kind="error" its $danger
border, kind="warning" its $warning (amber) border (#snackbar[kind=...]).

A message from a dialog shows on the window the dialog belongs to (host_window),
so it is in that window's Notifications panel after the dialog closes.
on_dialog=True shows it on the dialog instead (one that stays open, modal: the
window behind it cannot be clicked), still kept in that window's panel. On a
dialog the stack sits above its lowest row of buttons on screen (one in its
lower half), so they stay clickable, if the whole stack fits there (else the
corner). A window too short for the whole stack shows fewer: the oldest wait,
hidden with their countdown paused, under "+N more".

A saved file: show_saved(window, path) says "Saved <name>" with a View button,
so nothing opens unless the user asks for it (see show_saved for what View opens).
"""

import html
from collections import deque
from itertools import count
from datetime import datetime
from pathlib import Path

import shiboken6

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QStatusBar, QWidget,
)

# the panel imports this module too: a module import, used only inside functions, works either way round
from three_ps_lcca_gui.gui.components import notifications_panel
from three_ps_lcca_gui.gui.theme import (
    SNACKBAR_EXPANDED_MAX, SNACKBAR_GAP, SNACKBAR_MARGIN, SNACKBAR_MAX_LINES, SNACKBAR_MAX_SHOWN,
    SNACKBAR_TIMEOUT_ACTION_MS, SNACKBAR_TIMEOUT_MS, SNACKBAR_W, SP2, SP3,
)
from three_ps_lcca_gui.gui.themes import get_token, is_dark, theme_manager
from three_ps_lcca_gui.gui.components.utils.system_open import open_path, show_in_folder

# Last 20 messages, all windows, this session only: never saved, gone when the app closes.
_HISTORY = deque(maxlen=20)


def history():
    """Messages of this session, newest first: dicts with time, text, window
    (window_key() of the window it was shown in), and action / callback / used / once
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


def view_saved(path, parent=None, folder=False):
    """What View on a saved file does: the OS opens it in its default app; when
    the OS has no app for it (Windows says so; macOS and Linux do not) it shows
    in its folder, selected on Windows. folder=True goes to the folder directly
    (a .3ps archive: opening it could start the app again). A file moved or
    deleted since: says so and opens its folder, if that is still there."""
    path = Path(path)
    if path.exists():
        if not folder and open_path(path):
            return
        if show_in_folder(path):
            return
        text = f"Could not open {path}"
    else:
        if path.parent.is_dir():
            open_path(path.parent)
        text = f"{path.name} was moved or deleted"
    if parent is not None and shiboken6.isValid(parent):  # its window may be closed by now
        Snackbar.show_message(parent, text)


def show_saved(parent, path, text=None, folder=False, on_dialog=False):
    """'Saved <file name>' (or text), green border, with View (view_saved).
    Hides after 10 s like the others; View stays in the Notifications panel.
    on_dialog: see Snackbar.show_message."""
    path = Path(path)
    window = host_window(parent)  # parent may be a table rebuilt before View is clicked
    return Snackbar.show_message(parent if on_dialog else window, text or f"Saved {path.name}",
                                 "View", lambda: view_saved(path, window, folder),
                                 kind="success", once=False, on_dialog=on_dialog)


def host_window(widget):
    """The window widget's messages belong to: past any dialog to the window that
    opened it (a dialog closes, its messages would be lost with it)."""
    window = widget.window()
    while isinstance(window, QDialog) and window.parentWidget() is not None:
        window = window.parentWidget().window()
    return window


_KEYS = count(1)


def window_key(window):
    """A number for this window that stays the same for its whole life (its title
    changes on rename, Save As or import), so the panel can pick its messages."""
    key = window.property("notificationsKey")
    if key is None:
        key = next(_KEYS)
        window.setProperty("notificationsKey", key)
    return key


def _record(text, window, action_text, on_action, once=True):
    """Add a message and return its entry; a duplicate without an action only
    moves the time of the last entry forward."""
    win = window_key(window)
    last = _HISTORY[-1] if _HISTORY else None
    if (on_action is None and last and last["callback"] is None
            and last["text"] == text and last["window"] == win):
        last["time"] = datetime.now()
        return last
    entry = {"time": datetime.now(), "text": text, "window": win,
             "action": action_text if on_action else None, "callback": on_action,
             "used": False, "once": once}
    _HISTORY.append(entry)
    return entry


class _Stack(QObject):
    """The snackbars of one window: which are shown, which wait, and where they sit."""

    def __init__(self, window: QWidget):
        super().__init__(window)
        self.setObjectName("snackbarStack")
        self._window = window
        self._bars = []  # shown, oldest first
        self._queue = deque()  # (text, action_text, on_action, timeout_ms, entry, kind) waiting their turn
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

    def add(self, text, action_text, on_action, timeout_ms, kind=None, once=True,
            record_window=None):
        """record_window: whose Notifications panel keeps it (default: this window)."""
        entry = _record(text, record_window or self._window, action_text, on_action, once=once)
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
        self._queue.append((text, action_text, on_action, timeout_ms, entry, kind))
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
        for bar in self._bars:
            if not bar.expanded:
                bar.fit(width)
        # the whole stack, with a margin above and below: above a dialog's buttons, so
        # they can still be clicked; else in the corner; else fewer bars at once (the
        # oldest wait their turn under "+N more")
        shown = list(self._bars)
        row_top = self._button_row_top() if isinstance(w, QDialog) and shown else bottom
        while True:
            need = self._stack_height(shown) + 2 * SNACKBAR_MARGIN
            if row_top < bottom and row_top >= need:
                bottom = row_top
                break
            if bottom >= need:
                break
            parkable = [b for b in shown if not b.expanded]  # not the one being read
            if len(shown) < 2 or not parkable:
                break  # a window too short for even one bar: it shows anyway
            shown.remove(parkable[0])  # the oldest
        for bar in self._bars:
            bar.set_parked(bar not in shown)
        waiting = len(self._queue) + len(self._bars) - len(shown)
        # the others first: the expanded one (at most one) gets the room left above them
        room = bottom - 2 * SNACKBAR_MARGIN
        if waiting:
            room -= self._overflow.height() + SNACKBAR_GAP
        for bar in shown:
            if not bar.expanded:
                room -= bar.height() + SNACKBAR_GAP
        max_h = min(int(w.height() * SNACKBAR_EXPANDED_MAX), room)
        y = bottom - SNACKBAR_MARGIN
        for bar in reversed(shown):  # newest first, nearest the corner
            if bar.expanded:
                bar.fit(width, max_h)
            y -= bar.height()
            bar.move(w.width() - bar.width() - SNACKBAR_MARGIN, y)
            bar.raise_()
            bar.show()
            y -= SNACKBAR_GAP
        if waiting:
            self._overflow.move(w.width() - self._overflow.width() - SNACKBAR_MARGIN,
                                y - self._overflow.height())
            self._overflow.raise_()
            self._overflow.show()
        else:
            self._overflow.hide()

    def _stack_height(self, bars):
        """Height of these bars stacked, with "+N more" above them if any wait. An
        expanded bar counts at its least (one line): it shrinks to the room left."""
        waiting = len(self._queue) + len(self._bars) - len(bars)
        if waiting:
            self._overflow.setText(f"+{waiting} more")
            self._overflow.adjustSize()
        h = sum(b.min_height() if b.expanded else b.height() for b in bars)
        h += SNACKBAR_GAP * (len(bars) - 1)
        if waiting:
            h += SNACKBAR_GAP + self._overflow.height()
        return h

    def _on_theme(self):
        if not self._bars or not shiboken6.isValid(self._window):
            return
        for bar in self._bars:
            bar.refit()  # new link colour and QSS sizes
        self._layout()

    def _button_row_top(self):
        """Top of the dialog's lowest row of buttons, if that row is in its lower
        half (its height otherwise, or if it has none)."""
        w = self._window
        rects = []
        for btn in w.findChildren(QPushButton):
            # not in a dialog open on top of this one (a confirmation)
            if not btn.isVisible() or btn is self._overflow or btn.window() is not w:
                continue
            rect = QRect(btn.mapTo(w, QPoint(0, 0)), btn.size())
            owner = btn.parentWidget()
            while owner is not w and not isinstance(owner, Snackbar):
                rect &= QRect(owner.mapTo(w, QPoint(0, 0)), owner.size())  # scrolled out of view: empty
                owner = owner.parentWidget()
            rect &= w.rect()
            if owner is w and not rect.isEmpty():  # not a snackbar's own View or x
                rects.append(rect)
        if not rects:
            return w.height()
        lowest = max(rects, key=lambda r: r.bottom())
        top = min(r.top() for r in rects if r.bottom() >= lowest.top())
        return top if top >= w.height() // 2 else w.height()  # buttons only at the top: the corner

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
                 entry, kind=None):
        super().__init__(window)
        self.setObjectName("snackbar")
        if kind:
            self.setProperty("kind", kind)  # #snackbar[kind="success"] in main.qss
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
        self._margins = (SP3, SP2, SP2, SP2)
        lay.setContentsMargins(*self._margins)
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
        self._min_h = None  # QSS min-height, read once before the first setFixedHeight replaces it
        self._remaining = 0  # ms left when the countdown is paused under the mouse or parked
        self._parked = False  # hidden while the window is too short for the stack (set_parked)
        self._least_h = 0  # one line high (min_height), measured in fit()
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
    def show_message(cls, parent, text, action_text=None, on_action=None, timeout_ms=None,
                     kind=None, once=True, on_dialog=False):
        """Show text on parent's window (host_window: past any dialog).
        timeout_ms None: 10 s, with or without an action.
        kind "success": green border, "error": red border, "warning": amber border. once: disable and mark "(done)" in the panel
        after the button is clicked. on_dialog: show it on parent's own window (a
        dialog that stays open) but keep it in host_window's panel. Returns the
        snackbar, or None if the message is waiting its turn."""
        host = host_window(parent)
        shown_on = parent.window() if on_dialog else host
        return _Stack.of(shown_on).add(text, action_text, on_action, timeout_ms, kind,
                                       once=once, record_window=host)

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
        ms = max(ms, SNACKBAR_TIMEOUT_MS)  # never shorter than the default
        if self.underMouse() or self._parked:
            self._remaining = ms  # starts when the mouse leaves, or when it shows again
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
        if self._remaining and not self._parked:  # hidden under the mouse: stays paused
            self._timer.start(self._remaining)
            self._remaining = 0
        super().leaveEvent(event)

    def _on_action_clicked(self):
        callback = self._callback
        if self._entry.get("once", True):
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

    def min_height(self):
        """The least it can be: one line (expanded text then scrolls). Known after fit()."""
        return self._least_h or self.height()

    def set_parked(self, parked):
        """Parked: hidden, its countdown paused, while the window is too short for the
        whole stack; it shows again when there is room (a bar closes, a resize)."""
        if parked == self._parked:
            return
        self._parked = parked
        if parked:
            if self._timer.isActive():
                self._remaining = max(1, self._timer.remainingTime())
                self._timer.stop()
            self.hide()
        elif self._remaining and not self._pinned:
            self._timer.start(self._remaining)  # _layout shows it
            self._remaining = 0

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
        if self._min_h is None:
            self._min_h = self.minimumHeight()
        lay = self.layout()
        lay.setContentsMargins(*self._margins)  # without the centring space of the last fit
        m, f = lay.contentsMargins(), self.contentsMargins()  # layout + frame border/padding
        chrome = m.top() + m.bottom() + f.top() + f.bottom()
        line = self._text.fontMetrics().lineSpacing()
        cap = max(line, max_h - chrome)  # one line at least
        buttons = [b.sizeHint().height() for b in (self._action, self._close) if b.isVisibleTo(self)]
        self._least_h = max(self._min_h, chrome + max([line] + buttons))  # min_height()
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
        h = lay.totalSizeHint().height()  # the text's height is fixed just above
        extra = max(0, self._min_h - h)  # shorter than the QSS min-height: centre the content
        if extra:
            left, top, right, bottom = self._margins
            lay.setContentsMargins(left, top + extra // 2, right, bottom + extra - extra // 2)
        self.setFixedHeight(h + extra)
