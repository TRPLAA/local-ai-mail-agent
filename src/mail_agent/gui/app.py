"""Запуск GUI, фоновая проверка почты и smoke-тест."""

from __future__ import annotations

import os
import sys
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Optional

from mail_agent.autostart import AutostartManager
from mail_agent.classifier import Classifier, build_system_prompt
from mail_agent.data_cleanup import clear_user_data
from mail_agent.engine import MailEngine
from mail_agent.llm.lmstudio import LmStudioClient
from mail_agent.llm.lmstudio_runtime import LmStudioRuntime, LmStudioRuntimeError, RuntimeResult
from mail_agent.models import Account, AppSettings
from mail_agent.providers.imap_client import ImapMailProvider
from mail_agent.rule_learning import RuleLearner
from mail_agent.rule_summary import RuleSummarizer, RuleSummaryProposal, apply_rule_summary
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
        self._user_queue: list[dict] = []
        self._user_queue_lock = threading.Lock()
        self._user_busy_label = ""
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
        self.engine.should_stop = lambda: self._shutting_down
        self.rule_summarizer = RuleSummarizer(client)

    def save_account(self, account: Account, password: str) -> None:
        self.storage.upsert_account(account)
        self.secrets.save_password(account.id, password)

    def delete_account(self, account_id: str) -> None:
        self.storage.delete_account(account_id)
        self.secrets.delete_password(account_id)

    def clear_all_data(self) -> None:
        if self._busy or self._lm_busy:
            raise RuntimeError("Дождитесь окончания текущей проверки или запуска LM Studio")
        with self._user_queue_lock:
            if self._user_queue or self._user_busy_label:
                raise RuntimeError("Дождитесь окончания очереди действий пользователя")
        clear_user_data(self.storage, self.secrets, self.autostart)
        self.storage = Storage()
        self.reload_engine()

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

    def answer_questions(self, question_ids: list[str], action: str) -> str:
        if self._shutting_down:
            raise ValueError("Агент завершает работу")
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
            if self._shutting_down:
                break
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
            return "Решение сохранено. Проверьте предложенное правило на вкладке «Правила»."
        status = f"Решение применено к {applied} письмам. Проверьте предложенные правила на вкладке «Правила»."
        if errors:
            status += " Ошибки: " + "; ".join(errors)
        return status

    def enqueue_user_action(self, question_ids: list[str], action: str, title: str) -> int:
        with self._user_queue_lock:
            self._user_queue.append(
                {
                    "ids": list(question_ids),
                    "action": action,
                    "title": title,
                }
            )
            return len(self._user_queue)

    def pop_user_action(self) -> Optional[dict]:
        with self._user_queue_lock:
            if not self._user_queue:
                self._user_busy_label = ""
                return None
            item = self._user_queue.pop(0)
            self._user_busy_label = item["title"]
            return item

    def user_queue_snapshot(self) -> tuple[str, list[str]]:
        with self._user_queue_lock:
            pending = [item["title"] for item in self._user_queue]
            return self._user_busy_label, pending

    def summarize_rules(self) -> RuleSummaryProposal:
        settings = self.storage.load_settings()
        rules = self.storage.list_rules()
        proposal = self.rule_summarizer.summarize(settings, rules)
        deleted = self.storage.delete_disabled_rules()
        proposal.deleted_inactive = deleted
        if deleted:
            proposal.notes.append(f"Удалено неактивных правил: {deleted}")
        return proposal

    def apply_rule_summary(self, proposal: RuleSummaryProposal) -> None:
        settings = self.storage.load_settings()
        apply_rule_summary(settings, proposal)
        self.save_settings(settings)
        if proposal.new_rule:
            self.storage.save_rule(proposal.new_rule)

    def begin_shutdown(self) -> None:
        self._shutting_down = True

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
