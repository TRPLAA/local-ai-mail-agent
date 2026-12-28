"""Запуск GUI, фоновая проверка почты и smoke-тест."""

from __future__ import annotations

import os
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from mail_agent.autostart import AutostartManager
from mail_agent.classifier import Classifier, build_system_prompt
from mail_agent.engine import MailEngine
from mail_agent.llm.lmstudio import LmStudioClient
from mail_agent.llm.lmstudio_runtime import LmStudioRuntime, LmStudioRuntimeError, RuntimeResult
from mail_agent.models import Account, AppSettings
from mail_agent.providers.imap_client import ImapMailProvider
from mail_agent.rule_learning import RuleLearner
from mail_agent.secrets_store import SecretStore
from mail_agent.storage import Storage


@dataclass
class PollResult:
    status: str
    short_status: str
    processed: int = 0
    asked: int = 0
    errors: list[str] = field(default_factory=list)


class AppController:
    def __init__(self, storage: Optional[Storage] = None) -> None:
        self.storage = storage or Storage()
        self.secrets = SecretStore()
        self.autostart = AutostartManager()
        self.window = None
        self._busy = False
        self._lm_busy = False
        self._shutting_down = False
        self.lm_runtime = LmStudioRuntime()
        self.reload_engine()

    def attach_window(self, window) -> None:
        self.window = window

    def reload_engine(self) -> None:
        settings = self.storage.load_settings()
        client = LmStudioClient(settings.lm_studio_url, settings.lm_studio_model)
        classifier = Classifier(
            client,
            settings.confidence_threshold,
            system_prompt=build_system_prompt(settings),
        )
        self.engine = MailEngine(
            self.storage,
            classifier,
            learner=RuleLearner(client),
            provider_factory=lambda account: ImapMailProvider(account, self.secrets),
        )

    def save_account(self, account: Account, password: str) -> None:
        self.storage.upsert_account(account)
        self.secrets.save_password(account.id, password)

    def delete_account(self, account_id: str) -> None:
        self.storage.delete_account(account_id)
        self.secrets.delete_password(account_id)

    def save_settings(self, settings: AppSettings) -> None:
        self.storage.save_settings(settings)
        self.autostart.set_enabled(settings.autostart)
        self.reload_engine()

    def ensure_lm_studio(self, progress=None) -> RuntimeResult:
        if self._shutting_down:
            return RuntimeResult(ok=False, message="Агент завершает работу")
        if self._lm_busy:
            return RuntimeResult(ok=False, message="LM Studio уже запускается")
        self._lm_busy = True
        report = progress or (lambda _text: None)
        try:
            settings = self.storage.load_settings()
            result = self.lm_runtime.ensure_ready(settings, progress=report)
            if self._shutting_down:
                self.lm_runtime.unload_model(result.model_key or settings.lm_studio_model)
                return RuntimeResult(ok=True, message="Агент завершает работу, модель выгружается")
            if result.model_key:
                settings.lm_studio_model = result.model_key
                self.storage.save_settings(settings)
                self.reload_engine()
            if result.choice_reason:
                report(result.choice_reason)
            report(result.message)
            return result
        except LmStudioRuntimeError as exc:
            message = f"LM Studio: {exc}"
            report(message)
            return RuntimeResult(ok=False, message=message)
        finally:
            self._lm_busy = False

    def poll_mail(self, progress=None, log=None) -> PollResult:
        if self._shutting_down:
            return PollResult(status="Агент завершает работу", short_status="Остановлено")
        if self._busy:
            return PollResult(status="Проверка почты уже выполняется", short_status="Проверка уже идёт")
        self._busy = True
        report_progress = progress or (lambda _text: None)
        report_log = log or (lambda _text: None)
        try:
            report_progress("Подключаюсь к почте")
            self.reload_engine()
            online = self.engine.classifier.client.is_available()
            accounts = [account for account in self.storage.list_accounts() if account.enabled]
            if not accounts:
                return PollResult(
                    status="Добавьте хотя бы один почтовый аккаунт.",
                    short_status="Нет аккаунта",
                )
            asked = 0
            processed = 0
            errors: list[str] = []
            for account in accounts:
                if self._shutting_down:
                    break
                report_progress(f"Открываю ящик {account.email}")
                provider = ImapMailProvider(account, self.secrets)
                try:
                    report = self.engine.process_account(
                        account,
                        provider,
                        on_event=report_log,
                        progress=report_progress,
                    )
                except Exception as exc:
                    errors.append(f"{account.email}: {exc}")
                    continue
                asked += report.asked
                processed += report.processed
                errors.extend(report.errors)
            lm_text = "LM Studio доступен" if online else "LM Studio недоступен"
            status = f"{lm_text}. Обработано: {processed}. Вопросов: {asked}."
            if errors:
                status += " Ошибки: " + "; ".join(errors)
                short = f"Ошибка, обработано {processed}"
            elif processed == 0 and asked == 0:
                short = "Неотсортированных нет"
            else:
                short = f"Готово: {processed}, вопросов {asked}"
            return PollResult(
                status=status,
                short_status=short,
                processed=processed,
                asked=asked,
                errors=errors,
            )
        except Exception as exc:
            return PollResult(
                status=f"Не удалось проверить почту: {exc}",
                short_status="Ошибка проверки",
                errors=[str(exc)],
            )
        finally:
            self._busy = False

    def answer_question(self, question_id: str, action: str) -> None:
        self.answer_questions([question_id], action)

    def answer_questions(self, question_ids: list[str], action: str) -> None:
        if not question_ids:
            raise ValueError("Выберите хотя бы одно письмо")
        grouped: dict[str, list[str]] = defaultdict(list)
        for question_id in question_ids:
            question = self.storage.get_question(question_id)
            if not question:
                raise ValueError("Вопрос не найден")
            grouped[question.account_id].append(question_id)
        applied = 0
        errors: list[str] = []
        for account_id, ids in grouped.items():
            account = self.storage.get_account(account_id)
            if not account:
                errors.append("Аккаунт не найден")
                continue
            provider = ImapMailProvider(account, self.secrets)
            count, account_errors = self.engine.answer_questions(ids, action, provider)
            applied += count
            errors.extend(account_errors)
        if errors and applied == 0:
            raise ValueError("; ".join(errors))
        if applied == 1 and not errors:
            self._status("Решение сохранено. Проверьте предложенное правило на вкладке «Правила».")
            return
        status = f"Решение применено к {applied} письмам. Проверьте предложенные правила на вкладке «Правила»."
        if errors:
            status += " Ошибки: " + "; ".join(errors)
        self._status(status)

    def unload_lm_model(self) -> RuntimeResult:
        self._shutting_down = True
        settings = self.storage.load_settings()
        try:
            result = self.lm_runtime.unload_model(settings.lm_studio_model)
        except Exception as exc:
            result = RuntimeResult(ok=False, message=f"Не удалось выгрузить модель: {exc}")
        self._status(result.message)
        return result

    def _status(self, text: str) -> None:
        if self.window:
            self.window.set_status(text)
            self.window.append_log(text)


def run_app() -> int:
    from PySide6.QtWidgets import QApplication

    from mail_agent.gui.main_window import MainWindow

    app = QApplication.instance() or QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    controller = AppController()
    window = MainWindow(controller)
    controller.attach_window(window)
    window.show()
    window.start_lm_studio_bootstrap()
    window.start_mail_poll_after_startup()
    app.aboutToQuit.connect(window.shutdown_agent)
    return app.exec()


def smoke_start() -> int:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from mail_agent.gui.main_window import MainWindow
    from mail_agent.paths import user_data_dir

    user_data_dir()
    app = QApplication.instance() or QApplication(["mail-agent-smoke"])
    controller = AppController()
    window = MainWindow(controller)
    controller.attach_window(window)
    window.show()
    app.processEvents()
    window.hide()
    window.tray.hide()
    return 0
