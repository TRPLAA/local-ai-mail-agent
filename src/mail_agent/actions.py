"""Применение трёх встроенных действий к почтовому ящику."""

from __future__ import annotations

from mail_agent.models import BUILTIN_ACTIONS, Account, Classification, EmailMessage
from mail_agent.providers.base import MailProvider

PERSONAL_FLAG = "$MailAgentPersonal"
RECEIPT_FLAG = "$MailAgentReceipt"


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
        if action == "spam":
            if classification.confidence < 0.7 and classification.source != "rule" and classification.source != "user":
                raise ActionError("Спам можно перемещать в корзину только при достаточной уверенности")
            return self.move_spam_to_trash(provider, account, message)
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

    def move_spam_to_trash(self, provider: MailProvider, account: Account, message: EmailMessage) -> str:
        provider.ensure_folder(account.trash_folder)
        provider.move_to_folder(message.uid, account.trash_folder)
        return "spam"
