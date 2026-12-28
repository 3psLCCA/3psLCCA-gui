"""
gui/components/settings_dialog.py

SettingsPanel  - reusable form widget (name + theme pickers).
                 Embedded by both SettingsDialog and FirstLaunchDialog.

SettingsDialog - sidebar gear-button dialog (Save / Cancel).
"""

import three_ps_lcca_gui.core.start_manager as sm
from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine
from PySide6.QtCore import Qt, Signal, QStandardPaths
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
    QTabWidget,
    QMessageBox,
    QScrollArea,
    QGroupBox,
    QInputDialog,
)
import os
import json
import time
from PySide6.QtGui import QPalette, QColor, QPainter, QFont, QPixmap, QPainterPath
from three_ps_lcca_gui.gui.themes import (
    list_themes,
    get_theme_name,
    set_active_theme,
    set_appearance_mode,
    reapply,
)
import three_ps_lcca_gui.gui.themes as _themes
from three_ps_lcca_gui.gui.theme import FS_SM
from three_ps_lcca_gui.gui.styles import font
from three_ps_lcca_gui.gui.theme import FS_SM, FW_MEDIUM, SP10
from three_ps_lcca_gui.gui.components.agency_profile_dialog import AgencyProfileForm
from three_ps_lcca_gui.gui.components.utils.busy_status import busy_status
from three_ps_lcca_gui.gui.themes import get_token
from three_ps_lcca_gui.gui import zoom


# Subfolder created inside a user-chosen location to hold the projects
PROJECTS_SUBFOLDER = "3psLCCA_User_Files"


def _folder_key(path) -> str:
    """A folder as Windows compares it: case, slash style and a trailing slash
    ignored; '' for none (the default folder)."""
    return os.path.normcase(os.path.normpath(path)) if path else ""


# Status bar text while a new theme is applied: (seconds elapsed, message)
_THEME_STEPS = (
    (0.0, "Applying theme"),
    (1.5, "Still applying theme"),
    (3.0, "Applying the theme is taking longer than usual"),
)


# ── Shared form panel ─────────────────────────────────────────────────────────


