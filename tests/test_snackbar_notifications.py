import pytest
from PySide6.QtWidgets import QApplication, QMainWindow

from three_ps_lcca_gui.gui.components import notifications_panel, snackbar
from three_ps_lcca_gui.gui.components.snackbar import Snackbar, show_saved


@pytest.fixture
def qapp():
    app = QApplication.instance() or QApplication([])
    snackbar._HISTORY.clear()
    yield app
    snackbar._HISTORY.clear()


def test_show_saved_view_action_is_repeatable_without_done(qapp, tmp_path, monkeypatch):
    win = QMainWindow()
    target = tmp_path / "report.pdf"
    target.write_text("ok", encoding="utf-8")

    opened = []
    monkeypatch.setattr(snackbar, "view_saved", lambda path, parent=None, folder=False: opened.append(path))

    bar = show_saved(win, target)
    assert bar is not None
    assert bar._action.text() == "View"

    bar._action.click()
    assert opened == [target]
    assert snackbar.history()[0]["used"] is False

    panel = notifications_panel.NotificationsPanel(win)
    panel.refresh()
    cards = panel.findChildren(notifications_panel._Card)
    assert len(cards) == 1
    btn = cards[0]._action
    assert btn.text() == "View"
    assert btn.isEnabled()

    btn.click()
    assert opened == [target, target]
    assert btn.text() == "View"
    assert btn.isEnabled()


def test_one_shot_action_still_marks_done(qapp):
    win = QMainWindow()
    calls = []

    bar = Snackbar.show_message(win, "Row deleted", "Undo", lambda: calls.append("undo"))
    assert bar is not None
    bar._action.click()
    assert calls == ["undo"]
    assert snackbar.history()[0]["used"] is True

    panel = notifications_panel.NotificationsPanel(win)
    panel.refresh()
    cards = panel.findChildren(notifications_panel._Card)
    assert len(cards) == 1
    btn = cards[0]._action
    assert btn.text() == "Undo (done)"
    assert not btn.isEnabled()
