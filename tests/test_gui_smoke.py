import os

from PySide6.QtWidgets import QAbstractItemView, QApplication, QVBoxLayout

from mail_agent.gui.app import AppController, smoke_start
from mail_agent.gui.main_window import MainWindow
from mail_agent.models import AppSettings, PendingQuestion, Rule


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
        "Спам",
        "В корзину",
        "Оставить",
    ]
    assert window.questions_list.selectionMode() == QAbstractItemView.ExtendedSelection
    for button in buttons:
        assert not button.icon().isNull()
        assert "background-color:" in button.styleSheet()
    window.tray.hide()
    window.hide()


def test_question_action_applies_to_several_selected_emails(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-bulk-questions"])
    controller = AppController()
    controller.storage.add_question(
        PendingQuestion(
            id="q1",
            account_id="acc",
            uid="1",
            message_id="<1>",
            sender="a@b.c",
            subject="Первое",
            snippet="текст",
            reason="?",
        )
    )
    controller.storage.add_question(
        PendingQuestion(
            id="q2",
            account_id="acc",
            uid="2",
            message_id="<2>",
            sender="a@b.c",
            subject="Второе",
            snippet="текст",
            reason="?",
        )
    )
    window = MainWindow(controller)
    window.refresh_all()
    window.questions_list.item(0).setSelected(True)
    window.questions_list.item(1).setSelected(True)
    app.processEvents()
    assert "Выбрано писем: 2" in window.question_details.toPlainText()
    called = []
    window.controller.answer_questions = lambda ids, action: called.append((list(ids), action))
    window.question_action_buttons[3].click()
    app.processEvents()
    assert called == [(["q1", "q2"], "trash")] or called == [(["q2", "q1"], "trash")]
    window.tray.hide()
    window.hide()


def test_startup_mail_poll_waits_for_lm_studio(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-startup-poll"])
    controller = AppController()
    window = MainWindow(controller)
    window.start_mail_poll_after_startup()
    assert window._startup_poll_pending is True
    assert window._mail_thread is None
    assert window.poll_status_label.text() == "Жду LM Studio"
    window._on_lm_studio_ready(type("Result", (), {"ok": True, "message": "LM Studio готов"})())
    assert window._startup_poll_pending is False
    assert window._mail_thread is not None
    window._mail_thread.wait(3000)
    app.processEvents()
    assert window.poll_btn.isEnabled()
    assert window.poll_status_label.text()
    window.tray.hide()
    window.hide()


def test_poll_button_starts_background_check(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-button-poll"])
    controller = AppController()
    window = MainWindow(controller)
    window.show()
    page = window.tabs.widget(0)
    row = page.layout().itemAt(1).layout()
    assert row.itemAt(0).widget() is window.poll_btn
    assert row.itemAt(1).widget() is window.poll_status_label
    window.poll_btn.click()
    app.processEvents()
    assert window._mail_thread is not None
    window._mail_thread.wait(3000)
    app.processEvents()
    assert window.poll_btn.isEnabled()
    assert window.poll_status_label.text() == "Нет аккаунта"
    window.tray.hide()
    window.hide()


def test_second_poll_keeps_current_work_status(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-keep-status"])
    controller = AppController()
    window = MainWindow(controller)
    window._mail_thread = type("BusyThread", (), {"isRunning": lambda self: True})()
    window.set_status("Загружаю письма user@gmail.com: 250 из 7511")
    window.set_poll_status("Загружаю письма user@gmail.com: 250 из 7511")
    window.start_mail_poll()
    app.processEvents()
    assert window.status_label.text() == "Загружаю письма user@gmail.com: 250 из 7511"
    assert window.poll_status_label.text() == "Загружаю письма user@gmail.com: 250 из 7511"
    window._mail_thread = None
    window.tray.hide()
    window.hide()


def test_close_hides_to_tray_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-close-tray"])
    controller = AppController()
    window = MainWindow(controller)
    window.show()
    app.processEvents()
    assert window.quit_on_close_check.isChecked() is False
    window.close()
    app.processEvents()
    assert window.isVisible() is False
    assert window.isHidden()
    window.tray.hide()
    window.hide()


def test_close_quits_client_when_setting_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-close-quit"])
    controller = AppController()
    controller.storage.save_settings(AppSettings(quit_on_window_close=True))
    window = MainWindow(controller)
    window.show()
    app.processEvents()
    assert window.quit_on_close_check.isChecked() is True
    quit_calls = []
    window.quit_application = lambda: quit_calls.append(True)
    window.close()
    app.processEvents()
    assert quit_calls == [True]
    window.tray.hide()
    window.hide()


def test_quit_on_close_checkbox_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-close-setting"])
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    controller = AppController()
    window = MainWindow(controller)
    window.quit_on_close_check.setChecked(True)
    window._save_settings()
    app.processEvents()
    assert controller.storage.load_settings().quit_on_window_close is True
    window.tray.hide()
    window.hide()


def test_mail_load_limit_defaults_to_250_and_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-load-limit"])
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    controller = AppController()
    window = MainWindow(controller)
    assert window.mail_limit_spin.value() == 250
    window.mail_limit_spin.setValue(120)
    window._save_settings()
    app.processEvents()
    assert controller.storage.load_settings().mail_load_limit == 120
    window.tray.hide()
    window.hide()


def test_rules_tab_can_edit_category_rules_and_sorting_rule(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-rules-edit"])
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    controller = AppController()
    controller.storage.save_rule(
        Rule(id="r-edit", name="Чеки магазина", action="receipt", enabled=False, match_from="shop.example")
    )
    window = MainWindow(controller)
    window.refresh_all()
    assert window.category_personal_edit.text() == AppSettings().category_personal
    window.category_receipt_edit.setText("только кассовые чеки")
    window._save_category_rules()
    app.processEvents()
    assert controller.storage.load_settings().category_receipt == "только кассовые чеки"
    assert "только кассовые чеки" in controller.engine.classifier.system_prompt

    window.rules_list.setCurrentRow(0)
    window.rule_name_edit.setText("Чеки магазина обновлено")
    window.rule_action_combo.setCurrentIndex(window.rule_action_combo.findData("personal"))
    window.rule_enabled.setChecked(True)
    window._save_rule()
    app.processEvents()
    saved = controller.storage.get_rule("r-edit")
    assert saved is not None
    assert saved.name == "Чеки магазина обновлено"
    assert saved.action == "personal"
    assert saved.enabled is True

    window._new_rule()
    window.rule_name_edit.setText("Спам рассылки")
    window.rule_action_combo.setCurrentIndex(window.rule_action_combo.findData("spam"))
    window.rule_from_edit.setText("news@example.com")
    window._save_rule()
    app.processEvents()
    names = [rule.name for rule in controller.storage.list_rules()]
    assert "Спам рассылки" in names
    window.tray.hide()
    window.hide()
