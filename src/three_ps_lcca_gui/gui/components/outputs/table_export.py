"""
gui/components/outputs/table_export.py

Shared utilities for exporting table widgets and custom-painted report widgets
to SVG vector graphics and PNG/JPEG images.
"""

import os

from PySide6.QtCore import QPoint, QRect, QSize, Qt
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtSvg import QSvgGenerator
from PySide6.QtWidgets import (
    QMenu,
    QToolButton,
    QWidget,
)

from three_ps_lcca_gui.gui.theme import BTN_SM
from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui.components.utils.export_file import export_file
from three_ps_lcca_gui.gui.components.utils.icons import make_icon


def export_widget_as_image(
    widget: QWidget,
    title: str = "Table Export",
    default_filename: str = "table_export.svg",
    parent: QWidget | None = None,
    format: str = "svg",
) -> str | None:
    """Export any QWidget (table, custom canvas, chart) as SVG vector or PNG/JPEG image.

    Option 4: Uses QSvgGenerator for crisp, scalable vector graphics.
    Falls back to high-resolution QPixmap for raster image formats.
    """
    if not default_filename.endswith((".svg", ".png", ".jpg", ".jpeg")):
        default_filename = f"{default_filename}.svg" if format == "svg" else f"{default_filename}.png"

    def write(file_path, _filter):
        # Determine full content dimensions
        w = max(widget.width(), 800)
        h = max(widget.height(), 400)
        if hasattr(widget, "_total_content_h"):
            h = max(h, getattr(widget, "_total_content_h"))

        if file_path.lower().endswith(".svg"):
            generator = QSvgGenerator()
            generator.setFileName(file_path)
            generator.setSize(QSize(w, h))
            generator.setViewBox(QRect(0, 0, w, h))
            generator.setTitle(title)
            generator.setDescription(f"3psLCCA Export: {title}")
            widget.render(generator)
            del generator  # Flush buffer and release file handle
            if not os.path.isfile(file_path):  # QSvgGenerator does not report a failed write
                raise OSError("The file could not be written.")
        else:
            pixmap = QPixmap(w, h)
            pixmap.fill(QColor(get_token("window")))
            widget.render(pixmap)
            if not pixmap.save(file_path):
                raise OSError("The file could not be written.")

    return export_file(
        parent or widget, f"Export {title}", default_filename,
        "Scalable Vector Graphics (*.svg);;PNG Image (*.png);;JPEG Image (*.jpg)", write)


def create_table_context_menu(
    widget: QWidget,
    title: str = "Table Export",
    default_filename: str = "table_export.svg",
    custom_actions: list | None = None,
    target_widget: QWidget | None = None,
) -> QMenu:
    """Builds a standardized theme-styled context menu for exporting widgets."""
    target = target_widget or widget
    menu = QMenu(widget)
    menu.setObjectName("cardMenu")  # look: QMenu#cardMenu in main.qss

    act_svg = menu.addAction("Export as SVG")
    act_svg.triggered.connect(
        lambda: export_widget_as_image(target, title=title, default_filename=default_filename, format="svg")
    )

    act_png = menu.addAction("Export as PNG")
    act_png.triggered.connect(
        lambda: export_widget_as_image(
            target,
            title=title,
            default_filename=default_filename.rsplit(".", 1)[0] + ".png",
            format="png",
        )
    )

    if custom_actions:
        menu.addSeparator()
        for act in custom_actions:
            menu.addAction(act)

    return menu


def attach_table_context_menu(
    widget: QWidget,
    title: str = "Table Export",
    default_filename: str = "table_export.svg",
    custom_actions: list | None = None,
    target_widget: QWidget | None = None,
):
    """Enables CustomContextMenu policy on the widget (and its viewport if scrollable/table) and shows the export menu."""
    def _show_menu(global_pt):
        menu = create_table_context_menu(
            widget, title=title, default_filename=default_filename,
            custom_actions=custom_actions, target_widget=target_widget
        )
        menu.exec(global_pt)

    widget.setContextMenuPolicy(Qt.CustomContextMenu)
    widget.customContextMenuRequested.connect(lambda pos: _show_menu(widget.mapToGlobal(pos)))

    if hasattr(widget, "viewport") and callable(widget.viewport):
        vp = widget.viewport()
        vp.setContextMenuPolicy(Qt.CustomContextMenu)
        vp.customContextMenuRequested.connect(lambda pos: _show_menu(vp.mapToGlobal(pos)))


def create_export_button(
    widget: QWidget,
    title: str = "Table Export",
    default_filename: str = "table_export.svg",
    tooltip: str = "Export table (SVG / PNG)",
    target_widget: QWidget | None = None,
) -> QToolButton:
    """Creates a compact ⋮ button (the same more-vert icon as the table cards).

    Left-click or right-click pops up the export menu (SVG vector, PNG image).
    """
    btn = QToolButton()
    btn.setIcon(make_icon("more-vert"))
    btn.setFixedSize(BTN_SM, BTN_SM)
    btn.setToolTip(f"{tooltip}\nClick or right-click for export options")
    btn.setCursor(Qt.PointingHandCursor)
    btn.setObjectName("moreBtn")  # the same look as the table cards' ⋮: QToolButton#moreBtn in main.qss

    def _open_options_menu():
        menu = create_table_context_menu(
            widget, title=title, default_filename=default_filename, target_widget=target_widget
        )
        # under the button, right edges lined up, like the table cards' ⋮ menu
        menu.exec(btn.mapToGlobal(QPoint(btn.width() - menu.sizeHint().width(), btn.height())))

    # Click opens options menu
    btn.clicked.connect(_open_options_menu)

    # Right-click also opens options menu
    btn.setContextMenuPolicy(Qt.CustomContextMenu)
    btn.customContextMenuRequested.connect(lambda _pos: _open_options_menu())

    return btn