class SettingsPanel(QWidget):
    """
    The shared settings form - display name + light/dark theme pickers.
    Contains no buttons or title; embed this inside any dialog.
    """

    def __init__(self, parent=None, stacked: bool = True):
        """stacked=False: don't lay the sections out here - the caller places
        each widget in self.sections itself (e.g. one tab each)."""
        super().__init__(parent)
        self._stacked = stacked
        self._build()

    def _build(self):
        # Each category is its own widget so SettingsDialog can put them in
        # separate tabs; on their own (FirstLaunchDialog) they stack with headings.
        general, layout_general = self._section()
        appearance, layout_appearance = self._section()
        storage, layout_storage = self._section()
        self.sections = [
            ("General", general),
            ("Appearance", appearance),
            ("Storage", storage),
        ]

        layout = layout_general
        # ── Display Name ──────────────────────────────────────────────────
        layout.addWidget(QLabel("<b>Display Name</b>"))
        # name_hint = QLabel("Shown in reports and exports.")
        # name_hint.setEnabled(False)
        # name_hint.setFont(font(FS_SM))
        # layout.addWidget(name_hint)

        self._name_edit = QLineEdit()
        self._name_edit.setPlaceholderText("Enter your name")
        # Restore loading the saved name so it's visible if already set
        current_name = sm.get_profile().get("display_name", "")
        self._name_edit.setText(current_name)
        self._name_edit.textChanged.connect(
            lambda: (
                self._name_edit.setStyleSheet("")
                if self._name_edit.text().strip()
                else None
            )
        )
        layout.addWidget(self._name_edit)

        layout = layout_storage
        # ── Projects Folder ───────────────────────────────────────────────
        folder_hint = QLabel("Where your projects are saved.")
        folder_hint.setEnabled(False)
        folder_hint.setFont(font(FS_SM))
        layout.addWidget(folder_hint)

        self._saved_projects_dir = sm.get_pref("projects_dir") or ""
        self._projects_dir = self._saved_projects_dir

        self._folder_edit = QLineEdit()
        self._folder_edit.setReadOnly(True)
        layout.addWidget(self._folder_edit)

        folder_row = QHBoxLayout()
        folder_row.setSpacing(8)
        self._folder_status = QLabel()
        self._folder_status.setFont(font(FS_SM))
        self._folder_status.setWordWrap(True)
        folder_row.addWidget(self._folder_status, stretch=1)
        self._btn_default = QPushButton("Reset to Default")
        self._btn_default.setAutoDefault(False)
        self._btn_default.setProperty("variant", "outline")  # see main.qss
        self._btn_default.clicked.connect(lambda: self._set_folder(""))
        folder_row.addWidget(self._btn_default)
        btn_browse = QPushButton("Change")
        btn_browse.setAutoDefault(False)
        btn_browse.setProperty("variant", "outline")  # see main.qss
        btn_browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(btn_browse)
        layout.addLayout(folder_row)

        # Public so the first-launch wizard can hide it (no projects exist yet)
        self.move_hint = QLabel(
            "Changing the folder does not move existing projects - "
            "use Export / Load Project to bring them over."
        )
        self.move_hint.setEnabled(False)
        self.move_hint.setFont(font(FS_SM))
        self.move_hint.setWordWrap(True)
        layout.addWidget(self.move_hint)
        self._refresh_folder_view()

        layout = layout_appearance
        # ── Theme mode (light / dark / system) ──────────────────────────────────────────────────────
        layout.addWidget(QLabel("<b>Theme mode</b>"))
        mode_hint = QLabel("Switch between light and dark mode. 'System' follows your OS setting.")
        mode_hint.setEnabled(False)
        mode_hint.setFont(font(FS_SM))
        mode_hint.setWordWrap(True)
        layout.addWidget(mode_hint)

        self._mode_combo = QComboBox()
        for value, label in [
            ("auto", "System"),
            ("light", "Light"),
            ("dark", "Dark"),
        ]:
            self._mode_combo.addItem(label, userData=value)
            if value == _themes.APPEARANCE_MODE:
                self._mode_combo.setCurrentIndex(self._mode_combo.count() - 1)
        layout.addWidget(self._mode_combo)

        layout.addSpacing(8)

        # ── Light Theme ───────────────────────────────────────────────────
        layout.addWidget(QLabel("<b>Light theme</b>"))
        light_hint = QLabel("Colour scheme used in light mode.")
        light_hint.setEnabled(False)
        light_hint.setFont(font(FS_SM))
        layout.addWidget(light_hint)

        self._light_combo = self._theme_combo("light", _themes.ACTIVE_LIGHT)
        layout.addWidget(self._light_combo)

        layout.addSpacing(8)

        # ── Dark Theme ────────────────────────────────────────────────────
        layout.addWidget(QLabel("<b>Dark theme</b>"))
        dark_hint = QLabel("Colour scheme used in dark mode.")
        dark_hint.setEnabled(False)
        dark_hint.setFont(font(FS_SM))
        layout.addWidget(dark_hint)

        self._dark_combo = self._theme_combo("dark", _themes.ACTIVE_DARK)
        layout.addWidget(self._dark_combo)

        theme_hint = QLabel("Theme changes apply immediately on save.")
        theme_hint.setEnabled(False)
        theme_hint.setFont(font(FS_SM))
        layout.addWidget(theme_hint)

        layout.addSpacing(8)

        # ── Zoom (Qt scale factor) ────────────────────────────────────────
        layout.addWidget(QLabel("<b>Zoom</b>"))
        zoom_hint = QLabel("Size of text, icons and spacing. Restart 3psLCCA to apply.")
        zoom_hint.setEnabled(False)
        zoom_hint.setFont(font(FS_SM))
        zoom_hint.setWordWrap(True)
        layout.addWidget(zoom_hint)

        self._zoom_combo = QComboBox()
        current = zoom.saved()
        for f in zoom.STEPS:
            self._zoom_combo.addItem(zoom.label(f), userData=f)
            if f == current:
                self._zoom_combo.setCurrentIndex(self._zoom_combo.count() - 1)
        layout.addWidget(self._zoom_combo)

        if not self._stacked:
            return

        # Stacked view (used when the panel itself is shown)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        for i, (title, section) in enumerate(self.sections):
            if i:
                divider = QFrame()
                divider.setFixedHeight(1)
                divider.setStyleSheet(f"background: {get_token('surface_mid')};")
                root.addSpacing(6)
                root.addWidget(divider)
                root.addSpacing(6)
            heading = QLabel(title)
            heading.setFont(font(FS_SM + 3, FW_MEDIUM))
            root.addWidget(heading)
            root.addWidget(section)
        root.addStretch()

    @staticmethod
    def _section():
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(10)
        return w, lay

    # ── Public API ────────────────────────────────────────────────────────────

    def get_name(self) -> str:
        return self._name_edit.text().strip()

    def save(self, apply_theme: bool = True) -> bool:
        """Persist name + theme choices; re-applies theme live if anything changed.
        With apply_theme=False the caller applies it (reapply()) later.
        Returns True if the theme changed."""
        sm.set_name(self.get_name())

        if self._projects_dir != self._saved_projects_dir:
            # used from the next start (main.py): open projects and every
            # lookup by project ID keep the folder this session started with
            sm.set_pref("projects_dir", self._projects_dir)

        zoom.save(self._zoom_combo.currentData())  # applies on the next start

        mode = self._mode_combo.currentData()
        light_mod = self._light_combo.currentData()
        dark_mod = self._dark_combo.currentData()

        changed = (
            mode != _themes.APPEARANCE_MODE
            or light_mod != _themes.ACTIVE_LIGHT
            or dark_mod != _themes.ACTIVE_DARK
        )

        set_appearance_mode(mode)
        set_active_theme("light", light_mod)
        set_active_theme("dark", dark_mod)

        if changed and apply_theme:
            reapply()
        return changed

    # ── Helpers ───────────────────────────────────────────────────────────────

    def _browse_folder(self) -> None:
        start = self._projects_dir or QStandardPaths.writableLocation(
            QStandardPaths.DocumentsLocation
        )
        path = QFileDialog.getExistingDirectory(self, "Choose Projects Folder", start)
        if not path:
            return
        path = os.path.normpath(path)
        # Keep projects in their own subfolder (unless the user picked it directly)
        if os.path.basename(path).lower() != PROJECTS_SUBFOLDER.lower():
            path = os.path.join(path, PROJECTS_SUBFOLDER)
        try:
            os.makedirs(path, exist_ok=True)
        except OSError as e:
            QMessageBox.warning(self, "Folder Error", f"Could not create the folder:\n{path}\n\n{e}")
            return
        if not SafeChunkEngine.is_writable(path):
            QMessageBox.warning(
                self, "Folder Not Writable",
                f"Projects can't be saved in:\n{path}\n\n"
                "You don't have permission to write there. Choose a different folder.",
            )
            return
        self._set_folder(path)

    def _set_folder(self, path: str) -> None:
        """Stage a new projects folder ('' = default). Saved on save(), used
        from the next start."""
        default = SafeChunkEngine.get_default_base_dir(ignore_custom=True)
        if path and _folder_key(path) == _folder_key(default):
            path = ""
        self._projects_dir = path
        self._refresh_folder_view()

    def _refresh_folder_view(self) -> None:
        path = self._projects_dir or SafeChunkEngine.get_default_base_dir(ignore_custom=True)
        self._folder_edit.setText(path)
        self._folder_edit.setCursorPosition(0)  # show the drive, not the tail
        self._folder_edit.setToolTip(path)
        is_default = not self._projects_dir
        self._btn_default.setVisible(not is_default)
        if self._projects_dir and not os.path.isdir(self._projects_dir):
            # saved folder not found at start (main.py): this session uses the default
            self._folder_status.setText(
                "This folder could not be found, so this session uses the default "
                "folder. Connect its drive and restart 3psLCCA."
            )
            self._folder_status.setStyleSheet(f"color: {get_token('warning')};")
        elif _folder_key(self._projects_dir) != _folder_key(SafeChunkEngine.PROJECTS_DIR):  # this session's folder
            self._folder_status.setText("The new folder is used the next time 3psLCCA starts.")
            self._folder_status.setStyleSheet("")
        elif is_default:
            self._folder_status.setText(
                "Default location on the system drive - keep backups of "
                "important projects (Export Project)."
            )
            self._folder_status.setStyleSheet(f"color: {get_token('warning')};")
        else:
            self._folder_status.setText("Custom location.")
            self._folder_status.setStyleSheet("")

    def _theme_combo(self, variant: str, current: str) -> QComboBox:
        combo = QComboBox()
        for module_name in list_themes(variant):
            combo.addItem(get_theme_name(variant, module_name), userData=module_name)
            if module_name == current:
                combo.setCurrentIndex(combo.count() - 1)
        return combo


