"""Settings compares projects folders as Windows does, so the same folder
written another way is not shown as a new folder; a saved folder not found
at start is shown as such, not as a new folder."""
import os

import pytest

QtWidgets = pytest.importorskip("PySide6.QtWidgets")

from three_ps_lcca_gui.core.safechunk_engine import SafeChunkEngine  # noqa: E402
from three_ps_lcca_gui.gui.components.settings_dialog import SettingsPanel, _folder_key  # noqa: E402
from three_ps_lcca_gui.gui.themes import get_token  # noqa: E402

APP = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])


@pytest.mark.skipif(os.name != "nt", reason="Windows folder rules")
@pytest.mark.parametrize("other", ["e:/projects", "E:\\Projects\\", "E:/PROJECTS/"])
def test_same_folder_written_differently(other):
    assert _folder_key(other) == _folder_key("E:\\Projects")


def test_other_folder_and_default():
    assert _folder_key("E:\\Projects") != _folder_key("E:\\Projects2")
    assert _folder_key("") == _folder_key(None) == ""



class FolderView:
    """Only the parts of SettingsPanel the folder view uses: no prefs read."""
    _refresh_folder_view = SettingsPanel._refresh_folder_view

    def __init__(self, projects_dir):
        self._projects_dir = projects_dir
        self._folder_edit = QtWidgets.QLineEdit()
        self._btn_default = QtWidgets.QPushButton()
        self._folder_status = QtWidgets.QLabel()
        self._refresh_folder_view()


def test_a_saved_folder_not_found_at_start_says_so(tmp_path, monkeypatch):
    # main.py found the saved folder missing: this session uses the default
    monkeypatch.setattr(SafeChunkEngine, "PROJECTS_DIR", None)
    missing = FolderView(str(tmp_path / "unplugged drive"))
    picked = FolderView(str(tmp_path))  # a folder picked in this session exists
    assert get_token("warning") in missing._folder_status.styleSheet()
    assert missing._folder_status.text() != picked._folder_status.text()
    assert get_token("warning") not in picked._folder_status.styleSheet()
