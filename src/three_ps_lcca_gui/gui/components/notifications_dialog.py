"""View > Notifications: the snackbar messages of this session, newest first.

Read-only table (Time | Message), in memory only (see snackbar.history()).
Each entry also keeps its window title (not shown); "Only this project"
keeps the entries whose title matches the window the dialog was opened from.
Built like the app's table pages: TooltipTableMixin table, fit_to_contents,
apply_column_style, in a TableCard inside a scroll area.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QLabel, QScrollArea, QTableWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from three_ps_lcca_gui.gui.assets.themes.column_style import apply_column_style
from three_ps_lcca_gui.gui.components.snackbar import history
from three_ps_lcca_gui.gui.components.utils.table_widgets import (
    TableCard, TooltipTableMixin, fit_to_contents,
)
from three_ps_lcca_gui.gui.theme import SP2, SP3, SP4


class NotificationsTable(TooltipTableMixin, QTableWidget):
    def __init__(self, parent=None):
        super().__init__(0, 2, parent)
        self.setHorizontalHeaderLabels(["Time", "Message"])
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.NoSelection)
        fit_to_contents(self)  # every row shows; the dialog scrolls down
        # widths from the header labels (assets/themes/column_style.py);
        # Message takes the spare width and wraps
        apply_column_style(self, {0: "time", 1: "name"})

    def set_entries(self, entries):
        self.setRowCount(0)
        self.setRowCount(len(entries))
        for row, e in enumerate(entries):
            time_item = QTableWidgetItem(f"{e['time']:%H:%M:%S}")
            time_item.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
            self.setItem(row, 0, time_item)
            self.setItem(row, 1, QTableWidgetItem(e["text"]))


class NotificationsDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Notifications")
        self.setMinimumSize(560, 360)
        self._project = parent.window().windowTitle() if parent else None

        self._only_project = QCheckBox("Only this project")
        self._only_project.setObjectName("notificationsOnlyProject")
        self._only_project.setEnabled(self._project is not None)
        self._only_project.toggled.connect(self._refresh)

        self._table = NotificationsTable()
        card = TableCard(self._table, "Notifications")
        card.count_rows("message")
        card._head.addWidget(self._only_project)  # right end of the card's heading row (after the stretch)
        # empty list: a line in the card instead of a header-only table
        self._empty = QLabel()
        self._empty.setObjectName("notificationsEmpty")  # same look as the importer's empty line
        self._empty.setContentsMargins(SP3, SP2, SP3, SP2)
        card.layout().addWidget(self._empty)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        container = QWidget()
        cl = QVBoxLayout(container)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.addWidget(card)
        cl.addStretch()
        scroll.setWidget(container)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(SP4, SP4, SP4, SP4)
        lay.setSpacing(SP2)
        lay.addWidget(scroll, stretch=1)

        self._refresh()
        self.resize(720, self.sizeHint().height())  # opening width; can be resized

    def _refresh(self):
        entries = history()
        if self._only_project.isChecked():
            entries = [e for e in entries if e["window"] == self._project]
        self._table.set_entries(entries)
        self._table.setVisible(bool(entries))
        self._empty.setVisible(not entries)
        self._empty.setText("No notifications for this project." if self._only_project.isChecked()
                            else "No notifications yet.")
