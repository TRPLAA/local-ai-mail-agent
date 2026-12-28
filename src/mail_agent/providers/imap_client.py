"""IMAP-клиент для Gmail, Яндекса и произвольных ящиков."""

from __future__ import annotations

import email
import imaplib
import re
from email.header import decode_header, make_header
from email.message import Message
from typing import Callable, Optional

from mail_agent.models import Account, EmailMessage
from mail_agent.secrets_store import SecretStore


def decode_mime(value: Optional[str]) -> str:
    if not value:
        return ""
    try:
        return str(make_header(decode_header(value)))
    except Exception:
        return value


def html_to_text(html: str) -> str:
    without_hidden = re.sub(r"(?is)<(script|style|head).*?>.*?</\1>", " ", html)
    with_breaks = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</li>", "\n", without_hidden)
    text = re.sub(r"(?is)<[^>]+>", " ", with_breaks)
    text = re.sub(r"&nbsp;|&#160;", " ", text, flags=re.IGNORECASE)
    return re.sub(r"[ \t]+\n", "\n", re.sub(r"[ \t]{2,}", " ", text)).strip()


def extract_text(message: Message) -> str:
    if message.is_multipart():
        parts: list[str] = []
        for part in message.walk():
            content_type = part.get_content_type()
            disposition = str(part.get("Content-Disposition") or "")
            if content_type == "text/plain" and "attachment" not in disposition:
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                parts.append(payload.decode(charset, errors="replace"))
        if parts:
            return "\n".join(parts).strip()
        for part in message.walk():
            if part.get_content_type() == "text/html":
                payload = part.get_payload(decode=True) or b""
                charset = part.get_content_charset() or "utf-8"
                return html_to_text(payload.decode(charset, errors="replace"))
        return ""
    payload = message.get_payload(decode=True) or b""
    charset = message.get_content_charset() or "utf-8"
    text = payload.decode(charset, errors="replace")
    if message.get_content_type() == "text/html":
        return html_to_text(text)
    return text.strip()