# ── Settings dialog (sidebar gear button) ─────────────────────────────────────


class _CircularAvatar(QWidget):
    """Interactive circular avatar showing company logo or profile initial."""
    clicked = Signal()

    def __init__(self, size=80, parent=None):
        super().__init__(parent)
        self.setFixedSize(size, size)
        self._letter = "＋"
        self._color = get_token("surface_mid")
        self._pixmap = None
        self._hovered = False
        self.setCursor(Qt.PointingHandCursor)

    def enterEvent(self, event):
        self._hovered = True
        self.update()

    def leaveEvent(self, event):
        self._hovered = False
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit()

    def set_profile(self, name: str, logo_data: str = None):
        """Set avatar state. logo_data can be base64 string or file path."""
        if not name:
            self._letter = "＋"
            self._color = get_token("surface_mid")
            self._pixmap = None
            self.update()
            return

        self._letter = name[0].upper()
        # Generate stable color from theme tokens
        colors = ["primary", "info", "success", "warning"]
        token_name = colors[sum(ord(c) for c in name) % len(colors)]
        self._color = get_token(token_name)
        
        self._pixmap = None
        if logo_data:
            import base64 as _b64
            pm = QPixmap()
            if logo_data.startswith("data:image"):
                try:
                    raw = _b64.b64decode(logo_data.split(",")[1])
                    pm.loadFromData(raw)
                except Exception:
                    pass
            elif os.path.exists(logo_data):
                pm.load(logo_data)
            else:
                # Try treating as plain base64
                try:
                    raw = _b64.b64decode(logo_data)
                    pm.loadFromData(raw)
                except Exception:
                    pass

            if not pm.isNull():
                self._pixmap = pm.scaled(self.size(), Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        
        self.update()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        r = self.rect().adjusted(2, 2, -2, -2)
        
        # Draw Circle Background
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self._color))
        p.drawEllipse(r)
        
        if self._pixmap:
            path = QPainterPath()
            path.addEllipse(r)
            p.setClipPath(path)
            px = (self.width() - self._pixmap.width()) // 2
            py = (self.height() - self._pixmap.height()) // 2
            p.drawPixmap(px, py, self._pixmap)
        else:
            c = QColor(self._color)
            lum = 0.299 * c.redF() + 0.587 * c.greenF() + 0.114 * c.blueF()
            p.setPen(QColor("#000000") if lum > 0.5 else QColor("#ffffff"))
            f = p.font()
            f.setPixelSize(self.width() // 3)
            f.setWeight(QFont.Weight.Bold)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, self._letter)

        if self._hovered:
            p.setClipPath(QPainterPath()) # reset clip
            overlay = QPainterPath()
            overlay.addEllipse(r)
            p.setClipPath(overlay)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawEllipse(r)
            p.setPen(QColor("white"))
            f = p.font()
            f.setPointSize(FS_SM)
            f.setBold(True)
            p.setFont(f)
            p.drawText(r, Qt.AlignCenter, "CHANGE")


