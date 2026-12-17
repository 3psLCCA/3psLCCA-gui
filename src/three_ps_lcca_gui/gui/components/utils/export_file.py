"""One way to export a file, shared by every simple export in the app.

    export_file(parent, "Export Results as JSON", "project_results.json",
                "JSON Files (*.json)", lambda path, _filter: write_json(path))

The save dialog opens in Documents with the suggested name. write(path, filter)
makes the file. If it returns a path (str or PathLike: the file it really
wrote, an extension added), that is the saved file; anything else (None, a
count from an export helper) is ignored and the chosen path is used. Then
"Saved <name>" with View (show_saved), or "Export Failed" with the error if
write raised. Nothing happens on Cancel.

Not used by the report PDF (it compiles in the background) or the tamper key
export (its dialog carries a security note).
"""
import os
from pathlib import Path

from PySide6.QtCore import QStandardPaths
from PySide6.QtWidgets import QFileDialog, QMessageBox

from three_ps_lcca_gui.gui.components.snackbar import show_saved


def documents_path(name: str) -> str:
    """name in the user's Documents folder (a full path stays as it is)."""
    return os.path.join(
        QStandardPaths.writableLocation(QStandardPaths.DocumentsLocation), name)


def export_file(parent, caption, default_name, filters, write, selected_filter="",
                folder=False, on_dialog=False):
    """Ask where to save, write, tell the user. Returns the saved path, or None
    (cancelled or failed). folder and on_dialog go to show_saved: folder=True
    makes View open the folder (a .3ps could start the app again); on_dialog=True
    keeps the message on a dialog that stays open."""
    path, chosen = QFileDialog.getSaveFileName(
        parent, caption, documents_path(default_name), filters, selected_filter)
    if not path:
        return None
    try:
        written = write(path, chosen)
        if isinstance(written, (str, os.PathLike)):  # not a count some writers return
            path = os.fspath(written)
    except Exception as exc:
        QMessageBox.warning(parent, "Export Failed",
                            f"Could not save {Path(path).name}:\n{exc}")
        return None
    show_saved(parent, path, folder=folder, on_dialog=on_dialog)
    return path
