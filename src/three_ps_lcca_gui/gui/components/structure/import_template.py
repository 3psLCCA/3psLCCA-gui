"""Save the blank material import template where the user picks.

Shared by the Import button's menu, Project > Export and the Dev menu.
The file is built fresh on every save; no copy is kept anywhere.
"""
from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFileDialog, QMessageBox

from three_ps_lcca_gui.gui.assets.templates.material_import_template import (
    FILE_NAME, save_template)

ODS_FILTER = "OpenDocument Spreadsheet (*.ods)"


def download_import_template(parent) -> None:
    path, chosen = QFileDialog.getSaveFileName(
        parent, "Save material import template",
        str(Path.home() / FILE_NAME),
        f"Excel Files (*.xlsx);;{ODS_FILTER}")
    if not path:
        return
    if not path.lower().endswith((".xlsx", ".ods")):
        path += ".ods" if chosen == ODS_FILTER else ".xlsx"
    try:
        out = save_template(path)
    except Exception as exc:
        QMessageBox.critical(parent, "Template Error", str(exc))
        return
    btn = QMessageBox.information(
        parent, "Template", f"Saved to:\n{out}",
        QMessageBox.StandardButton.Open | QMessageBox.StandardButton.Ok,
        QMessageBox.StandardButton.Ok)
    if btn == QMessageBox.StandardButton.Open:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(out)))
