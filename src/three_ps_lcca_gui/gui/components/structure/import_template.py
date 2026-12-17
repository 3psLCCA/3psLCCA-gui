"""Save the blank material import template where the user picks.

Shared by the Import button's menu, Project > Export and the Dev menu.
The file is built fresh on every save; no copy is kept anywhere.
"""
from three_ps_lcca_gui.gui.assets.templates.material_import_template import (
    FILE_NAME, save_template)
from three_ps_lcca_gui.gui.components.utils.export_file import export_file

ODS_FILTER = "OpenDocument Spreadsheet (*.ods)"


def download_import_template(parent) -> None:
    def write(path, chosen):
        if not path.lower().endswith((".xlsx", ".ods")):
            path += ".ods" if chosen == ODS_FILTER else ".xlsx"
        return save_template(path)

    export_file(parent, "Save material import template", FILE_NAME,
                f"Excel Files (*.xlsx);;{ODS_FILTER}", write)