class SettingsDialog(QDialog):
    """
    Settings dialog with a multi-tab system.
    General (with Appearance) / Storage: SettingsPanel sections
    Profiles: Chrome-like profile management
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        self.setMinimumWidth(520)
        self.setModal(True)
        self._theme_pending = False  # saved theme change, applied in done()
        self._build()
        # Resizable; opens at 720 tall, or shorter on a small screen so
        # Save / Cancel stay visible (the tabs scroll).
        room = self.screen().availableGeometry().height() - 2 * SP10  # title bar
        self.resize(520, min(720, room))

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(15)

        self.tabs = QTabWidget()
        
        # ── Tabs: General (+ Appearance) / Storage ──────────────────────

        # SettingsPanel sections as tabs; Appearance shares the General tab
        # here (the first-launch wizard shows it as a step of its own).
        # The panel itself stays hidden; it only owns the widgets and save().
        self._panel = SettingsPanel(self, stacked=False)
        self._panel.hide()
        (_, general), (_, appearance), (_, storage) = self._panel.sections
        for title, sections in [
            ("General", [general, appearance]),
            ("Storage", [storage]),
        ]:
            content = QWidget()
            content_layout = QVBoxLayout(content)
            content_layout.setContentsMargins(24, 24, 24, 24)
            content_layout.setSpacing(10)  # same as within a section
            for i, section in enumerate(sections):
                if i:
                    content_layout.addSpacing(8)  # extra gap between groups
                content_layout.addWidget(section)
            content_layout.addStretch()
            scroll = QScrollArea()
            scroll.setWidgetResizable(True)
            scroll.setFrameShape(QFrame.NoFrame)
            scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroll.setWidget(content)
            self.tabs.addTab(scroll, title)

        # ── Tab: Profiles ───────────────────────────────────────────────
        self.prof_tab = QWidget()
        prof_layout = QVBoxLayout(self.prof_tab)
        prof_layout.setContentsMargins(24, 16, 24, 16)
        prof_layout.setSpacing(12)

        # Explanation
        prof_desc = QLabel(
            "Profiles store your agency details - name, logo, and contact information. "
            "The active profile is used in generated reports and exports."
        )
        prof_desc.setWordWrap(True)
        prof_desc.setEnabled(False)
        prof_desc.setFont(font(FS_SM))
        prof_layout.addWidget(prof_desc)

        # Avatar
        self.avatar = _CircularAvatar(size=80)
        self.avatar.clicked.connect(self._on_avatar_clicked)
        prof_layout.addWidget(self.avatar, 0, Qt.AlignHCenter)

        # Profile selector row
        selector_row = QHBoxLayout()
        selector_row.setSpacing(8)

        self.prof_combo = QComboBox()
        self.prof_combo.setFixedHeight(34)
        selector_row.addWidget(self.prof_combo, stretch=1)

        self.btn_delete = QPushButton("Delete Profile")
        self.btn_delete.setFixedHeight(34)
        self.btn_delete.setProperty("danger", True)  # outline danger look, see main.qss
        self.btn_delete.clicked.connect(self._on_delete_profile)
        selector_row.addWidget(self.btn_delete)

        prof_layout.addLayout(selector_row)

        # Form fills remaining height; ScrollableForm handles its own scrolling
        self.prof_form = AgencyProfileForm()
        prof_layout.addWidget(self.prof_form, stretch=1)

        self.tabs.addTab(self.prof_tab, "Profiles")
        
        layout.addWidget(self.tabs, stretch=1)

        # ── Action Buttons ────────────────────────────────────────────────
        btn_box = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        btn_box.button(QDialogButtonBox.Save).setObjectName("settingsSave")  # text colours: main.qss
        btn_box.button(QDialogButtonBox.Cancel).setObjectName("settingsCancel")
        btn_box.accepted.connect(self._on_accept)
        btn_box.rejected.connect(self.reject)
        layout.addWidget(btn_box)

        # ── Initialize ────────────────────────────────────────────────────
        self._populate_profiles()
        self.prof_combo.currentIndexChanged.connect(self._on_profile_selected)

    def _populate_profiles(self):
        self.prof_combo.blockSignals(True)
        self.prof_combo.clear()
        
        profiles = self.prof_form.get_available_profiles()
        for name in sorted(profiles.keys()):
            self.prof_combo.addItem(name)
            
        self.prof_combo.insertSeparator(self.prof_combo.count())
        self.prof_combo.addItem("+ New Profile", userData="new")

        # Default to the last-used profile, if any
        try:
            saved = json.loads(sm.get_pref("agency_profile") or "{}")
            active_name = saved.get("profile_name", "")
        except Exception:
            active_name = ""
        idx = self.prof_combo.findText(active_name) if active_name else -1
        self.prof_combo.setCurrentIndex(idx if idx >= 0 else self.prof_combo.count() - 1)

        self.prof_combo.blockSignals(False)
        self._on_profile_selected(self.prof_combo.currentIndex())

    def _on_profile_selected(self, index):
        if index < 0: return
        
        # If "+ New" is selected, clear form and show neutral avatar
        if self.prof_combo.currentData() == "new":
            self.prof_form.load_data_dict({})
            self.avatar.set_profile("")
            self.btn_delete.setVisible(False)
            return

        name = self.prof_combo.itemText(index)
        profiles = self.prof_form.get_available_profiles()
        
        logo = None
        if name in profiles:
            data = profiles[name]
            self.prof_form.load_data_dict(data)
            logo = data.get("agency_logo")
            self.btn_delete.setVisible(True)
        else:
            self.btn_delete.setVisible(False)

        self.avatar.set_profile(name, logo)

    def _on_avatar_clicked(self):
        """Open a file picker and update the profile logo."""
        file_path, _ = QFileDialog.getOpenFileName(
            self, "Select Logo", "", "Images (*.png *.jpg *.jpeg)"
        )
        if not file_path:
            return

        import base64
        try:
            with open(file_path, "rb") as f:
                raw = f.read()
            encoded = base64.b64encode(raw).decode("utf-8")
            # Write plain base64 into the form's hidden logo QLineEdit
            logo_input = self.prof_form.findChild(QLineEdit, "agency_logo")
            if logo_input:
                logo_input.setText(encoded)
            self.avatar.set_profile(self.prof_combo.currentText(), encoded)
        except Exception as e:
            QMessageBox.warning(self, "Logo Upload Failed", f"Could not load image:\n{e}")

    def _on_delete_profile(self):
        name = self.prof_combo.currentText()
        if not name or self.prof_combo.currentData() == "new": return
        
        if QMessageBox.question(self, "Delete Profile",
                               f"Delete '{name}'?\nThis cannot be undone.",
                               QMessageBox.Yes | QMessageBox.No) == QMessageBox.Yes:
            self.prof_form.delete_from_json(name)
            self._populate_profiles()

    def _on_accept(self):
        # The theme is applied in done(), after the dialog closes
        if self._panel.save(apply_theme=False):
            self._theme_pending = True

        # Only save profile data when the Profiles tab is active
        if self.tabs.currentWidget() is self.prof_tab:
            if self.prof_combo.currentData() == "new":
                name, ok = QInputDialog.getText(self, "New Profile", "Name for this profile:")
                if not ok:
                    return
                profile_name = name.strip()
                if not profile_name:
                    QMessageBox.warning(self, "Invalid Name", "Profile name cannot be empty.")
                    return
                profiles = self.prof_form.get_available_profiles()
                if profile_name in profiles:
                    QMessageBox.warning(self, "Duplicate Name", f"Profile '{profile_name}' already exists.")
                    return
                self.prof_form.save_to_json(profile_name)
                data = self.prof_form.get_data_dict()
                data["profile_name"] = profile_name
                sm.set_pref("agency_profile", json.dumps(data))
            else:
                profile_name = self.prof_combo.currentText()
                if profile_name:
                    self.prof_form.save_to_json(profile_name)
                    data = self.prof_form.get_data_dict()
                    data["profile_name"] = profile_name
                    sm.set_pref("agency_profile", json.dumps(data))

        self.accept()

    def done(self, result):
        """Close first, then apply a saved theme change. Restyling the whole
        app blocks the UI for a few seconds; with the dialog gone, the window's
        status bar says what is happening instead of a frozen dialog."""
        super().done(result)
        if not self._theme_pending:
            return
        self._theme_pending = False
        owner = self.parentWidget() or self
        owner.window().repaint()  # clear the closed dialog off the screen now
        with busy_status(owner) as step:
            start = time.monotonic()
            step(_THEME_STEPS[0][1])

            def on_step():  # between reapply stages; the UI can't update mid-stage
                elapsed = time.monotonic() - start
                step(next(t for s, t in reversed(_THEME_STEPS) if elapsed >= s))

            reapply(on_step=on_step)


