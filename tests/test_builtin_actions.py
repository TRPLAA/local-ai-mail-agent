import pytest

from mail_agent.actions import PERSONAL_FLAG, RECEIPT_FLAG, SPAM_FLAG, ActionError, ActionExecutor
from mail_agent.models import Account, Classification, EmailMessage
from mail_agent.providers.presets import apply_preset
from tests.fakes import FakeMailProvider


def _setup(provider_name="gmail"):
    account = apply_preset(
        Account(id="acc", email="user@example.com", provider="", imap_host=""),
        provider_name,
    )
    provider = FakeMailProvider(account)
    message = EmailMessage(
        account_id=account.id,
        uid="42",
        message_id="<42>",
        folder="INBOX",
        sender="a@b.c",
        subject="Тема",
        snippet="Текст",
    )
    provider.add_message(message)
    return account, provider, message, ActionExecutor()


def test_personal_moves_to_personal_folder_and_does_not_trash():
    account, provider, message, executor = _setup("yandex")
    result = executor.apply(
        provider,
        account,
        message,
        Classification(action="personal", confidence=0.9, reason="друг"),
    )
    assert result == "personal"
    assert message.uid in provider.mailbox.folders[account.personal_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert message.uid not in provider.mailbox.folders.get(account.trash_folder, [])
    assert provider.mailbox.moves == [(message.uid, account.personal_folder)]
    assert provider.mailbox.copies == []
    assert PERSONAL_FLAG in provider.mailbox.flags[message.uid]


def test_receipt_moves_to_receipt_folder_and_does_not_trash():
    account, provider, message, executor = _setup("gmail")
    executor.apply(
        provider,
        account,
        message,
        Classification(action="receipt", confidence=0.93, reason="чек"),
    )
    assert message.uid in provider.mailbox.folders[account.receipt_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert RECEIPT_FLAG in provider.mailbox.flags[message.uid]
    assert provider.mailbox.moves == [(message.uid, account.receipt_folder)]
    assert provider.mailbox.copies == []


def test_spam_moves_to_spam_folder_and_not_trash():
    account, provider, message, executor = _setup("gmail")
    executor.apply(
        provider,
        account,
        message,
        Classification(action="spam", confidence=0.95, reason="реклама"),
    )
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert message.uid in provider.mailbox.folders[account.spam_folder]
    assert message.uid not in provider.mailbox.folders.get(account.trash_folder, [])
    assert provider.mailbox.moves == [(message.uid, account.spam_folder)]
    assert SPAM_FLAG in provider.mailbox.flags[message.uid]


def test_trash_moves_to_trash_folder():
    account, provider, message, executor = _setup("gmail")
    executor.apply(
        provider,
        account,
        message,
        Classification(action="trash", confidence=0.95, reason="мусор"),
    )
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert message.uid in provider.mailbox.folders[account.trash_folder]
    assert message.uid not in provider.mailbox.folders.get(account.spam_folder, [])
    assert provider.mailbox.moves == [(message.uid, account.trash_folder)]


def test_uncertain_classification_cannot_delete_or_move():
    account, provider, message, executor = _setup()
    with pytest.raises(ActionError):
        executor.apply(
            provider,
            account,
            message,
            Classification(action="spam", confidence=0.2, reason="maybe", uncertain=True),
        )
    assert message.uid in provider.mailbox.folders["INBOX"]
    assert provider.mailbox.moves == []


def test_low_confidence_spam_is_not_moved():
    account, provider, message, executor = _setup()
    with pytest.raises(ActionError):
        executor.apply(
            provider,
            account,
            message,
            Classification(action="spam", confidence=0.4, reason="maybe", source="model"),
        )
    assert message.uid in provider.mailbox.folders["INBOX"]
    assert provider.mailbox.moves == []


def test_low_confidence_trash_is_not_moved():
    account, provider, message, executor = _setup()
    with pytest.raises(ActionError):
        executor.apply(
            provider,
            account,
            message,
            Classification(action="trash", confidence=0.4, reason="maybe", source="model"),
        )
    assert message.uid in provider.mailbox.folders["INBOX"]
    assert provider.mailbox.moves == []
