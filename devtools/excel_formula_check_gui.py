"""
devtools/excel_formula_check_gui.py

Excel Formula Check - window around excel_formula_check.py.

  1. Choose a folder (defaults to material_database/)
  2. Scan: lists every .xlsx with formulas that have no stored value
     (imported as null) or hold an error such as #VALUE!
  3. Recalculate in Excel: opens those files in a hidden Excel,
     recalculates and saves them, then scans again

Run it before the Material Importer's Batch Convert.
"""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QColor, QFont
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from excel_formula_check import (
    FileReport,
    excel_available,
    recalculate_in_excel,
    scan_folder,
)

_BG      = "#1e1e2e"
_BG2     = "#252535"
_BG3     = "#313244"
_SURFACE = "#181825"
_TEXT    = "#cdd6f4"
_DIM     = "#585b70"
_GREEN   = "#a6e3a1"
_YELLOW  = "#f9e2af"
_RED     = "#f38ba8"
_BLUE    = "#89b4fa"
_BORDER  = "#2a2a3e"

_DEFAULT_FOLDER = (Path(__file__).resolve().parent.parent / "src" / "three_ps_lcca_gui"
                   / "gui" / "components" / "structure" / "registry" / "material_database")

_BTN = (
    f"QPushButton {{ background:{_BG3}; color:{_TEXT}; border:1px solid #444;"
    f" border-radius:4px; padding:0 14px; font-size:11px; }}"
    f"QPushButton:hover:enabled {{ background:#45475a; }}"
    f"QPushButton:disabled {{ color:{_DIM}; background:{_BG2}; }}"
)
_PRIMARY = (
    f"QPushButton {{ background:{_BLUE}; color:{_SURFACE}; border:none;"
    f" border-radius:4px; padding:0 16px; font-weight:bold; font-size:11px; }}"
    f"QPushButton:hover:enabled {{ background:#b4d0fa; }}"
    f"QPushButton:disabled {{ background:{_BG3}; color:{_DIM}; }}"
)


class _ScanWorker(QThread):
    progress = Signal(int, int, str)
    done = Signal(list)

    def __init__(self, folder: Path):
        super().__init__()
        self._folder = folder

    def run(self):
        reports = scan_folder(self._folder,
                              lambda i, n, p: self.progress.emit(i, n, p.name))
        self.done.emit(reports)


