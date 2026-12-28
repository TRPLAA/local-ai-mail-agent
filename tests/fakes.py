"""Фейковые IMAP и LLM для тестов без сети."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field

from mail_agent.models import Account, EmailMessage


@dataclass
class FakeMailbox:
    folders: dict[str, list[str]] = field(default_factory=lambda: {"INBOX": [], "Spam": [], "Trash": []})
    messages: dict[str, EmailMessage] = field(default_factory=dict)
    flags: dict[str, set[str]] = field(default_factory=dict)
    copies: list[tuple[str, str]] = field(default_factory=list)
    moves: list[tuple[str, str]] = field(default_factory=list)
    lock: threading.RLock = field(default_factory=threading.RLock)


class FakeMailProvider:
    def __init__(self, account: Account, mailbox: FakeMailbox | None = None) -> None:
        self.account = account
        self.mailbox = mailbox or FakeMailbox()
        self.connected = False
        self._lock = self.mailbox.lock

    def connect(self) -> None:
        self.connected = True

    def close(self) -> None:
        self.connected = False

    def add_message(self, message: EmailMessage) -> None:
        with self._lock:
            self.mailbox.messages[message.uid] = message
            self.mailbox.folders.setdefault(self.account.inbox_folder, [])
            if message.uid not in self.mailbox.folders[self.account.inbox_folder]:
                self.mailbox.folders[self.account.inbox_folder].append(message.uid)
            self.mailbox.flags.setdefault(message.uid, set())

    def list_unseen(self) -> list[EmailMessage]:
        return self.list_recent()

    def list_recent(self) -> list[EmailMessage]:
        return self.fetch_messages(self.list_inbox_uids())

    def list_inbox_uids(self) -> list[str]:
        with self._lock:
            return list(self.mailbox.folders.get(self.account.inbox_folder, []))

    def fetch_message(self, uid: str) -> EmailMessage | None:
        with self._lock:
            return self.mailbox.messages.get(uid)

    def fetch_messages(self, uids: list[str], progress=None) -> list[EmailMessage]:
        with self._lock:
            messages = [self.mailbox.messages[uid] for uid in uids if uid in self.mailbox.messages]
        if progress:
            progress(len(messages), len(uids))
        return messages

    def ensure_folder(self, folder: str) -> None:
        with self._lock:
            self.mailbox.folders.setdefault(folder, [])

    def copy_to_folder(self, uid: str, folder: str) -> None:
        with self._lock:
            self.mailbox.folders.setdefault(folder, [])
            if uid not in self.mailbox.folders[folder]:
                self.mailbox.folders[folder].append(uid)
            self.mailbox.copies.append((uid, folder))

    def move_to_folder(self, uid: str, folder: str) -> None:
        with self._lock:
            self.mailbox.folders.setdefault(folder, [])
            inbox = self.mailbox.folders.setdefault(self.account.inbox_folder, [])
            if uid in inbox:
                inbox.remove(uid)
            if uid not in self.mailbox.folders[folder]:
                self.mailbox.folders[folder].append(uid)
            self.mailbox.moves.append((uid, folder))

    def add_flag(self, uid: str, flag: str) -> None:
        with self._lock:
            self.mailbox.flags.setdefault(uid, set()).add(flag)

    def mark_seen(self, uid: str) -> None:
        self.add_flag(uid, r"\Seen")


class FakeImapConnection:
    """Минимальная имитация imaplib для проверки логина и выборки."""

    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port
        self.logged_in = False
        self.selected = None
        self.username = None
        self.password = None
        self.created_folders: list[str] = []
        self.unseen_uids = [b"11"]
        self.last_fetch = None
        self.raw_message = (
            b"From: Shop <shop@example.com>\r\n"
            b"Subject: Your receipt\r\n"
            b"Message-ID: <receipt-1@example.com>\r\n"
            b"\r\n"
            b"Thank you for your payment. Receipt #42.\r\n"
        )

    def login(self, username: str, password: str):
        self.username = username
        self.password = password
        self.logged_in = True
        return "OK", [b"Logged in"]

    def logout(self):
        self.logged_in = False
        return "BYE", [b"Logged out"]

    def select(self, folder: str):
        if folder in {
            "INBOX",
            "Trash",
            "Spam",
            "Personal",
            "Receipts",
            "[Gmail]/Trash",
            "[Gmail]/Spam",
        } or folder in self.created_folders:
            self.selected = folder
            return "OK", [b"1"]
        return "NO", [b"missing"]

    def create(self, folder: str):
        self.created_folders.append(folder)
        return "OK", [b"created"]

    def uid(self, command: str, *args):
        command = command.upper()
        if command == "SEARCH":
            return "OK", [b" ".join(self.unseen_uids)]
        if command == "FETCH":
            self.last_fetch = args
            raw_uids = args[0].decode() if isinstance(args[0], bytes) else str(args[0])
            payload = []
            for uid in raw_uids.split(","):
                payload.append((f"{uid} (UID {uid} BODY[] {{1}})".encode(), self.raw_message))
            return "OK", payload
        if command in {"COPY", "MOVE", "STORE"}:
            return "OK", [b"done"]
        return "NO", [b"unsupported"]

    def expunge(self):
        return "OK", [b"expunged"]
