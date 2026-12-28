"""Общие модели данных."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional


BUILTIN_ACTIONS = ("personal", "receipt", "spam", "trash")
MOVE_ACTIONS = ("spam", "trash")
ASK_USER = "ask_user"
SKIP_ACTION = "skip"


@dataclass
class Account:
    id: str
    email: str
    provider: str
    imap_host: str
    imap_port: int = 993
    username: str = ""
    inbox_folder: str = "INBOX"
    personal_folder: str = "Personal"
    receipt_folder: str = "Receipts"
    spam_folder: str = "Spam"
    trash_folder: str = "Trash"
    enabled: bool = True
    use_ssl: bool = True

    def login_name(self) -> str:
        return self.username or self.email


@dataclass
class EmailMessage:
    account_id: str
    uid: str
    message_id: str
    folder: str
    sender: str
    subject: str
    snippet: str
    body: str = ""
    date: str = ""


@dataclass
class Classification:
    action: str
    confidence: float
    reason: str
    source: str = "model"
    uncertain: bool = False


@dataclass
class Rule:
    id: str
    name: str
    action: str
    enabled: bool = True
    match_from: str = ""
    match_subject: str = ""
    match_body: str = ""
    created_from_question_id: Optional[str] = None


@dataclass
class PendingQuestion:
    id: str
    account_id: str
    uid: str
    message_id: str
    sender: str
    subject: str
    snippet: str
    reason: str
    status: str = "pending"
    proposed_rule_id: Optional[str] = None
    user_action: Optional[str] = None


@dataclass
class AppSettings:
    lm_studio_url: str = "http://127.0.0.1:1234/v1"
    lm_studio_model: str = "local-model"
    confidence_threshold: float = 0.7
    poll_interval_seconds: int = 120
    autostart: bool = False
    auto_start_lm_studio: bool = True
    auto_select_lm_model: bool = True
    quit_on_window_close: bool = False
    mail_load_limit: int = 250
    parallel_workers: int = 4
    category_personal: str = "личная переписка"
    category_receipt: str = "чек, квитанция, счёт, подтверждение оплаты"
    category_spam: str = "спам или нежелательная рассылка, которую нужно переместить в папку спама"
    category_trash: str = "мусор, который нужно переместить в корзину"
    extra: dict = field(default_factory=dict)
