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
    assert window.questions_splitter.count() == 3
    assert window.refresh_questions_btn.text() == "Обновить список"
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
    if window._answer_thread is not None:
        window._answer_thread.wait(3000)
        app.processEvents()
    assert called == [(["q1", "q2"], "trash")] or called == [(["q2", "q1"], "trash")]
    assert "В очередь:" in window.user_action_log.toPlainText()
    window.tray.hide()
    window.hide()


def test_refresh_questions_button_reloads_pending_list(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-refresh-questions"])
    controller = AppController()
    window = MainWindow(controller)
    window.refresh_all()
    assert window.questions_list.count() == 0
    controller.storage.add_question(
        PendingQuestion(
            id="q-refresh",
            account_id="acc",
            uid="9",
            message_id="<9>",
            sender="a@b.c",
            subject="Новый вопрос",
            snippet="текст",
            reason="?",
        )
    )
    assert window.questions_list.count() == 0
    window.refresh_questions_btn.click()
    app.processEvents()
    assert window.questions_list.count() == 1
    assert "Новый вопрос" in window.questions_list.item(0).text()
    window.questions_splitter.setSizes([180, 120, 140])
    assert window.questions_splitter.sizes()[0] > 0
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


def test_settings_have_explanatory_tooltips(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-tooltips"])
    window = MainWindow(AppController())
    widgets = [
        window.lm_url_edit,
        window.lm_model_edit,
        window.threshold_spin,
        window.interval_spin,
        window.mail_limit_spin,
        window.parallel_workers_spin,
        window.autostart_check,
        window.lm_autostart_check,
        window.lm_autoselect_check,
        window.quit_on_close_check,
        window.clear_data_btn,
        window.provider_combo,
        window.email_edit,
        window.password_edit,
        window.host_edit,
        window.personal_folder_edit,
        window.receipt_folder_edit,
        window.spam_folder_edit,
        window.trash_folder_edit,
        window.category_personal_edit,
        window.category_receipt_edit,
        window.category_spam_edit,
        window.category_trash_edit,
        window.rule_name_edit,
        window.rule_action_combo,
        window.rule_from_edit,
        window.rule_subject_edit,
        window.rule_body_edit,
        window.rule_enabled,
    ]
    for widget in widgets:
        tip = widget.toolTip()
        assert len(tip) > 20
    assert "порог" in window.threshold_spin.toolTip().lower() or "уверен" in window.threshold_spin.toolTip().lower()
    assert "250" not in window.mail_limit_spin.toolTip() or "писем" in window.mail_limit_spin.toolTip().lower()
    assert "трей" in window.quit_on_close_check.toolTip().lower()
    for button in window.question_action_buttons:
        assert button.toolTip()
    app.processEvents()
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


def test_parallel_workers_defaults_to_two_and_is_saved(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-parallel-workers"])
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    controller = AppController()
    window = MainWindow(controller)
    assert window.parallel_workers_spin.value() == 2
    window.parallel_workers_spin.setValue(3)
    window._save_settings()
    app.processEvents()
    assert controller.storage.load_settings().parallel_workers == 3
    window.tray.hide()
    window.hide()


def test_clear_data_button_wipes_local_accounts(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "gui-data"))
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance() or QApplication(["mail-agent-clear-data"])
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.question",
        lambda *args, **kwargs: __import__("PySide6.QtWidgets", fromlist=["QMessageBox"]).QMessageBox.Yes,
    )
    monkeypatch.setattr(
        "mail_agent.gui.main_window.QMessageBox.information",
        lambda *args, **kwargs: None,
    )
    controller = AppController()
    controller.secrets.backend = __import__(
        "mail_agent.secrets_store", fromlist=["MemorySecretBackend"]
    ).MemorySecretBackend()
    from mail_agent.models import Account

    account = Account(id="acc-clear", email="clear@example.com", provider="gmail", imap_host="imap.gmail.com")
    controller.save_account(account, "secret")
    window = MainWindow(controller)
    window.refresh_all()
    assert window.accounts_list.count() == 1
    window.clear_data_btn.click()
    app.processEvents()
    assert window.accounts_list.count() == 0
    assert controller.storage.list_accounts() == []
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