class _RecalcWorker(QThread):
    progress = Signal(int, int, str, str)   # i, n, file name, error
    done = Signal(int, int)
    failed = Signal(str)

    def __init__(self, files: list[Path]):
        super().__init__()
        self._files = files

    def run(self):
        try:
            ok, fail = recalculate_in_excel(
                self._files, lambda i, n, p, e: self.progress.emit(i, n, str(p), e))
            self.done.emit(ok, fail)
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class ExcelFormulaCheckDialog(QDialog):

    _COLS = ["File", "Saved by", "Formulas", "No stored value", "Errors", "Example"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Excel Formula Check")
        self.setMinimumSize(980, 600)
        self.setStyleSheet(f"QDialog {{ background:{_BG}; }} QLabel {{ color:{_TEXT}; }}")
        self._reports: list[FileReport] = []
        self._worker: QThread | None = None
        self._build_ui()

    # ── UI ──────────────────────────────────────────────────────────────────

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        title = QLabel("Excel Formula Check")
        tf = QFont(); tf.setPointSize(12); tf.setBold(True)
        title.setFont(tf)
        root.addWidget(title)

        info = QLabel(
            "The Material Importer reads the answer Excel stored for each formula; it "
            "does not calculate formulas. Files last saved by a script (openpyxl) have "
            "no stored answers, so those cells are imported as empty. "
            "Recalculate in Excel stores the answers without changing any cell.")
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(info)

        row = QHBoxLayout()
        self._folder = QLineEdit(str(_DEFAULT_FOLDER))
        self._folder.setStyleSheet(
            f"QLineEdit {{ background:{_SURFACE}; color:{_TEXT}; border:1px solid #444;"
            f" border-radius:3px; padding:4px 8px; }}")
        row.addWidget(self._folder, stretch=1)
        browse = QPushButton("Browse...")
        browse.setFixedHeight(30)
        browse.setStyleSheet(_BTN)
        browse.clicked.connect(self._browse)
        row.addWidget(browse)
        self._scan_btn = QPushButton("Scan")
        self._scan_btn.setFixedHeight(30)
        self._scan_btn.setStyleSheet(_PRIMARY)
        self._scan_btn.clicked.connect(self._scan)
        row.addWidget(self._scan_btn)
        root.addLayout(row)

        self._summary = QLabel("")
        self._summary.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(self._summary)

        self._table = QTableWidget(0, len(self._COLS))
        self._table.setHorizontalHeaderLabels(self._COLS)
        self._table.verticalHeader().setVisible(False)
        self._table.setEditTriggers(QTableWidget.NoEditTriggers)
        self._table.setSelectionBehavior(QTableWidget.SelectRows)
        hh = self._table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(len(self._COLS) - 1, QHeaderView.Stretch)
        self._table.setStyleSheet(
            f"QTableWidget {{ background:{_SURFACE}; color:{_TEXT}; border:1px solid {_BORDER};"
            f" gridline-color:{_BORDER}; font-size:11px; }}"
            f"QHeaderView::section {{ background:{_BG2}; color:{_DIM}; border:none;"
            f" border-bottom:1px solid {_BORDER}; padding:4px 8px; font-weight:bold; }}")
        root.addWidget(self._table, stretch=3)

        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setStyleSheet(
            f"QPlainTextEdit {{ background:{_SURFACE}; color:{_DIM}; border:1px solid {_BORDER};"
            f" font-family:Consolas,monospace; font-size:11px; }}")
        root.addWidget(self._log, stretch=1)

        btns = QHBoxLayout()
        self._recalc_btn = QPushButton("Recalculate in Excel")
        self._recalc_btn.setFixedHeight(30)
        self._recalc_btn.setStyleSheet(_PRIMARY)
        self._recalc_btn.setEnabled(False)
        self._recalc_btn.clicked.connect(self._recalculate)
        btns.addWidget(self._recalc_btn)
        can, why = excel_available()
        self._excel_ok = can
        if not can:
            self._recalc_btn.setToolTip(why)
            note = QLabel(why)
            note.setStyleSheet(f"color:{_YELLOW}; font-size:11px;")
            btns.addWidget(note)
        btns.addStretch()
        close = QPushButton("Close")
        close.setFixedHeight(30)
        close.setStyleSheet(_BTN)
        close.clicked.connect(self.close)
        btns.addWidget(close)
        root.addLayout(btns)

    def _browse(self):
        d = QFileDialog.getExistingDirectory(self, "Choose Folder", self._folder.text())
        if d:
            self._folder.setText(d)

    def _log_line(self, text: str, color: str | None = None):
        c = color or _DIM
        self._log.appendHtml(f'<span style="color:{c}">{_esc(text)}</span>')

    def _busy(self, busy: bool):
        self._scan_btn.setEnabled(not busy)
        self._recalc_btn.setEnabled(
            not busy and self._excel_ok and any(r.needs_recalc for r in self._reports))

    # ── Scan ────────────────────────────────────────────────────────────────

    def _scan(self):
        folder = Path(self._folder.text().strip())
        if not folder.is_dir():
            QMessageBox.warning(self, "Folder Not Found", f"This folder does not exist:\n\n{folder}")
            return
        self._busy(True)
        self._summary.setText("Scanning...")
        self._log_line(f"Scanning {folder}")
        self._worker = _ScanWorker(folder)
        self._worker.progress.connect(
            lambda i, n, name: self._summary.setText(f"Scanning {i}/{n}: {name}"))
        self._worker.done.connect(self._on_scanned)
        self._worker.start()

    def _on_scanned(self, reports: list):
        self._worker = None
        self._reports = reports
        folder = Path(self._folder.text().strip())
        bad = [r for r in reports if not r.ok]
        need = sum(r.needs_recalc for r in reports)
        errs = sum(1 for r in reports if r.errors)

        self._table.setRowCount(0)
        for r in bad:
            row = self._table.rowCount()
            self._table.insertRow(row)
            try:
                name = str(r.path.relative_to(folder))
            except ValueError:
                name = str(r.path)
            example = r.read_error or r.no_value_example or r.error_example
            if r.no_value and r.errors:
                example += f"   |   {r.error_example}"
            cells = [name, r.saved_by, str(r.formulas),
                     str(r.no_value) if r.no_value else "",
                     str(r.errors) if r.errors else "", example]
            for col, text in enumerate(cells):
                it = QTableWidgetItem(text)
                if col in (2, 3, 4):
                    it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                if (col == 3 and r.no_value) or (col == 4 and r.errors) or r.read_error:
                    it.setForeground(QColor(_RED))
                self._table.setItem(row, col, it)

        msg = (f"{len(reports)} files scanned  |  {need} need recalculating  |  "
               f"{errs} with error values (fix these in Excel)")
        self._summary.setText(msg)
        self._log_line(msg, _GREEN if not bad else _YELLOW)
        if not reports:
            self._log_line("No .xlsx files found.", _YELLOW)
        self._busy(False)

    # ── Recalculate ─────────────────────────────────────────────────────────

    def _recalculate(self):
        files = [r.path for r in self._reports if r.needs_recalc]
        if not files:
            return
        reply = QMessageBox.question(
            self, "Recalculate in Excel?",
            f"{len(files)} file(s) will be opened in a hidden Excel, recalculated and "
            "saved in place. Cell contents do not change; Excel stores the formula "
            "answers.\n\nClose these files in Excel first. Continue?",
            QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel)
        if reply != QMessageBox.Yes:
            return
        self._busy(True)
        self._log_line(f"Recalculating {len(files)} file(s) in Excel...")
        self._worker = _RecalcWorker(files)
        self._worker.progress.connect(self._on_recalc_progress)
        self._worker.done.connect(self._on_recalc_done)
        self._worker.failed.connect(self._on_recalc_failed)
        self._worker.start()

    def _on_recalc_progress(self, i: int, n: int, path: str, err: str):
        self._summary.setText(f"Recalculating {i}/{n}: {Path(path).name}")
        if err:
            self._log_line(f"[{i}/{n}] could not save {path}: {err}", _RED)

    def _on_recalc_done(self, ok: int, fail: int):
        self._worker = None
        self._log_line(f"Recalculated: {ok} saved, {fail} failed. Scanning again...",
                       _GREEN if not fail else _YELLOW)
        self._scan()

    def _on_recalc_failed(self, msg: str):
        self._worker = None
        self._log_line(f"Excel could not be started: {msg}", _RED)
        self._busy(False)

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            QMessageBox.information(self, "Still Working",
                                    "Please wait until the current step finishes.")
            event.ignore()
            return
        super().closeEvent(event)


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
