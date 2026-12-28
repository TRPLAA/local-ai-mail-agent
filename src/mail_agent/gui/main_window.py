"""Главное окно приложения на русском языке."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QDoubleSpinBox,
    QSystemTrayIcon,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
    QMenu,
    QStyle,
)

from mail_agent.gui.icons import action_icon
from mail_agent.models import Account, AppSettings, Rule
from mail_agent.providers.presets import apply_preset
from mail_agent.storage import new_account_id

QUESTION_ACTIONS = (
    ("Личное", "personal", "#2f6fed"),
    ("Чек", "receipt", "#1f9d6a"),
    ("Спам", "spam", "#d97706"),
    ("В корзину", "trash", "#d64545"),
    ("Оставить", "skip", "#6b7280"),
)
RULE_ACTIONS = (
    ("Личное", "personal"),
    ("Чек", "receipt"),
    ("Спам", "spam"),
    ("В корзину", "trash"),
    ("Оставить", "skip"),
)
ACTION_TITLES = {action: title for title, action in RULE_ACTIONS}


class LmStudioBootstrapThread(QThread):
    progress = Signal(str)
    finished_with_result = Signal(object)

    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller

    def run(self) -> None:
        result = self.controller.ensure_lm_studio(progress=self.progress.emit)
        self.finished_with_result.emit(result)


class MailPollThread(QThread):
    progress = Signal(str)
    log_line = Signal(str)
    finished_with_result = Signal(object)

    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller

    def run(self) -> None:
        result = self.controller.poll_mail(progress=self.progress.emit, log=self.log_line.emit)
        self.finished_with_result.emit(result)


class MainWindow(QMainWindow):
    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller
        self.setWindowTitle("Local AI Mail Agent")
        self.resize(980, 680)
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self._build_status_tab()
        self._build_accounts_tab()
        self._build_questions_tab()
        self._build_rules_tab()
        self._build_settings_tab()
        self._build_tray()
        self.refresh_all()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.start_mail_poll)
        self._lm_thread = None
        self._mail_thread = None
        self._startup_poll_pending = False
        self._restart_timer()

    def start_lm_studio_bootstrap(self) -> None:
        settings = self.controller.storage.load_settings()
        if not settings.auto_start_lm_studio:
            self.append_log("Автозапуск LM Studio выключен")
            return
        if self._lm_thread and self._lm_thread.isRunning():
            return
        self.set_status("Запускаю LM Studio и подбираю модель...")
        self.append_log("Запускаю LM Studio и подбираю модель для сортировки почты")
        self._lm_thread = LmStudioBootstrapThread(self.controller)
        self._lm_thread.progress.connect(self._on_lm_studio_progress)
        self._lm_thread.finished_with_result.connect(self._on_lm_studio_ready)
        self._lm_thread.start()

    def _on_lm_studio_progress(self, text: str) -> None:
        self.set_status(text)
        self.append_log(text)

    def _on_lm_studio_ready(self, result) -> None:
        if getattr(result, "ok", False):
            self.set_status(getattr(result, "message", "LM Studio готов"))
        else:
            self.set_status(getattr(result, "message", "LM Studio не удалось подготовить"))
        self.refresh_all()
        if self._startup_poll_pending:
            self._startup_poll_pending = False
            self.start_mail_poll()

    def start_mail_poll_after_startup(self) -> None:
        settings = self.controller.storage.load_settings()
        if settings.auto_start_lm_studio:
            self._startup_poll_pending = True
            self.set_poll_status("Жду LM Studio")
            return
        self.start_mail_poll()

    def start_mail_poll(self) -> None:
        if self._mail_thread and self._mail_thread.isRunning():
            return
        self.poll_btn.setEnabled(False)
        self.set_poll_status("Подключаюсь к почте")
        self.set_status("Подключаюсь к почте")
        self.append_log("Проверяю неотсортированные письма")
        self._mail_thread = MailPollThread(self.controller)
        self._mail_thread.progress.connect(self._on_mail_poll_progress)
        self._mail_thread.log_line.connect(self.append_log)
        self._mail_thread.finished_with_result.connect(self._on_mail_poll_finished)
        self._mail_thread.start()

    def _on_mail_poll_progress(self, text: str) -> None:
        self.set_poll_status(text)
        self.set_status(text)

    def _on_mail_poll_finished(self, result) -> None:
        self.poll_btn.setEnabled(True)
        short = getattr(result, "short_status", "Готово")
        status = getattr(result, "status", "Проверка почты завершена")
        self.set_poll_status(short)
        self.set_status(status)
        self.append_log(status)
        self.refresh_all()

    def set_poll_status(self, text: str) -> None:
        self.poll_status_label.setText(text)

    def _build_status_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.status_label = QLabel("Готово к работе")
        self.status_label.setWordWrap(True)
        self.log_view = QTextEdit()
        self.log_view.setReadOnly(True)
        poll_row = QHBoxLayout()
        self.poll_btn = QPushButton("Проверить почту сейчас")
        self.poll_btn.clicked.connect(self.start_mail_poll)
        self.poll_status_label = QLabel("Ещё не проверял")
        self.poll_status_label.setObjectName("poll-status")
        poll_row.addWidget(self.poll_btn)
        poll_row.addWidget(self.poll_status_label, 1)
        layout.addWidget(self.status_label)
        layout.addLayout(poll_row)
        layout.addWidget(self.log_view)
        self.tabs.addTab(page, "Состояние")

    def _build_accounts_tab(self) -> None:
        page = QWidget()
        layout = QHBoxLayout(page)
        self.accounts_list = QListWidget()
        form_box = QWidget()
        form = QFormLayout(form_box)
        self.provider_combo = QComboBox()
        self.provider_combo.addItem("Gmail", "gmail")
        self.provider_combo.addItem("Яндекс", "yandex")
        self.provider_combo.addItem("Другой IMAP", "custom")
        self.email_edit = QLineEdit()
        self.password_edit = QLineEdit()
        self.password_edit.setEchoMode(QLineEdit.Password)
        self.host_edit = QLineEdit()
        self.personal_folder_edit = QLineEdit("Personal")
        self.receipt_folder_edit = QLineEdit("Receipts")
        self.spam_folder_edit = QLineEdit("Spam")
        self.trash_folder_edit = QLineEdit("Trash")
        self.provider_combo.currentIndexChanged.connect(self._fill_preset_fields)
        form.addRow("Провайдер", self.provider_combo)
        form.addRow("Email", self.email_edit)
        form.addRow("Пароль приложения", self.password_edit)
        form.addRow("IMAP сервер", self.host_edit)
        form.addRow("Папка личных", self.personal_folder_edit)
        form.addRow("Папка чеков", self.receipt_folder_edit)
        form.addRow("Папка спама", self.spam_folder_edit)
        form.addRow("Корзина", self.trash_folder_edit)
        add_btn = QPushButton("Сохранить аккаунт")
        add_btn.clicked.connect(self._save_account)
        del_btn = QPushButton("Удалить выбранный")
        del_btn.clicked.connect(self._delete_account)
        form.addRow(add_btn)
        form.addRow(del_btn)
        layout.addWidget(self.accounts_list, 1)
        layout.addWidget(form_box, 1)
        self.tabs.addTab(page, "Аккаунты")
        self._fill_preset_fields()

    def _build_questions_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.questions_list = QListWidget()
        self.questions_list.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.questions_list.currentItemChanged.connect(self._show_question)
        self.questions_list.itemSelectionChanged.connect(self._show_selected_questions)
        self.question_details = QTextEdit()
        self.question_details.setReadOnly(True)
        buttons = QHBoxLayout()
        buttons.setSpacing(10)
        self.question_action_buttons = []
        for text, action, color in QUESTION_ACTIONS:
            btn = QPushButton(text)
            btn.setObjectName(f"question-action-{action}")
            btn.setIcon(action_icon(action))
            btn.setIconSize(QSize(18, 18))
            btn.setCursor(Qt.PointingHandCursor)
            btn.setMinimumHeight(40)
            btn.setStyleSheet(
                f"""
                QPushButton {{
                    background-color: {color};
                    color: #ffffff;
                    border: none;
                    border-radius: 8px;
                    padding: 8px 14px;
                    font-weight: 600;
                }}
                QPushButton:hover {{
                    background-color: {color};
                    border: 1px solid #ffffff;
                }}
                QPushButton:pressed {{
                    padding-top: 9px;
                    padding-bottom: 7px;
                }}
                """
            )
            btn.clicked.connect(lambda _=False, value=action: self._answer_question(value))
            buttons.addWidget(btn)
            self.question_action_buttons.append(btn)
        layout.addLayout(buttons)
        layout.addWidget(QLabel("Письма, по которым модель не смогла принять решение. Можно выбрать несколько: Ctrl или Shift."))
        layout.addWidget(self.questions_list)
        layout.addWidget(self.question_details)
        self.tabs.addTab(page, "Вопросы")

    def _build_rules_tab(self) -> None:
        page = QWidget()
        layout = QVBoxLayout(page)
        category_box = QWidget()
        category_form = QFormLayout(category_box)
        self.category_personal_edit = QLineEdit()
        self.category_receipt_edit = QLineEdit()
        self.category_spam_edit = QLineEdit()
        self.category_trash_edit = QLineEdit()
        category_form.addRow(QLabel("Правила категорий для модели. Их можно изменить и сохранить."))
        category_form.addRow("Личное", self.category_personal_edit)
        category_form.addRow("Чек", self.category_receipt_edit)
        category_form.addRow("Спам", self.category_spam_edit)
        category_form.addRow("В корзину", self.category_trash_edit)
        save_categories_btn = QPushButton("Сохранить правила категорий")
        save_categories_btn.clicked.connect(self._save_category_rules)
        category_form.addRow(save_categories_btn)
        layout.addWidget(category_box)

        rules_row = QHBoxLayout()
        self.rules_list = QListWidget()
        self.rules_list.currentItemChanged.connect(self._show_rule)
        editor = QWidget()
        form = QFormLayout(editor)
        self.rule_name_edit = QLineEdit()
        self.rule_action_combo = QComboBox()
        for title, action in RULE_ACTIONS:
            self.rule_action_combo.addItem(title, action)
        self.rule_from_edit = QLineEdit()
        self.rule_subject_edit = QLineEdit()
        self.rule_body_edit = QLineEdit()
        self.rule_enabled = QCheckBox("Правило включено")
        form.addRow("Название", self.rule_name_edit)
        form.addRow("Категория", self.rule_action_combo)
        form.addRow("Отправитель содержит", self.rule_from_edit)
        form.addRow("Тема содержит", self.rule_subject_edit)
        form.addRow("Текст содержит", self.rule_body_edit)
        form.addRow(self.rule_enabled)
        new_btn = QPushButton("Новое правило")
        new_btn.clicked.connect(self._new_rule)
        save_btn = QPushButton("Сохранить правило")
        save_btn.clicked.connect(self._save_rule)
        del_btn = QPushButton("Удалить правило")
        del_btn.clicked.connect(self._delete_rule)
        form.addRow(new_btn)
        form.addRow(save_btn)
        form.addRow(del_btn)
        rules_row.addWidget(self.rules_list, 1)
        rules_row.addWidget(editor, 1)
        layout.addLayout(rules_row)
        self.tabs.addTab(page, "Правила")

    def _build_settings_tab(self) -> None:
        page = QWidget()
        form = QFormLayout(page)
        self.lm_url_edit = QLineEdit()
        self.lm_model_edit = QLineEdit()
        self.threshold_spin = QDoubleSpinBox()
        self.threshold_spin.setRange(0.1, 1.0)
        self.threshold_spin.setSingleStep(0.05)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(30, 3600)
        self.mail_limit_spin = QSpinBox()
        self.mail_limit_spin.setRange(1, 10000)
        self.mail_limit_spin.setValue(250)
        self.autostart_check = QCheckBox("Запускать вместе с Windows")
        self.lm_autostart_check = QCheckBox("Запускать LM Studio при старте агента")
        self.lm_autoselect_check = QCheckBox("Автоматически выбирать оптимальную модель")
        self.quit_on_close_check = QCheckBox("При закрытии окна полностью закрывать клиент")
        save_btn = QPushButton("Сохранить настройки")
        save_btn.clicked.connect(self._save_settings)
        start_lm_btn = QPushButton("Запустить LM Studio и загрузить модель")
        start_lm_btn.clicked.connect(self.start_lm_studio_bootstrap)
        form.addRow("Адрес LM Studio", self.lm_url_edit)
        form.addRow("Имя модели", self.lm_model_edit)
        form.addRow("Порог уверенности", self.threshold_spin)
        form.addRow("Интервал проверки, сек", self.interval_spin)
        form.addRow("Лимит загрузки писем", self.mail_limit_spin)
        form.addRow(self.autostart_check)
        form.addRow(self.lm_autostart_check)
        form.addRow(self.lm_autoselect_check)
        form.addRow(self.quit_on_close_check)
        form.addRow(save_btn)
        form.addRow(start_lm_btn)
        hint = QLabel(
            "Письма анализирует только локальная модель LM Studio. "
            "При старте агент сам запускает LM Studio и загружает модель, "
            "которая лучше всего подходит для сортировки почты на этом компьютере. "
            "Облачные сервисы ИИ не используются."
        )
        hint.setWordWrap(True)
        form.addRow(hint)
        self.tabs.addTab(page, "Настройки")

    def _build_tray(self) -> None:
        icon = self.style().standardIcon(QStyle.SP_ComputerIcon)
        self.setWindowIcon(icon)
        self.tray = QSystemTrayIcon(icon, self)
        menu = QMenu()
        open_action = QAction("Открыть", self)
        poll_action = QAction("Проверить почту", self)
        quit_action = QAction("Выход", self)
        open_action.triggered.connect(self.show_normal)
        poll_action.triggered.connect(self.start_mail_poll)
        quit_action.triggered.connect(self.quit_application)
        menu.addAction(open_action)
        menu.addAction(poll_action)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Local AI Mail Agent")
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason) -> None:
        if reason == QSystemTrayIcon.Trigger:
            self.show_normal()

    def show_normal(self) -> None:
        self.show()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, event) -> None:
        if self._quit_on_window_close():
            event.accept()
            self.quit_application()
            return
        event.ignore()
        self.hide()
        self.tray.showMessage("Local AI Mail Agent", "Приложение продолжает работать в трее.")

    def _quit_on_window_close(self) -> bool:
        return bool(self.controller.storage.load_settings().quit_on_window_close)

    def quit_application(self) -> None:
        self.shutdown_agent()
        QApplication.instance().quit()

    def shutdown_agent(self) -> None:
        if getattr(self, "_shutdown_done", False):
            return
        self._shutdown_done = True
        if self._lm_thread and self._lm_thread.isRunning():
            self._lm_thread.wait(8000)
        if self._mail_thread and self._mail_thread.isRunning():
            self._mail_thread.wait(8000)
        self.controller.unload_lm_model()
        self.tray.hide()

    def append_log(self, text: str) -> None:
        self.log_view.append(text)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def refresh_all(self) -> None:
        self._refresh_accounts()
        self._refresh_questions()
        self._refresh_rules()
        self._load_settings()

    def _fill_preset_fields(self) -> None:
        provider = self.provider_combo.currentData()
        dummy = apply_preset(Account(id="", email="", provider="", imap_host=""), provider)
        self.host_edit.setText(dummy.imap_host)
        self.personal_folder_edit.setText(dummy.personal_folder)
        self.receipt_folder_edit.setText(dummy.receipt_folder)
        self.spam_folder_edit.setText(dummy.spam_folder)
        self.trash_folder_edit.setText(dummy.trash_folder)

    def _refresh_accounts(self) -> None:
        self.accounts_list.clear()
        for account in self.controller.storage.list_accounts():
            item = QListWidgetItem(f"{account.email} ({account.provider})")
            item.setData(Qt.UserRole, account.id)
            self.accounts_list.addItem(item)

    def _refresh_questions(self) -> None:
        self.questions_list.clear()
        for question in self.controller.storage.list_pending_questions():
            item = QListWidgetItem(f"{question.subject} — {question.sender}")
            item.setData(Qt.UserRole, question.id)
            self.questions_list.addItem(item)

    def _refresh_rules(self) -> None:
        selected_id = ""
        current = self.rules_list.currentItem()
        if current:
            selected_id = current.data(Qt.UserRole) or ""
        self.rules_list.clear()
        restore_row = -1
        for index, rule in enumerate(self.controller.storage.list_rules()):
            state = "вкл" if rule.enabled else "выкл"
            title = ACTION_TITLES.get(rule.action, rule.action)
            item = QListWidgetItem(f"[{state}] {rule.name} → {title}")
            item.setData(Qt.UserRole, rule.id)
            self.rules_list.addItem(item)
            if rule.id == selected_id:
                restore_row = index
        if restore_row >= 0:
            self.rules_list.setCurrentRow(restore_row)

    def _load_settings(self) -> None:
        settings = self.controller.storage.load_settings()
        self.lm_url_edit.setText(settings.lm_studio_url)
        self.lm_model_edit.setText(settings.lm_studio_model)
        self.threshold_spin.setValue(settings.confidence_threshold)
        self.interval_spin.setValue(settings.poll_interval_seconds)
        self.mail_limit_spin.setValue(settings.mail_load_limit)
        self.category_personal_edit.setText(settings.category_personal)
        self.category_receipt_edit.setText(settings.category_receipt)
        self.category_spam_edit.setText(settings.category_spam)
        self.category_trash_edit.setText(settings.category_trash)
        self.autostart_check.setChecked(self.controller.autostart.is_enabled())
        self.lm_autostart_check.setChecked(settings.auto_start_lm_studio)
        self.lm_autoselect_check.setChecked(settings.auto_select_lm_model)
        self.quit_on_close_check.setChecked(settings.quit_on_window_close)

    def _restart_timer(self) -> None:
        settings = self.controller.storage.load_settings()
        self.timer.start(max(30, settings.poll_interval_seconds) * 1000)

    def _save_account(self) -> None:
        email = self.email_edit.text().strip()
        password = self.password_edit.text()
        if not email or not password:
            QMessageBox.warning(self, "Аккаунт", "Укажите email и пароль приложения.")
            return
        provider_name = self.provider_combo.currentData()
        account = apply_preset(
            Account(id=new_account_id(), email=email, provider="", imap_host=self.host_edit.text().strip()),
            provider_name,
        )
        if provider_name == "custom":
            account.imap_host = self.host_edit.text().strip()
        account.personal_folder = self.personal_folder_edit.text().strip() or account.personal_folder
        account.receipt_folder = self.receipt_folder_edit.text().strip() or account.receipt_folder
        account.spam_folder = self.spam_folder_edit.text().strip() or account.spam_folder
        account.trash_folder = self.trash_folder_edit.text().strip() or account.trash_folder
        self.controller.save_account(account, password)
        self.password_edit.clear()
        self._refresh_accounts()
        self.append_log(f"Сохранён аккаунт {email}")

    def _delete_account(self) -> None:
        item = self.accounts_list.currentItem()
        if not item:
            return
        account_id = item.data(Qt.UserRole)
        self.controller.delete_account(account_id)
        self._refresh_accounts()

    def _show_question(self, current: QListWidgetItem, _previous=None) -> None:
        self._show_selected_questions()

    def _show_selected_questions(self) -> None:
        items = self.questions_list.selectedItems()
        if not items:
            self.question_details.clear()
            return
        if len(items) > 1:
            lines = [f"Выбрано писем: {len(items)}", ""]
            for item in items:
                question = self.controller.storage.get_question(item.data(Qt.UserRole))
                if question:
                    lines.append(f"• {question.subject} — {question.sender}")
            self.question_details.setPlainText("\n".join(lines))
            return
        question = self.controller.storage.get_question(items[0].data(Qt.UserRole))
        if not question:
            return
        self.question_details.setPlainText(
            f"От: {question.sender}\nТема: {question.subject}\n\n{question.snippet}\n\nПричина: {question.reason}"
        )

    def _answer_question(self, action: str) -> None:
        items = self.questions_list.selectedItems()
        if not items:
            QMessageBox.information(self, "Вопросы", "Выберите одно или несколько писем.")
            return
        try:
            self.controller.answer_questions([item.data(Qt.UserRole) for item in items], action)
        except Exception as exc:
            QMessageBox.warning(self, "Не удалось применить решение", str(exc))
            return
        self.refresh_all()

    def _show_rule(self, current: QListWidgetItem, _previous=None) -> None:
        if not current:
            return
        rule = self.controller.storage.get_rule(current.data(Qt.UserRole))
        if not rule:
            return
        self.rule_name_edit.setText(rule.name)
        index = self.rule_action_combo.findData(rule.action)
        self.rule_action_combo.setCurrentIndex(index if index >= 0 else 0)
        self.rule_from_edit.setText(rule.match_from)
        self.rule_subject_edit.setText(rule.match_subject)
        self.rule_body_edit.setText(rule.match_body)
        self.rule_enabled.setChecked(rule.enabled)

    def _new_rule(self) -> None:
        self.rules_list.clearSelection()
        self.rules_list.setCurrentItem(None)
        self.rule_name_edit.clear()
        self.rule_action_combo.setCurrentIndex(0)
        self.rule_from_edit.clear()
        self.rule_subject_edit.clear()
        self.rule_body_edit.clear()
        self.rule_enabled.setChecked(True)

    def _save_rule(self) -> None:
        item = self.rules_list.currentItem()
        rule_id = item.data(Qt.UserRole) if item else ""
        rule = Rule(
            id=rule_id,
            name=self.rule_name_edit.text().strip() or "Новое правило",
            action=self.rule_action_combo.currentData() or "personal",
            enabled=self.rule_enabled.isChecked(),
            match_from=self.rule_from_edit.text().strip(),
            match_subject=self.rule_subject_edit.text().strip(),
            match_body=self.rule_body_edit.text().strip(),
        )
        if not any([rule.match_from, rule.match_subject, rule.match_body]):
            QMessageBox.warning(self, "Правило", "Укажите хотя бы одно условие.")
            return
        saved = self.controller.storage.save_rule(rule)
        self._refresh_rules()
        for row in range(self.rules_list.count()):
            if self.rules_list.item(row).data(Qt.UserRole) == saved.id:
                self.rules_list.setCurrentRow(row)
                break
        QMessageBox.information(self, "Правила", "Правило сохранено.")

    def _save_category_rules(self) -> None:
        settings = self.controller.storage.load_settings()
        settings.category_personal = self.category_personal_edit.text().strip() or AppSettings().category_personal
        settings.category_receipt = self.category_receipt_edit.text().strip() or AppSettings().category_receipt
        settings.category_spam = self.category_spam_edit.text().strip() or AppSettings().category_spam
        settings.category_trash = self.category_trash_edit.text().strip() or AppSettings().category_trash
        self.controller.save_settings(settings)
        QMessageBox.information(self, "Правила", "Правила категорий сохранены.")

    def _delete_rule(self) -> None:
        item = self.rules_list.currentItem()
        if not item:
            return
        self.controller.storage.delete_rule(item.data(Qt.UserRole))
        self._refresh_rules()

    def _save_settings(self) -> None:
        current = self.controller.storage.load_settings()
        settings = AppSettings(
            lm_studio_url=self.lm_url_edit.text().strip() or "http://127.0.0.1:1234/v1",
            lm_studio_model=self.lm_model_edit.text().strip() or "local-model",
            confidence_threshold=float(self.threshold_spin.value()),
            poll_interval_seconds=int(self.interval_spin.value()),
            mail_load_limit=int(self.mail_limit_spin.value()),
            autostart=self.autostart_check.isChecked(),
            auto_start_lm_studio=self.lm_autostart_check.isChecked(),
            auto_select_lm_model=self.lm_autoselect_check.isChecked(),
            quit_on_window_close=self.quit_on_close_check.isChecked(),
            category_personal=current.category_personal,
            category_receipt=current.category_receipt,
            category_spam=current.category_spam,
            category_trash=current.category_trash,
        )
        self.controller.save_settings(settings)
        self._restart_timer()
        QMessageBox.information(self, "Настройки", "Настройки сохранены.")
