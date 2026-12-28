"""Цикл обработки почты: правила, модель, вопросы пользователю."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Optional

from mail_agent.actions import ActionExecutor
from mail_agent.classifier import Classifier
from mail_agent.models import ASK_USER, Account, EmailMessage, PendingQuestion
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

    def process_account(self, account: Account, provider: MailProvider) -> ProcessReport:
        report = ProcessReport()
        report.lm_studio_online = self.classifier.client.is_available()
        provider.connect()
        try:
            messages = provider.list_recent() if hasattr(provider, "list_recent") else provider.list_unseen()
            for message in messages:
                if self.storage.is_processed(account.id, message.uid):
                    report.skipped += 1
                    continue
                if self._has_pending(account.id, message.uid):
                    report.skipped += 1
                    continue
                try:
                    self._handle_message(account, provider, message, report)
                except Exception as exc:
                    report.errors.append(f"{account.email} / {message.subject}: {exc}")
        finally:
            provider.close()
        return report

    def answer_question(self, question_id: str, action: str, provider: MailProvider) -> Optional[str]:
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
        provider.connect()
        try:
            if action != "skip":
                from mail_agent.models import Classification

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
            provider.close()

        proposed = self.learner.propose(message, action, question.id)
        saved = self.storage.save_rule(proposed)
        self.storage.answer_question(question.id, action, saved.id)
        self.storage.mark_processed(account.id, question.uid, question.message_id, action)
        return saved.id

    def _handle_message(
        self,
        account: Account,
        provider: MailProvider,
        message: EmailMessage,
        report: ProcessReport,
    ) -> None:
        rule = find_matching_rule(self.storage.list_rules(enabled_only=True), message)
        if rule:
            classification = classification_from_rule(rule)
        else:
            classification = self.classifier.classify(message)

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
            report.asked += 1
            return

        if classification.action == "skip":
            provider.mark_seen(message.uid)
            self.storage.mark_processed(account.id, message.uid, message.message_id, "skip")
            report.processed += 1
            return

        self.executor.apply(provider, account, message, classification)
        self.storage.mark_processed(account.id, message.uid, message.message_id, classification.action)
        report.processed += 1

    def _has_pending(self, account_id: str, uid: str) -> bool:
        return any(
            question.account_id == account_id and question.uid == uid
            for question in self.storage.list_pending_questions()
        )