class ImapMailProvider:
    def __init__(
        self,
        account: Account,
        secret_store: SecretStore,
        imap_factory: Optional[Callable[..., imaplib.IMAP4]] = None,
    ) -> None:
        self.account = account
        self.secret_store = secret_store
        self._imap_factory = imap_factory
        self._client: Optional[imaplib.IMAP4] = None
        self.fetch_batch_size = 25

    def connect(self) -> None:
        password = self.secret_store.get_password(self.account.id)
        if not password:
            raise RuntimeError(f"Нет сохранённого пароля для {self.account.email}")
        if self._imap_factory:
            client = self._imap_factory(self.account.imap_host, self.account.imap_port)
        elif self.account.use_ssl:
            client = imaplib.IMAP4_SSL(self.account.imap_host, self.account.imap_port)
        else:
            client = imaplib.IMAP4(self.account.imap_host, self.account.imap_port)
        client.login(self.account.login_name(), password)
        self._client = client

    def close(self) -> None:
        if not self._client:
            return
        try:
            self._client.logout()
        except Exception:
            pass
        self._client = None

    @property
    def client(self) -> imaplib.IMAP4:
        if not self._client:
            raise RuntimeError("IMAP-соединение не установлено")
        return self._client

    def list_unseen(self) -> list[EmailMessage]:
        return self.list_recent()

    def list_recent(self) -> list[EmailMessage]:
        return self.fetch_messages(self.list_inbox_uids())

    def list_inbox_uids(self) -> list[str]:
        self.client.select(self.account.inbox_folder)
        status, data = self.client.uid("SEARCH", None, "ALL")
        if status != "OK" or not data:
            return []
        uids: list[str] = []
        for blob in data:
            if not blob:
                continue
            parts = blob.split() if isinstance(blob, (bytes, bytearray)) else str(blob).split()
            for raw in parts:
                uid = raw.decode() if isinstance(raw, bytes) else str(raw)
                if uid.isdigit():
                    uids.append(uid)
        return uids

    def fetch_messages(self, uids: list[str], progress=None) -> list[EmailMessage]:
        messages: list[EmailMessage] = []
        total = len(uids)
        if progress:
            progress(0, total)
        for index in range(0, total, self.fetch_batch_size):
            batch = uids[index : index + self.fetch_batch_size]
            fetched = self._fetch_batch(batch)
            if len(fetched) != len(batch):
                fetched = [parsed for uid in batch if (parsed := self._fetch_uid(uid))]
            messages.extend(fetched)
            if progress:
                progress(len(messages), total)
        return messages

    def ensure_folder(self, folder: str) -> None:
        status, _ = self.client.select(folder)
        if status == "OK":
            self.client.select(self.account.inbox_folder)
            return
        try:
            self.client.create(folder)
        except Exception:
            status, _ = self.client.select(folder)
            if status != "OK":
                raise
        self.client.select(self.account.inbox_folder)

    def copy_to_folder(self, uid: str, folder: str) -> None:
        self.ensure_folder(folder)
        self.client.select(self.account.inbox_folder)
        status, _ = self.client.uid("COPY", uid, folder)
        if status != "OK":
            raise RuntimeError(f"Не удалось скопировать письмо {uid} в {folder}")

    def move_to_folder(self, uid: str, folder: str) -> None:
        self.ensure_folder(folder)
        self.client.select(self.account.inbox_folder)
        try:
            status, _ = self.client.uid("MOVE", uid, folder)
            if status == "OK":
                return
        except Exception:
            pass
        self.copy_to_folder(uid, folder)
        self.client.select(self.account.inbox_folder)
        self.client.uid("STORE", uid, "+FLAGS", r"(\Deleted)")
        self.client.expunge()

    def add_flag(self, uid: str, flag: str) -> None:
        self.client.select(self.account.inbox_folder)
        self.client.uid("STORE", uid, "+FLAGS", f"({flag})")

    def mark_seen(self, uid: str) -> None:
        self.add_flag(uid, r"\Seen")

    def _fetch_batch(self, uids: list[str]) -> list[EmailMessage]:
        if not uids:
            return []
        status, data = self.client.uid("FETCH", ",".join(uids), "(UID BODY.PEEK[])")
        if status != "OK" or not data:
            return []
        return self._messages_from_fetch(data)

    def _fetch_uid(self, uid: str) -> Optional[EmailMessage]:
        status, data = self.client.uid("FETCH", uid, "(UID BODY.PEEK[])")
        if status != "OK" or not data:
            return None
        messages = self._messages_from_fetch(data, fallback_uid=uid)
        return messages[0] if messages else None

    def _messages_from_fetch(self, data, fallback_uid: str = "") -> list[EmailMessage]:
        messages: list[EmailMessage] = []
        for item in data:
            if not isinstance(item, tuple) or len(item) < 2 or not item[1]:
                continue
            uid = self._uid_from_meta(item[0]) or fallback_uid
            parsed = self._parse_raw(uid, item[1])
            if parsed:
                messages.append(parsed)
        return messages

    def _uid_from_meta(self, meta) -> str:
        text = meta.decode(errors="replace") if isinstance(meta, (bytes, bytearray)) else str(meta)
        match = re.search(r"UID (\d+)", text)
        return match.group(1) if match else ""

    def _parse_raw(self, uid: str, raw: bytes) -> Optional[EmailMessage]:
        if not uid or not raw:
            return None
        parsed = email.message_from_bytes(raw)
        body = extract_text(parsed).strip()
        snippet = " ".join(body.split())[:400]
        return EmailMessage(
            account_id=self.account.id,
            uid=uid,
            message_id=decode_mime(parsed.get("Message-ID")) or f"{self.account.id}:{uid}",
            folder=self.account.inbox_folder,
            sender=decode_mime(parsed.get("From")),
            subject=decode_mime(parsed.get("Subject")) or "(без темы)",
            snippet=snippet,
            body=body,
            date=parsed.get("Date") or "",
        )
