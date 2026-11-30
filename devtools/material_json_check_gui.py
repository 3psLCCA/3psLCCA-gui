"""
devtools/material_json_check_gui.py

Material JSON Check - window around material_json_check.py.
Checks every SOR JSON file for value types and writes
dev_notes/material_database_summary.md, then shows it.
"""

from __future__ import annotations

from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from material_json_check import DB_ROOT, SUMMARY_PATH, write_summary

_BG      = "#1e1e2e"
_BG3     = "#313244"
_SURFACE = "#181825"
_TEXT    = "#cdd6f4"
_DIM     = "#585b70"
_GREEN   = "#a6e3a1"
_YELLOW  = "#f9e2af"
_RED     = "#f38ba8"
_BLUE    = "#89b4fa"
_BORDER  = "#2a2a3e"


class _Worker(QThread):
    done = Signal(object, str)    # (results, summary text)
    failed = Signal(str)

    def run(self):
        try:
            results, out = write_summary()
            self.done.emit(results, out.read_text(encoding="utf-8"))
        except Exception as exc:
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class MaterialJsonCheckDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Material JSON Check")
        self.setMinimumSize(820, 600)
        self.setStyleSheet(f"QDialog {{ background:{_BG}; }}")
        self._worker: _Worker | None = None
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        title = QLabel("Material JSON Check")
        tf = QFont(); tf.setPointSize(12); tf.setBold(True)
        title.setFont(tf)
        title.setStyleSheet(f"color:{_TEXT};")
        root.addWidget(title)

        info = QLabel(f"Checks every JSON file under {DB_ROOT.name}/ for value types and "
                      f"writes the summary to dev_notes/{SUMMARY_PATH.name}.")
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(info)

        self._status = QLabel("")
        self._status.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(self._status)

        self._text = QPlainTextEdit()
        self._text.setReadOnly(True)
        self._text.setStyleSheet(
            f"QPlainTextEdit {{ background:{_SURFACE}; color:{_TEXT}; border:1px solid {_BORDER};"
            f" font-family:Consolas,monospace; font-size:11px; padding:6px; }}")
        root.addWidget(self._text, stretch=1)

        row = QHBoxLayout()
        self._run_btn = QPushButton("Check and Write Summary")
        self._run_btn.setFixedHeight(30)
        self._run_btn.setStyleSheet(
            f"QPushButton {{ background:{_BLUE}; color:{_SURFACE}; border:none;"
            f" border-radius:4px; padding:0 16px; font-weight:bold; font-size:11px; }}"
            f"QPushButton:hover:enabled {{ background:#b4d0fa; }}"
            f"QPushButton:disabled {{ background:{_BG3}; color:{_DIM}; }}")
        self._run_btn.clicked.connect(self._run)
        row.addWidget(self._run_btn)
        row.addStretch()
        close = QPushButton("Close")
        close.setFixedHeight(30)
        close.setStyleSheet(
            f"QPushButton {{ background:{_BG3}; color:{_TEXT}; border:none;"
            f" border-radius:4px; padding:0 14px; font-size:11px; }}"
            f"QPushButton:hover {{ background:#44475a; }}")
        close.clicked.connect(self.close)
        row.addWidget(close)
        root.addLayout(row)

        if SUMMARY_PATH.exists():
            self._text.setPlainText(SUMMARY_PATH.read_text(encoding="utf-8"))
            self._status.setText(f"Showing the last summary: {SUMMARY_PATH}")

    def _run(self):
        self._run_btn.setEnabled(False)
        self._status.setText("Checking...")
        self._status.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        self._worker = _Worker()
        self._worker.done.connect(self._on_done)
        self._worker.failed.connect(self._on_failed)
        self._worker.start()

    def _on_done(self, results, text: str):
        self._worker = None
        self._run_btn.setEnabled(True)
        self._text.setPlainText(text)
        bad = sum(1 for r in results if r.problems or r.read_error)
        total = sum(r.materials for r in results)
        self._status.setText(
            f"{len(results)} files, {total} materials, {bad} file(s) with type problems. "
            f"Written to {SUMMARY_PATH}")
        self._status.setStyleSheet(f"color:{_GREEN if not bad else _YELLOW}; font-size:11px;")

    def _on_failed(self, msg: str):
        self._worker = None
        self._run_btn.setEnabled(True)
        self._status.setText(f"Check failed: {msg}")
        self._status.setStyleSheet(f"color:{_RED}; font-size:11px;")

    def closeEvent(self, event):
        if self._worker is not None and self._worker.isRunning():
            self._worker.wait()
        super().closeEvent(event)
