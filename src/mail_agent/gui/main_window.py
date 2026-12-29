"""Главное окно приложения на русском языке."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QThread, QTimer, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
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
    QSplitter,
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
QUESTION_TOOLTIPS = {
    "personal": "Перемещает выбранные письма в папку личных и убирает их из входящих.",
    "receipt": "Перемещает выбранные письма в папку чеков и убирает их из входящих.",
    "spam": "Перемещает выбранные письма в папку спама. Это не корзина.",
    "trash": "Перемещает выбранные письма в корзину. Это не папка спама.",
    "skip": "Оставляет выбранные письма во входящих и закрывает вопрос без перемещения.",
}


def _add_tipped_row(form: QFormLayout, title: str, widget, text: str) -> None:
    label = QLabel(title)
    label.setToolTip(text)
    widget.setToolTip(text)
    form.addRow(label, widget)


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


class QuestionAnswerThread(QThread):
    log_line = Signal(str)
    queue_changed = Signal()
    finished_with_result = Signal(object)

    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller

    def run(self) -> None:
        errors: list[str] = []
        while True:
            item = self.controller.pop_user_action()
            self.queue_changed.emit()
            if not item:
                break
            try:
                message = self.controller.answer_questions(item["ids"], item["action"])
                self.log_line.emit(f"{item['title']}: {message}")
            except Exception as exc:
                errors.append(str(exc))
                self.log_line.emit(f"{item['title']}: ошибка — {exc}")
            self.queue_changed.emit()
        self.finished_with_result.emit({"ok": not errors, "error": "; ".join(errors)})


class RuleSummaryThread(QThread):
    finished_with_result = Signal(object)

    def __init__(self, controller) -> None:
        super().__init__()
        self.controller = controller

    def run(self) -> None:
        try:
            proposal = self.controller.summarize_rules()
            self.finished_with_result.emit(proposal)
        except Exception as exc:
            self.finished_with_result.emit(exc)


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
        self._answer_thread = None
        self._summary_thread = None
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
        if getattr(self, "_shutdown_done", False) or self.controller._shutting_down:
            return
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
        _add_tipped_row(
            form,
            "Провайдер",
            self.provider_combo,
            "Тип почты. Подставляет сервер IMAP и стандартные папки. "
            "Для Gmail и Яндекса меняет, куда агент перемещает личные письма, чеки, спам и корзину.",
        )
        _add_tipped_row(
            form,
            "Email",
            self.email_edit,
            "Адрес ящика, который агент будет проверять. Используется как логин IMAP, если не задано другое имя.",
        )
        _add_tipped_row(
            form,
            "Пароль приложения",
            self.password_edit,
            "Пароль приложения почты, не обычный пароль аккаунта. "
            "Хранится в Windows Credential Manager и нужен, чтобы читать и перемещать письма.",
        )
        _add_tipped_row(
            form,
            "IMAP сервер",
            self.host_edit,
            "Адрес сервера, с которого агент забирает письма. Для своего провайдера укажите его IMAP-сервер.",
        )
        _add_tipped_row(
            form,
            "Папка личных",
            self.personal_folder_edit,
            "Куда перемещаются письма категории «Личное». Письмо уходит из входящих и остаётся в этой папке.",
        )
        _add_tipped_row(
            form,
            "Папка чеков",
            self.receipt_folder_edit,
            "Куда перемещаются чеки и квитанции. Письмо уходит из входящих и остаётся в этой папке.",
        )
        _add_tipped_row(
            form,
            "Папка спама",
            self.spam_folder_edit,
            "Куда перемещается спам. Это не корзина: письмо помечается как спам и уходит из входящих.",
        )
        _add_tipped_row(
            form,
            "Корзина",
            self.trash_folder_edit,
            "Куда перемещается мусор. Письмо уходит из входящих в корзину и не считается спамом.",
        )
        add_btn = QPushButton("Сохранить аккаунт")
        add_btn.setToolTip("Сохраняет ящик и пароль. После этого агент начнёт проверять этот адрес.")
        add_btn.clicked.connect(self._save_account)
        del_btn = QPushButton("Удалить выбранный")
        del_btn.setToolTip("Удаляет выбранный ящик из агента и забывает его пароль. Письма в почте не удаляются.")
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
            btn.setToolTip(QUESTION_TOOLTIPS[action])
            btn.clicked.connect(lambda _=False, value=action: self._answer_question(value))
            buttons.addWidget(btn)
            self.question_action_buttons.append(btn)
        layout.addLayout(buttons)
        header = QHBoxLayout()
        header.addWidget(
            QLabel("Письма, по которым модель не смогла принять решение. Можно выбрать несколько: Ctrl или Shift.")
        )
        self.refresh_questions_btn = QPushButton("Обновить список")
        self.refresh_questions_btn.setToolTip(
            "Заново загружает письма с вопросами из локальной базы. "
            "Нужна, если список устарел после проверки почты или ответа на вопросы."
        )
        self.refresh_questions_btn.clicked.connect(lambda: self._refresh_questions())
        header.addWidget(self.refresh_questions_btn)
        layout.addLayout(header)

        self.questions_splitter = QSplitter(Qt.Vertical)
        self.questions_splitter.setChildrenCollapsible(False)
        self.questions_splitter.setToolTip("Потяните разделитель, чтобы изменить высоту списка, карточки письма, очереди и журнала.")

        list_pane = QWidget()
        list_layout = QVBoxLayout(list_pane)
        list_layout.setContentsMargins(0, 0, 0, 0)
        list_layout.addWidget(self.questions_list)

        details_pane = QWidget()
        details_layout = QVBoxLayout(details_pane)
        details_layout.setContentsMargins(0, 0, 0, 0)
        details_layout.addWidget(self.question_details)

        self.user_queue_status = QLabel("Очередь действий пуста, работа не идёт")
        self.user_queue_status.setWordWrap(True)
        self.user_queue_status.setToolTip(
            "Показывает, выполняется ли сейчас решение пользователя и что ещё стоит в очереди."
        )
        self.user_queue_list = QListWidget()
        self.user_queue_list.setToolTip("Очередь ваших действий. Верхняя строка выполняется или ждёт следующей.")
        self.user_action_log = QTextEdit()
        self.user_action_log.setReadOnly(True)
        self.user_action_log.setToolTip("Журнал только ваших действий. Действия модели пишутся на вкладке «Состояние».")

        queue_pane = QWidget()
        queue_layout = QVBoxLayout(queue_pane)
        queue_layout.setContentsMargins(0, 0, 0, 0)
        queue_layout.addWidget(self.user_queue_status)
        self.questions_bottom_splitter = QSplitter(Qt.Vertical)
        self.questions_bottom_splitter.setChildrenCollapsible(False)
        queue_box = QWidget()
        queue_box_layout = QVBoxLayout(queue_box)
        queue_box_layout.setContentsMargins(0, 0, 0, 0)
        queue_box_layout.addWidget(QLabel("Очередь действий пользователя"))
        queue_box_layout.addWidget(self.user_queue_list)
        log_box = QWidget()
        log_box_layout = QVBoxLayout(log_box)
        log_box_layout.setContentsMargins(0, 0, 0, 0)
        log_box_layout.addWidget(QLabel("Лог действий пользователя"))
        log_box_layout.addWidget(self.user_action_log)
        self.questions_bottom_splitter.addWidget(queue_box)
        self.questions_bottom_splitter.addWidget(log_box)
        self.questions_bottom_splitter.setStretchFactor(0, 1)
        self.questions_bottom_splitter.setStretchFactor(1, 1)
        queue_layout.addWidget(self.questions_bottom_splitter)

        self.questions_splitter.addWidget(list_pane)
        self.questions_splitter.addWidget(details_pane)
        self.questions_splitter.addWidget(queue_pane)
        self.questions_splitter.setStretchFactor(0, 3)
        self.questions_splitter.setStretchFactor(1, 2)
        self.questions_splitter.setStretchFactor(2, 2)
        self.questions_splitter.setSizes([240, 160, 180])
        layout.addWidget(self.questions_splitter, 1)
        self.tabs.addTab(page, "Вопросы")
        self._refresh_user_queue()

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
        _add_tipped_row(
            category_form,
            "Личное",
            self.category_personal_edit,
            "Как модель понимает личную переписку. Текст попадает в запрос к модели. "
            "После сохранения влияет на новые письма, для которых нет готового правила.",
        )
        _add_tipped_row(
            category_form,
            "Чек",
            self.category_receipt_edit,
            "Как модель понимает чеки, счета и оплаты. После сохранения меняет классификацию новых писем без правила.",
        )
        _add_tipped_row(
            category_form,
            "Спам",
            self.category_spam_edit,
            "Как модель отличает спам. Такие письма перемещаются в папку спама, а не в корзину.",
        )
        _add_tipped_row(
            category_form,
            "В корзину",
            self.category_trash_edit,
            "Как модель отличает мусор. Такие письма перемещаются в корзину, а не в папку спама.",
        )
        save_categories_btn = QPushButton("Сохранить правила категорий")
        save_categories_btn.setToolTip(
            "Записывает описания категорий. Следующая проверка почты уже использует новый текст для модели."
        )
        save_categories_btn.clicked.connect(self._save_category_rules)
        category_form.addRow(save_categories_btn)
        self.summarize_rules_btn = QPushButton("Суммаризировать правила")
        self.summarize_rules_btn.setToolTip(
            "Локальная модель проходит по всем правилам, включая неактивные, делает сводку "
            "и предлагает изменить категории или создать новое правило. "
            "Неактивные правила удаляются только после нажатия «Применить предложения»."
        )
        self.summarize_rules_btn.clicked.connect(self._summarize_rules)
        category_form.addRow(self.summarize_rules_btn)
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
        _add_tipped_row(
            form,
            "Название",
            self.rule_name_edit,
            "Имя правила в списке и в журнале. На саму сортировку не влияет, только на то, как правило отображается.",
        )
        _add_tipped_row(
            form,
            "Категория",
            self.rule_action_combo,
            "Что сделать с письмом, если правило сработало: личное, чек, спам, корзина или оставить во входящих. "
            "Включённое правило применяется раньше модели.",
        )
        _add_tipped_row(
            form,
            "Отправитель содержит",
            self.rule_from_edit,
            "Часть адреса или имени отправителя. Если заполнено, письмо должно содержать этот текст, иначе правило не сработает.",
        )
        _add_tipped_row(
            form,
            "Тема содержит",
            self.rule_subject_edit,
            "Часть темы письма. Если заполнено, тема должна содержать этот текст.",
        )
        _add_tipped_row(
            form,
            "Текст содержит",
            self.rule_body_edit,
            "Часть текста письма. Если заполнено, фрагмент или текст письма должен содержать эту строку.",
        )
        self.rule_enabled.setToolTip(
            "Включённое правило сортирует подходящие письма само. Выключенное сохраняется, но не применяется."
        )
        form.addRow(self.rule_enabled)
        new_btn = QPushButton("Новое правило")
        new_btn.setToolTip("Очищает форму, чтобы создать отдельное правило, не изменяя выбранное.")
        new_btn.clicked.connect(self._new_rule)
        save_btn = QPushButton("Сохранить правило")
        save_btn.setToolTip("Записывает правило. Включённое правило начнёт действовать со следующей проверки почты.")
        save_btn.clicked.connect(self._save_rule)
        del_btn = QPushButton("Удалить правило")
        del_btn.setToolTip("Удаляет выбранное правило. Уже отсортированные письма не возвращаются.")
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
        self.parallel_workers_spin = QSpinBox()
        self.parallel_workers_spin.setRange(1, 16)
        self.parallel_workers_spin.setValue(2)
        self.autostart_check = QCheckBox("Запускать вместе с Windows")
        self.lm_autostart_check = QCheckBox("Запускать LM Studio при старте агента")
        self.lm_autoselect_check = QCheckBox("Автоматически выбирать оптимальную модель")
        self.quit_on_close_check = QCheckBox("При закрытии окна полностью закрывать клиент")
        save_btn = QPushButton("Сохранить настройки")
        save_btn.setToolTip(
            "Записывает настройки этой вкладки. Интервал, лимит, порог и параметры LM Studio "
            "начинают действовать сразу, без перезапуска."
        )
        save_btn.clicked.connect(self._save_settings)
        start_lm_btn = QPushButton("Запустить LM Studio и загрузить модель")
        start_lm_btn.setToolTip(
            "Сразу открывает LM Studio, включает локальный сервер и загружает модель. "
            "Если программа ещё не готова, делается до 5 попыток. Не меняет сохранённые настройки."
        )
        start_lm_btn.clicked.connect(self.start_lm_studio_bootstrap)
        self.clear_data_btn = QPushButton("Очистить данные приложения")
        self.clear_data_btn.setToolTip(
            "Удаляет аккаунты, пароли, правила, вопросы, настройки и журнал. "
            "Письма в почтовых ящиках не трогает. После очистки агент запускается как в первый раз."
        )
        self.clear_data_btn.clicked.connect(self._clear_app_data)
        _add_tipped_row(
            form,
            "Адрес LM Studio",
            self.lm_url_edit,
            "Адрес локального сервера LM Studio. Агент отправляет письма только сюда. "
            "Если адрес неверный, модель считается недоступной и спорные письма попадают в «Вопросы».",
        )
        _add_tipped_row(
            form,
            "Имя модели",
            self.lm_model_edit,
            "Какую установленную модель загружать, если автовыбор выключен. "
            "Влияет на скорость и точность сортировки. Неверное имя не даст модели загрузиться.",
        )
        _add_tipped_row(
            form,
            "Порог уверенности",
            self.threshold_spin,
            "Минимальная уверенность модели для автоматического действия. "
            "Ниже порога письмо не сортируется и ждёт вас во вкладке «Вопросы». "
            "Выше порог — меньше автоматических действий, ниже — больше.",
        )
        _add_tipped_row(
            form,
            "Интервал проверки, сек",
            self.interval_spin,
            "Как часто агент сам проверяет почту, пока программа работает. "
            "Меньше интервал — чаще обращения к почте и модели. Минимум 30 секунд.",
        )
        _add_tipped_row(
            form,
            "Лимит загрузки писем",
            self.mail_limit_spin,
            "Сколько самых новых неотсортированных писем брать за одну проверку. "
            "Остальные ждут следующей. Меньше лимит — проверка быстрее, больше — обрабатывается больше писем сразу.",
        )
        _add_tipped_row(
            form,
            "Параллельная обработка",
            self.parallel_workers_spin,
            "Сколько писем и ваших решений агент обрабатывает одновременно. "
            "1 — по очереди. Больше потоков ускоряет разбор и применение действий, "
            "но сильнее нагружает LM Studio и почтовый сервер.",
        )
        self.autostart_check.setToolTip(
            "Добавляет агент в автозагрузку Windows. Влияет только на запуск после входа в систему, не на сортировку писем."
        )
        self.lm_autostart_check.setToolTip(
            "При запуске агента открывает LM Studio и включает локальный сервер. "
            "Если выключено, модель нужно запустить самому, иначе письма без правила попадут в «Вопросы»."
        )
        self.lm_autoselect_check.setToolTip(
            "Агент сам выбирает установленную модель, которая лучше подходит этому компьютеру. "
            "Если выключено, загружается модель из поля «Имя модели»."
        )
        self.quit_on_close_check.setToolTip(
            "Крестик окна полностью закрывает агент и выгружает модель из памяти. "
            "Если выключено, окно прячется в трей, а проверка почты продолжается."
        )
        form.addRow(self.autostart_check)
        form.addRow(self.lm_autostart_check)
        form.addRow(self.lm_autoselect_check)
        form.addRow(self.quit_on_close_check)
        form.addRow(save_btn)
        form.addRow(start_lm_btn)
        form.addRow(self.clear_data_btn)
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
        self.timer.stop()
        self.controller.begin_shutdown()
        if self._lm_thread and self._lm_thread.isRunning():
            self._lm_thread.wait(180000)
        if self._mail_thread and self._mail_thread.isRunning():
            self._mail_thread.wait(180000)
        if self._answer_thread and self._answer_thread.isRunning():
            self._answer_thread.wait(180000)
        if self._summary_thread and self._summary_thread.isRunning():
            self._summary_thread.wait(180000)
        self.controller.unload_lm_model()
        self.tray.hide()

    def append_log(self, text: str) -> None:
        self.log_view.append(text)

    def append_user_log(self, text: str) -> None:
        self.user_action_log.append(text)

    def set_status(self, text: str) -> None:
        self.status_label.setText(text)

    def refresh_all(self) -> None:
        self._refresh_accounts()
        self._refresh_questions()
        self._refresh_rules()
        self._refresh_user_queue()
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
        selected_ids = {
            item.data(Qt.UserRole)
            for item in self.questions_list.selectedItems()
            if item.data(Qt.UserRole)
        }
        self.questions_list.clear()
        for question in self.controller.storage.list_pending_questions():
            item = QListWidgetItem(f"{question.subject} — {question.sender}")
            item.setData(Qt.UserRole, question.id)
            self.questions_list.addItem(item)
            if question.id in selected_ids:
                item.setSelected(True)
        self._show_selected_questions()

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
        self.parallel_workers_spin.setValue(settings.parallel_workers)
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
        question_ids = [item.data(Qt.UserRole) for item in items]
        title = f"{ACTION_TITLES.get(action, action)} для {len(question_ids)} писем"
        queued = self.controller.enqueue_user_action(question_ids, action, title)
        self.append_user_log(f"В очередь: {title}")
        self._refresh_user_queue()
        self.set_status(f"В очереди действий: {queued}")
        if self._answer_thread and self._answer_thread.isRunning():
            return
        self._answer_thread = QuestionAnswerThread(self.controller)
        self._answer_thread.log_line.connect(self.append_user_log)
        self._answer_thread.queue_changed.connect(self._refresh_user_queue)
        self._answer_thread.finished_with_result.connect(self._on_answers_finished)
        self._answer_thread.start()

    def _on_answers_finished(self, result) -> None:
        self._refresh_user_queue()
        if not result.get("ok"):
            QMessageBox.warning(self, "Не удалось применить решение", result.get("error") or "Неизвестная ошибка")
        self.refresh_all()
        busy, pending = self.controller.user_queue_snapshot()
        if pending and not (self._answer_thread and self._answer_thread.isRunning()):
            self._answer_thread = QuestionAnswerThread(self.controller)
            self._answer_thread.log_line.connect(self.append_user_log)
            self._answer_thread.queue_changed.connect(self._refresh_user_queue)
            self._answer_thread.finished_with_result.connect(self._on_answers_finished)
            self._answer_thread.start()

    def _refresh_user_queue(self) -> None:
        busy, pending = self.controller.user_queue_snapshot()
        self.user_queue_list.clear()
        if busy:
            self.user_queue_list.addItem(f"Сейчас: {busy}")
        for title in pending:
            self.user_queue_list.addItem(f"Ждёт: {title}")
        if busy:
            extra = f", в очереди ещё {len(pending)}" if pending else ""
            self.user_queue_status.setText(f"Идёт работа: {busy}{extra}")
        elif pending:
            self.user_queue_status.setText(f"В очереди действий: {len(pending)}")
        else:
            self.user_queue_status.setText("Очередь действий пуста, работа не идёт")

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

    def _summarize_rules(self) -> None:
        if self._summary_thread and self._summary_thread.isRunning():
            QMessageBox.information(self, "Правила", "Сводка правил уже выполняется.")
            return
        self.summarize_rules_btn.setEnabled(False)
        self.set_status("Суммаризирую правила...")
        self.append_log("Суммаризирую правила локальной моделью")
        self._summary_thread = RuleSummaryThread(self.controller)
        self._summary_thread.finished_with_result.connect(self._on_rules_summarized)
        self._summary_thread.start()

    def _on_rules_summarized(self, result) -> None:
        self.summarize_rules_btn.setEnabled(True)
        self.refresh_all()
        if isinstance(result, Exception):
            QMessageBox.warning(self, "Правила", str(result))
            return
        for note in result.notes:
            self.append_log(note)
        if result.error and not result.summary:
            QMessageBox.warning(self, "Правила", result.error)
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("Сводка правил")
        box = QVBoxLayout(dialog)
        details = QTextEdit()
        details.setReadOnly(True)
        lines = [result.summary, ""]
        if result.inactive_count:
            lines.append(
                f"Неактивных правил: {result.inactive_count}. "
                "Они будут удалены только после нажатия «Применить предложения»."
            )
        if result.has_category_changes():
            lines.append("Предлагаемые изменения категорий:")
            if result.category_personal:
                lines.append(f"• Личное: {result.category_personal}")
            if result.category_receipt:
                lines.append(f"• Чек: {result.category_receipt}")
            if result.category_spam:
                lines.append(f"• Спам: {result.category_spam}")
            if result.category_trash:
                lines.append(f"• В корзину: {result.category_trash}")
        if result.new_rule:
            lines.append(
                "Новое правило: "
                f"{result.new_rule.name} → {ACTION_TITLES.get(result.new_rule.action, result.new_rule.action)}"
            )
        if result.error:
            lines.append(result.error)
        details.setPlainText("\n".join(lines))
        box.addWidget(details)
        buttons = QDialogButtonBox()
        apply_btn = buttons.addButton("Применить предложения", QDialogButtonBox.AcceptRole)
        buttons.addButton("Закрыть", QDialogButtonBox.RejectRole)
        apply_btn.setEnabled(
            not result.error
            and (result.has_category_changes() or result.new_rule is not None or result.inactive_count > 0)
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        box.addWidget(buttons)
        if dialog.exec() == QDialog.Accepted:
            deleted = self.controller.apply_rule_summary(result)
            self.refresh_all()
            QMessageBox.information(
                self,
                "Правила",
                "Предложения применены. "
                + (f"Удалено неактивных правил: {deleted}. " if deleted else "")
                + ("Новое правило сохранено выключенным." if result.new_rule else ""),
            )
        self.set_status("Сводка правил готова")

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
            parallel_workers=int(self.parallel_workers_spin.value()),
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

    def _clear_app_data(self) -> None:
        answer = QMessageBox.question(
            self,
            "Очистить данные",
            "Удалить все локальные данные агента: аккаунты, пароли, правила, вопросы, настройки и журнал?\n"
            "Письма в почте останутся на месте.",
        )
        if answer != QMessageBox.Yes:
            return
        try:
            self.controller.clear_all_data()
        except Exception as exc:
            QMessageBox.warning(self, "Очистить данные", str(exc))
            return
        self.refresh_all()
        self.log_view.clear()
        self.user_action_log.clear()
        self.set_status("Данные приложения очищены")
        self.append_log("Данные приложения очищены")
        QMessageBox.information(self, "Очистить данные", "Локальные данные агента удалены.")
