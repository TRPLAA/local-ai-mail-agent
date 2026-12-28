"""Готовые настройки IMAP для Gmail и Яндекса."""

from __future__ import annotations

from mail_agent.models import Account

PROVIDER_PRESETS = {
    "gmail": {
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "inbox_folder": "INBOX",
        "personal_folder": "Personal",
        "receipt_folder": "Receipts",
        "spam_folder": "[Gmail]/Spam",
        "trash_folder": "[Gmail]/Trash",
        "use_ssl": True,
    },
    "yandex": {
        "imap_host": "imap.yandex.com",
        "imap_port": 993,
        "inbox_folder": "INBOX",
        "personal_folder": "Personal",
        "receipt_folder": "Receipts",
        "spam_folder": "Spam",
        "trash_folder": "Trash",
        "use_ssl": True,
    },
    "custom": {
        "imap_host": "",
        "imap_port": 993,
        "inbox_folder": "INBOX",
        "personal_folder": "Personal",
        "receipt_folder": "Receipts",
        "spam_folder": "Spam",
        "trash_folder": "Trash",
        "use_ssl": True,
    },
}


def apply_preset(account: Account, provider: str) -> Account:
    preset = PROVIDER_PRESETS.get(provider, PROVIDER_PRESETS["custom"])
    account.provider = provider
    account.imap_host = preset["imap_host"] or account.imap_host
    account.imap_port = preset["imap_port"]
    account.inbox_folder = preset["inbox_folder"]
    account.personal_folder = preset["personal_folder"]
    account.receipt_folder = preset["receipt_folder"]
    account.spam_folder = preset["spam_folder"]
    account.trash_folder = preset["trash_folder"]
    account.use_ssl = preset["use_ssl"]
    if not account.username:
        account.username = account.email
    return account
