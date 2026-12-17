"""
devtools/material_template_gui.py

Material Import Template - save the Excel template users fill and import
(src/three_ps_lcca_gui/gui/assets/templates/material_import_template.py).

Both buttons build the file fresh at the chosen place (no copy is kept):
  Download .xlsx: Excel.
  Export .ods:    OpenDocument (LibreOffice etc.).
"""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

_SRC = Path(__file__).resolve().parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from three_ps_lcca_gui.gui.assets.templates import material_import_template as tpl  # noqa: E402

_BG      = "#1e1e2e"
_BG3     = "#313244"
_SURFACE = "#181825"
_TEXT    = "#cdd6f4"
_DIM     = "#585b70"
_GREEN   = "#a6e3a1"
_RED     = "#f38ba8"
_BLUE    = "#89b4fa"

_PRIMARY = (
    f"QPushButton {{ background:{_BLUE}; color:{_SURFACE}; border:none;"
    f" border-radius:4px; padding:0 16px; font-weight:bold; font-size:11px; }}"
    f"QPushButton:hover:enabled {{ background:#b4d0fa; }}"
)
_BTN = (
    f"QPushButton {{ background:{_BG3}; color:{_TEXT}; border:none;"
    f" border-radius:4px; padding:0 14px; font-size:11px; }}"
    f"QPushButton:hover {{ background:#44475a; }}"
)


class MaterialTemplateDialog(QDialog):

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Material Import Template")
        self.setMinimumWidth(620)
        self.setStyleSheet(f"QDialog {{ background:{_BG}; }}")
        self._build_ui()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 16, 20, 16)
        root.setSpacing(10)

        title = QLabel("Material Import Template")
        tf = QFont(); tf.setPointSize(12); tf.setBold(True)
        title.setFont(tf)
        title.setStyleSheet(f"color:{_TEXT};")
        root.addWidget(title)

        info = QLabel(
            "The template users fill and import on Construction Work Data. "
            "Both buttons build the file fresh at the place you choose; "
            "no copy is kept. Download .xlsx gives an Excel file, Export .ods "
            "an OpenDocument file.")
        info.setWordWrap(True)
        info.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(info)

        self._status = QLabel("")
        self._status.setWordWrap(True)
        self._status.setStyleSheet(f"color:{_DIM}; font-size:11px;")
        root.addWidget(self._status)

        row = QHBoxLayout()
        for label, ext, filt, style in (
            ("Download .xlsx…", ".xlsx", "Excel Files (*.xlsx)", _PRIMARY),
            ("Export .ods…", ".ods", "OpenDocument Spreadsheet (*.ods)", _BTN),
        ):
            b = QPushButton(label)
            b.setFixedHeight(30)
            b.setStyleSheet(style)
            b.clicked.connect(lambda _=False, e=ext, f=filt: self._save(e, f))
            row.addWidget(b)
        row.addStretch()
        close = QPushButton("Close")
        close.setFixedHeight(30)
        close.setStyleSheet(_BTN)
        close.clicked.connect(self.close)
        row.addWidget(close)
        root.addLayout(row)

    def _save(self, ext: str, filt: str):
        start = str(Path.home() / f"material_import_template{ext}")
        path, _ = QFileDialog.getSaveFileName(self, "Save template", start, filt)
        if not path:
            return
        if not path.lower().endswith(ext):
            path += ext
        try:
            out = tpl.save_template(path)
        except Exception as exc:
            self._status.setText(f"Could not save: {type(exc).__name__}: {exc}")
            self._status.setStyleSheet(f"color:{_RED}; font-size:11px;")
            return
        self._status.setText(f"Saved {out}")
        self._status.setStyleSheet(f"color:{_GREEN}; font-size:11px;")
