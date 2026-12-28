"""Применение встроенных действий к почтовому ящику."""

from __future__ import annotations

from mail_agent.models import BUILTIN_ACTIONS, MOVE_ACTIONS, Account, Classification, EmailMessage
from mail_agent.providers.base import MailProvider

PERSONAL_FLAG = "$MailAgentPersonal"
RECEIPT_FLAG = "$MailAgentReceipt"
SPAM_FLAG = "$MailAgentSpam"


class ActionError(Exception):
    pass


class ActionExecutor:
    def apply(
        self,
        provider: MailProvider,
        account: Account,
        message: EmailMessage,
        classification: Classification,
    ) -> str:
        action = classification.action
        if classification.uncertain or action not in BUILTIN_ACTIONS:
            raise ActionError("Нельзя применять действие без уверенной классификации")
        if action == "personal":
            return self.mark_personal(provider, account, message)
        if action == "receipt":
            return self.mark_receipt(provider, account, message)
        if action in MOVE_ACTIONS:
            if classification.confidence < 0.7 and classification.source not in {"rule", "user"}:
                raise ActionError("Спам и корзину можно применять только при достаточной уверенности")
            if action == "spam":
                return self.move_to_spam(provider, account, message)
            return self.move_to_trash(provider, account, message)
        raise ActionError(f"Неизвестное действие: {action}")

    def mark_personal(self, provider: MailProvider, account: Account, message: EmailMessage) -> str:
        provider.ensure_folder(account.personal_folder)
        provider.copy_to_folder(message.uid, account.personal_folder)
        provider.add_flag(message.uid, PERSONAL_FLAG)
        provider.mark_seen(message.uid)
        return "personal"

    def mark_receipt(self, provider: MailProvider, account: Account, message: EmailMessage) -> str:
        provider.ensure_folder(account.receipt_folder)
        provider.copy_to_folder(message.uid, account.receipt_folder)
        provider.add_flag(message.uid, RECEIPT_FLAG)
        provider.mark_seen(message.uid)
        return "receipt"

    def move_to_spam(self, provider: MailProvider, account: Account, message: EmailMessage) -> str:
        provider.ensure_folder(account.spam_folder)
        provider.add_flag(message.uid, SPAM_FLAG)
        provider.move_to_folder(message.uid, account.spam_folder)
        return "spam"

    def move_to_trash(self, provider: MailProvider, account: Account, message: EmailMessage) -> str:
        provider.ensure_folder(account.trash_folder)
        provider.move_to_folder(message.uid, account.trash_folder)
        return "trash"
