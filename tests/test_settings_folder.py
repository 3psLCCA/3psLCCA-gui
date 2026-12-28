"""Settings compares projects folders as Windows does, so the same folder
written another way is not shown as a new folder."""
import os

import pytest

from three_ps_lcca_gui.gui.components.settings_dialog import _folder_key


@pytest.mark.skipif(os.name != "nt", reason="Windows folder rules")
@pytest.mark.parametrize("other", ["e:/projects", "E:\\Projects\\", "E:/PROJECTS/"])
def test_same_folder_written_differently(other):
    assert _folder_key(other) == _folder_key("E:\\Projects")


def test_other_folder_and_default():
    assert _folder_key("E:\\Projects") != _folder_key("E:\\Projects2")
    assert _folder_key("") == _folder_key(None) == ""
