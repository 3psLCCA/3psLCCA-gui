"""
gui/components/outputs/plots_helper/plot_utils.py

Shared utilities for matplotlib-based chart widgets.
"""

import os
from matplotlib import font_manager as _fm
from matplotlib.backends.backend_qtagg import NavigationToolbar2QT
from PySide6.QtCore import QEvent, QObject
from PySide6.QtWidgets import QApplication, QScrollArea
from three_ps_lcca_gui.gui.theme import FONT_FAMILY
from three_ps_lcca_gui.gui.components.utils.export_file import export_file

def register_ubuntu_fonts():
    """Register Ubuntu TTF fonts with Matplotlib."""
    font_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "..", "assets", "themes", "Ubuntu_font")
    )
    for ttf in ["Ubuntu-Light.ttf", "Ubuntu-Regular.ttf", "Ubuntu-Medium.ttf", "Ubuntu-Bold.ttf"]:
        path = os.path.join(font_dir, ttf)
        if os.path.exists(path):
            _fm.fontManager.addfont(path)

class WheelForwarder(QObject):
    """Forwards wheel events from a child widget to the nearest parent QScrollArea."""
    def eventFilter(self, obj, event):
        if event.type() == QEvent.Wheel:
            parent = obj.parent()
            while parent is not None:
                if isinstance(parent, QScrollArea):
                    QApplication.sendEvent(parent.verticalScrollBar(), event)
                    return True
                parent = parent.parent()
        return False

class ChartToolbar(NavigationToolbar2QT):
    """Custom Matplotlib toolbar with fewer items and silenced messages.
    Save works like a table export: Documents, the chart's title as the file
    name, "Saved <name>" with View, "Export Failed" on an error."""
    toolitems = [t for t in NavigationToolbar2QT.toolitems
                 if t[0] in ("Home", "Pan", "Zoom", "Save")]

    def __init__(self, canvas, parent=None, title="Chart"):
        self._title = title
        super().__init__(canvas, parent)
        self.setObjectName("chartToolbar")  # styled in main.qss
        # QToolBar sizes its layout margins in its constructor, before this
        # name matches #chartToolbar, and re-reads them only on a StyleChange
        # once polished. Without this a hidden toolbar keeps Qt's default
        # margin and its stack grows 4px.
        self.ensurePolished()
        QApplication.sendEvent(self, QEvent(QEvent.StyleChange))

    def set_message(self, s): pass

    def save_figure(self, *args):
        """The toolbar's Save (replaces matplotlib's dialog in the home folder,
        silent on success)."""
        groups = sorted(self.canvas.get_supported_filetypes_grouped().items())
        filters = [f"{name} ({' '.join('*.' + e for e in exts)})" for name, exts in groups]
        png = next((f for f in filters if "*.png" in f), "")

        def write(path, chosen):
            # some dialogs (not Windows') add none: the chosen filter's ("c.dot name" has none either)
            if os.path.splitext(path)[1][1:].lower() not in self.canvas.get_supported_filetypes():
                exts = chosen.partition("(")[2].rstrip(")").split()  # "PNG (*.png)" -> ["*.png"]
                path += exts[0][1:] if exts else ".png"
            self.canvas.figure.savefig(path)
            return path

        return export_file(
            self, f"Export {self._title}", self._title.lower().replace(" ", "_") + ".png",
            ";;".join(filters), write, selected_filter=png)

def set_stacked(panel, stacked: bool):
    """Narrow card: text panel on top ([stacked="true"] in main.qss)."""
    if panel.property("stacked") != stacked:
        panel.setProperty("stacked", stacked)
        panel.style().unpolish(panel)
        panel.style().polish(panel)
        # QFrame re-reads its border widths only on a StyleChange
        QApplication.sendEvent(panel, QEvent(QEvent.StyleChange))

def currency_note(currency: str) -> str:
    """Standard note for currency units."""
    return f"All values in {currency}"
