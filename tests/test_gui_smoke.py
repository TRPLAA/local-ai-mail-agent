import os

from PySide6.QtWidgets import QApplication, QVBoxLayout

from mail_agent.gui.app import AppController, smoke_start
from mail_agent.gui.main_window import MainWindow


def test_gui_smoke_starts_offscreen(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    assert smoke_start() == 0


def test_question_actions_are_colored_and_on_top(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-question-ui"])
    controller = AppController()
    window = MainWindow(controller)
    window.show()
    app.processEvents()

    page = window.tabs.widget(2)
    layout = page.layout()
    assert isinstance(layout, QVBoxLayout)
    top_item = layout.itemAt(0)
    assert top_item.layout() is not None
    buttons = window.question_action_buttons
    assert [button.text() for button in buttons] == [
        "Личное",
        "Чек",
        "Спам в корзину",
        "Оставить",
    ]
    for button in buttons:
        assert not button.icon().isNull()
        assert "background-color:" in button.styleSheet()
    window.tray.hide()
    window.hide()
