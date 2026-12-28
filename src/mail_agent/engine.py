"""Цикл обработки почты: правила, модель, вопросы пользователю."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from typing import Callable, Optional

from mail_agent.actions import ActionExecutor
from mail_agent.classifier import Classifier
from mail_agent.models import ASK_USER, Account, Classification, EmailMessage, PendingQuestion
from mail_agent.providers.base import MailProvider
from mail_agent.rule_learning import RuleLearner
from mail_agent.rules import classification_from_rule, find_matching_rule
from mail_agent.storage import Storage


@dataclass
class ProcessReport:
    processed: int = 0
    asked: int = 0
    skipped: int = 0
    errors: list[str] = field(default_factory=list)
    lm_studio_online: bool = True
    events: list[str] = field(default_factory=list)


ACTION_LABELS = {
    "personal": "личное",
    "receipt": "чек",
    "spam": "спам",
    "trash": "в корзину",
    "skip": "оставить",
    "ask_user": "спросить пользователя",
}


class MailEngine:
    def __init__(
        self,
        storage: Storage,
        classifier: Classifier,
        executor: Optional[ActionExecutor] = None,
        learner: Optional[RuleLearner] = None,
        provider_factory: Optional[Callable[[Account], MailProvider]] = None,
    ) -> None:
        self.storage = storage
        self.classifier = classifier
        self.executor = executor or ActionExecutor()
        self.learner = learner or RuleLearner(getattr(classifier, "client", None))
        self.provider_factory = provider_factory
        self.should_stop: Callable[[], bool] = lambda: False

    def process_account(
        self,
        account: Account,
        provider: MailProvider,
        on_event: Optional[Callable[[str], None]] = None,
        progress: Optional[Callable[[str], None]] = None,
    ) -> ProcessReport:
        report = ProcessReport()
        report.lm_studio_online = self.classifier.client.is_available()
        report_progress = progress or (lambda _text: None)
        provider.connect()
        try:
            messages = self._load_unsorted(account, provider, report, on_event, report_progress)
            total = len(messages)
            workers = self._worker_count()
            if workers <= 1 or total <= 1:
                for index, message in enumerate(messages, 1):
                    if self.should_stop():
                        break
                    subject = _short_subject(message.subject)
                    report_progress(f"Разбираю {index} из {total}: {subject}")
                    try:
                        self._handle_message(account, provider, message, report, on_event)
                    except Exception as exc:
                        error = f"{message.subject}: {exc}"
                        report.errors.append(error)
                        self._emit(report, on_event, f"Ошибка: {message.subject or '(без темы)'}")
            else:
                self._process_messages_parallel(
                    account,
                    provider,
                    messages,
                    report,
                    on_event,
                    report_progress,
                    workers,
                )
        finally:
            provider.close()
        return report

    def _process_messages_parallel(
        self,
        account: Account,
        provider: MailProvider,
        messages: list[EmailMessage],
        report: ProcessReport,
        on_event: Optional[Callable[[str], None]],
        progress: Callable[[str], None],
        workers: int,
    ) -> None:
        total = len(messages)
        report_lock = threading.Lock()
        imap_lock = threading.Lock()
        done = 0
        progress(f"Разбираю параллельно: 0 из {total}")

        def work(message: EmailMessage) -> None:
            if self.should_stop():
                return
            classification = self._classify_message(message)
            worker_provider, owned = self._borrow_provider(account, provider)
            try:
                if owned:
                    self._apply_classification(
                        account,
                        worker_provider,
                        message,
                        classification,
                        report,
                        on_event,
                        report_lock,
                    )
                else:
                    with imap_lock:
                        self._apply_classification(
                            account,
                            worker_provider,
                            message,
                            classification,
                            report,
                            on_event,
                            report_lock,
                        )
            finally:
                if owned:
                    worker_provider.close()

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(work, message): message for message in messages}
            for future in as_completed(futures):
                message = futures[future]
                try:
                    future.result()
                except Exception as exc:
                    with report_lock:
                        error = f"{message.subject}: {exc}"
                        report.errors.append(error)
                        self._emit(report, on_event, f"Ошибка: {message.subject or '(без темы)'}")
                done += 1
                progress(f"Разбираю параллельно: {done} из {total}")

    def _load_unsorted(
        self,
        account: Account,
        provider: MailProvider,
        report: ProcessReport,
        on_event: Optional[Callable[[str], None]],
        progress: Callable[[str], None],
    ) -> list[EmailMessage]:
        progress(f"Ищу письма в {account.email}")
        if hasattr(provider, "list_inbox_uids") and hasattr(provider, "fetch_messages"):
            unsorted_uids = []
            for uid in provider.list_inbox_uids():
                if self.storage.is_processed(account.id, uid) or self._has_pending(account.id, uid):
                    report.skipped += 1
                    continue
                unsorted_uids.append(uid)
            found = len(unsorted_uids)
            limit = max(1, int(self.storage.load_settings().mail_load_limit or 250))
            if found > limit:
                unsorted_uids = unsorted_uids[-limit:]
            progress(f"Загружаю письма {account.email}: 0 из {len(unsorted_uids)}")
            if found > len(unsorted_uids):
                self._emit(
                    report,
                    on_event,
                    f"Неотсортированных: {found}, загружаю {len(unsorted_uids)}",
                )

            def _fetch_progress(done: int, total: int) -> None:
                progress(f"Загружаю письма {account.email}: {done} из {total}")

            messages = (
                provider.fetch_messages(unsorted_uids, progress=_fetch_progress) if unsorted_uids else []
            )
            if found > len(unsorted_uids):
                return messages
        else:
            loaded = provider.list_recent() if hasattr(provider, "list_recent") else provider.list_unseen()
            messages = []
            for message in loaded:
                if self.storage.is_processed(account.id, message.uid) or self._has_pending(account.id, message.uid):
                    report.skipped += 1
                    continue
                messages.append(message)
            found = len(messages)
            limit = max(1, int(self.storage.load_settings().mail_load_limit or 250))
            if found > limit:
                messages = messages[-limit:]
                self._emit(report, on_event, f"Неотсортированных: {found}, загружаю {len(messages)}")
                return messages
        self._emit(report, on_event, f"Неотсортированных: {len(messages)}")
        return messages

    def answer_question(
        self,
        question_id: str,
        action: str,
        provider: MailProvider,
        manage_connection: bool = True,
    ) -> Optional[str]:
        question = self.storage.get_question(question_id)
        if not question or question.status != "pending":
            raise ValueError("Вопрос не найден или уже закрыт")
        account = self.storage.get_account(question.account_id)
        if not account:
            raise ValueError("Аккаунт для вопроса не найден")
        message = EmailMessage(
            account_id=question.account_id,
            uid=question.uid,
            message_id=question.message_id,
            folder=account.inbox_folder,
            sender=question.sender,
            subject=question.subject,
            snippet=question.snippet,
        )
        if manage_connection:
            provider.connect()
        try:
            if action != "skip":
                self.executor.apply(
                    provider,
                    account,
                    message,
                    Classification(
                        action=action,
                        confidence=1.0,
                        reason="Решение пользователя",
                        source="user",
                    ),
                )
            else:
                provider.mark_seen(message.uid)
        finally:
            if manage_connection:
                provider.close()

        proposed = self.learner.propose(message, action, question.id)
        saved = self.storage.save_rule(proposed)
        self.storage.answer_question(question.id, action, saved.id)
        self.storage.mark_processed(account.id, question.uid, question.message_id, action)
        return saved.id

    def answer_questions(
        self,
        question_ids: list[str],
        action: str,
        provider: MailProvider,
    ) -> tuple[int, list[str]]:
        workers = self._worker_count()
        if workers <= 1 or len(question_ids) <= 1:
            return self._answer_questions_sequential(question_ids, action, provider)
        return self._answer_questions_parallel(question_ids, action, provider, workers)

    def _answer_questions_sequential(
        self,
        question_ids: list[str],
        action: str,
        provider: MailProvider,
    ) -> tuple[int, list[str]]:
        applied = 0
        errors: list[str] = []
        provider.connect()
        try:
            for question_id in question_ids:
                try:
                    self.answer_question(question_id, action, provider, manage_connection=False)
                    applied += 1
                except Exception as exc:
                    errors.append(str(exc))
        finally:
            provider.close()
        return applied, errors

    def _answer_questions_parallel(
        self,
        question_ids: list[str],
        action: str,
        provider: MailProvider,
        workers: int,
    ) -> tuple[int, list[str]]:
        applied = 0
        errors: list[str] = []
        lock = threading.Lock()
        imap_lock = threading.Lock()
        shared_connected = False
        if not self.provider_factory:
            provider.connect()
            shared_connected = True

        def work(question_id: str) -> None:
            nonlocal applied
            question = self.storage.get_question(question_id)
            if not question or question.status != "pending":
                raise ValueError("Вопрос не найден или уже закрыт")
            account = self.storage.get_account(question.account_id)
            if not account:
                raise ValueError("Аккаунт для вопроса не найден")
            if self.provider_factory:
                worker_provider = self.provider_factory(account)
                worker_provider.connect()
                try:
                    self.answer_question(question_id, action, worker_provider, manage_connection=False)
                finally:
                    worker_provider.close()
            else:
                with imap_lock:
                    self._apply_user_action(question, action, provider)
                self._finish_user_answer(question, action)
            with lock:
                applied += 1

        try:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(work, question_id): question_id for question_id in question_ids}
                for future in as_completed(futures):
                    try:
                        future.result()
                    except Exception as exc:
                        with lock:
                            errors.append(str(exc))
        finally:
            if shared_connected:
                provider.close()
        return applied, errors

    def _apply_user_action(self, question: PendingQuestion, action: str, provider: MailProvider) -> None:
        account = self.storage.get_account(question.account_id)
        if not account:
            raise ValueError("Аккаунт для вопроса не найден")
        message = EmailMessage(
            account_id=question.account_id,
            uid=question.uid,
            message_id=question.message_id,
            folder=account.inbox_folder,
            sender=question.sender,
            subject=question.subject,
            snippet=question.snippet,
        )
        if action != "skip":
            self.executor.apply(
                provider,
                account,
                message,
                Classification(
                    action=action,
                    confidence=1.0,
                    reason="Решение пользователя",
                    source="user",
                ),
            )
        else:
            provider.mark_seen(message.uid)

    def _finish_user_answer(self, question: PendingQuestion, action: str) -> None:
        account = self.storage.get_account(question.account_id)
        if not account:
            raise ValueError("Аккаунт для вопроса не найден")
        message = EmailMessage(
            account_id=question.account_id,
            uid=question.uid,
            message_id=question.message_id,
            folder=account.inbox_folder,
            sender=question.sender,
            subject=question.subject,
            snippet=question.snippet,
        )
        proposed = self.learner.propose(message, action, question.id)
        saved = self.storage.save_rule(proposed)
        self.storage.answer_question(question.id, action, saved.id)
        self.storage.mark_processed(account.id, question.uid, question.message_id, action)

    def _handle_message(
        self,
        account: Account,
        provider: MailProvider,
        message: EmailMessage,
        report: ProcessReport,
        on_event: Optional[Callable[[str], None]] = None,
    ) -> None:
        classification = self._classify_message(message)
        self._apply_classification(account, provider, message, classification, report, on_event)

    def _classify_message(self, message: EmailMessage) -> Classification:
        rule = find_matching_rule(self.storage.list_rules(enabled_only=True), message)
        if rule:
            return classification_from_rule(rule)
        return self.classifier.classify(message)

    def _apply_classification(
        self,
        account: Account,
        provider: MailProvider,
        message: EmailMessage,
        classification: Classification,
        report: ProcessReport,
        on_event: Optional[Callable[[str], None]] = None,
        report_lock: Optional[threading.Lock] = None,
    ) -> None:
        action_label = ACTION_LABELS.get(classification.action, classification.action)
        subject = message.subject or "(без темы)"

        def emit(text: str) -> None:
            if report_lock:
                with report_lock:
                    self._emit(report, on_event, text)
            else:
                self._emit(report, on_event, text)

        def bump(field_name: str) -> None:
            if report_lock:
                with report_lock:
                    setattr(report, field_name, getattr(report, field_name) + 1)
            else:
                setattr(report, field_name, getattr(report, field_name) + 1)

        if classification.uncertain or classification.action == ASK_USER:
            self.storage.add_question(
                PendingQuestion(
                    id="",
                    account_id=account.id,
                    uid=message.uid,
                    message_id=message.message_id,
                    sender=message.sender,
                    subject=message.subject,
                    snippet=message.snippet,
                    reason=classification.reason,
                )
            )
            bump("asked")
            emit(f"Вопрос: {subject}")
            return

        if classification.action == "skip":
            provider.mark_seen(message.uid)
            self.storage.mark_processed(account.id, message.uid, message.message_id, "skip")
            bump("processed")
            emit(f"Оставить: {subject}")
            return

        self.executor.apply(provider, account, message, classification)
        self.storage.mark_processed(account.id, message.uid, message.message_id, classification.action)
        bump("processed")
        emit(f"{action_label.capitalize()}: {subject}")

    def _borrow_provider(self, account: Account, shared: MailProvider) -> tuple[MailProvider, bool]:
        if not self.provider_factory:
            return shared, False
        worker = self.provider_factory(account)
        worker.connect()
        return worker, True

    def _worker_count(self) -> int:
        value = int(self.storage.load_settings().parallel_workers or 1)
        return max(1, min(16, value))

    def _emit(
        self,
        report: ProcessReport,
        on_event: Optional[Callable[[str], None]],
        text: str,
    ) -> None:
        report.events.append(text)
        if on_event:
            on_event(text)

    def _has_pending(self, account_id: str, uid: str) -> bool:
        return any(
            question.account_id == account_id and question.uid == uid
            for question in self.storage.list_pending_questions()
        )


def _short_subject(subject: str, limit: int = 70) -> str:
    text = (subject or "").strip() or "(без темы)"
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
