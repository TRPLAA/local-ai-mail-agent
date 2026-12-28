"""SQLite-хранилище аккаунтов, писем, вопросов и правил."""

from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Iterable, Optional

from mail_agent.models import Account, AppSettings, PendingQuestion, Rule
from mail_agent.paths import db_path


SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
    id TEXT PRIMARY KEY,
    email TEXT NOT NULL,
    provider TEXT NOT NULL,
    imap_host TEXT NOT NULL,
    imap_port INTEGER NOT NULL,
    username TEXT NOT NULL,
    inbox_folder TEXT NOT NULL,
    personal_folder TEXT NOT NULL,
    receipt_folder TEXT NOT NULL,
    spam_folder TEXT NOT NULL DEFAULT 'Spam',
    trash_folder TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    use_ssl INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS processed (
    account_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    message_id TEXT NOT NULL,
    action TEXT NOT NULL,
    processed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (account_id, uid)
);

CREATE TABLE IF NOT EXISTS pending_questions (
    id TEXT PRIMARY KEY,
    account_id TEXT NOT NULL,
    uid TEXT NOT NULL,
    message_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    subject TEXT NOT NULL,
    snippet TEXT NOT NULL,
    reason TEXT NOT NULL,
    status TEXT NOT NULL,
    proposed_rule_id TEXT,
    user_action TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS rules (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    action TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    match_from TEXT NOT NULL,
    match_subject TEXT NOT NULL,
    match_body TEXT NOT NULL,
    created_from_question_id TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path else db_path()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._ensure_account_columns()
        self._migrate_parallel_workers_default()
        self._conn.commit()

    def _ensure_account_columns(self) -> None:
        columns = {row[1] for row in self._conn.execute("PRAGMA table_info(accounts)")}
        if "spam_folder" not in columns:
            self._conn.execute("ALTER TABLE accounts ADD COLUMN spam_folder TEXT NOT NULL DEFAULT 'Spam'")
            self._conn.execute(
                "UPDATE accounts SET spam_folder = '[Gmail]/Spam' WHERE provider = 'gmail'"
            )

    def _migrate_parallel_workers_default(self) -> None:
        flag = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            ("parallel_workers_default_migrated",),
        ).fetchone()
        if flag:
            return
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?",
            ("parallel_workers",),
        ).fetchone()
        if row is not None:
            try:
                current = int(json.loads(row["value"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                current = 4
            if current == 4:
                self._conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    ("parallel_workers", json.dumps(2)),
                )
        self._conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            ("parallel_workers_default_migrated", json.dumps(True)),
        )

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def upsert_account(self, account: Account) -> Account:
        with self._lock:
            return self._upsert_account(account)

    def _upsert_account(self, account: Account) -> Account:
        if not account.id:
            account.id = str(uuid.uuid4())
        self._conn.execute(
            """
            INSERT INTO accounts (
                id, email, provider, imap_host, imap_port, username,
                inbox_folder, personal_folder, receipt_folder, spam_folder, trash_folder,
                enabled, use_ssl
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                email=excluded.email,
                provider=excluded.provider,
                imap_host=excluded.imap_host,
                imap_port=excluded.imap_port,
                username=excluded.username,
                inbox_folder=excluded.inbox_folder,
                personal_folder=excluded.personal_folder,
                receipt_folder=excluded.receipt_folder,
                spam_folder=excluded.spam_folder,
                trash_folder=excluded.trash_folder,
                enabled=excluded.enabled,
                use_ssl=excluded.use_ssl
            """,
            (
                account.id,
                account.email,
                account.provider,
                account.imap_host,
                account.imap_port,
                account.login_name(),
                account.inbox_folder,
                account.personal_folder,
                account.receipt_folder,
                account.spam_folder,
                account.trash_folder,
                int(account.enabled),
                int(account.use_ssl),
            ),
        )
        self._conn.commit()
        return account

    def list_accounts(self) -> list[Account]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM accounts ORDER BY email").fetchall()
            return [self._account_from_row(row) for row in rows]

    def get_account(self, account_id: str) -> Optional[Account]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM accounts WHERE id = ?", (account_id,)).fetchone()
            return self._account_from_row(row) if row else None

    def delete_account(self, account_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
            self._conn.commit()

    def mark_processed(self, account_id: str, uid: str, message_id: str, action: str) -> None:
        with self._lock:
            self._mark_processed(account_id, uid, message_id, action)

    def _mark_processed(self, account_id: str, uid: str, message_id: str, action: str) -> None:
        self._conn.execute(
            """
            INSERT OR REPLACE INTO processed (account_id, uid, message_id, action)
            VALUES (?, ?, ?, ?)
            """,
            (account_id, uid, message_id, action),
        )
        self._conn.commit()

    def is_processed(self, account_id: str, uid: str) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT 1 FROM processed WHERE account_id = ? AND uid = ?",
                (account_id, uid),
            ).fetchone()
            return row is not None

    def add_question(self, question: PendingQuestion) -> PendingQuestion:
        with self._lock:
            return self._add_question(question)

    def _add_question(self, question: PendingQuestion) -> PendingQuestion:
        if not question.id:
            question.id = str(uuid.uuid4())
        self._conn.execute(
            """
            INSERT INTO pending_questions (
                id, account_id, uid, message_id, sender, subject, snippet,
                reason, status, proposed_rule_id, user_action
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                question.id,
                question.account_id,
                question.uid,
                question.message_id,
                question.sender,
                question.subject,
                question.snippet,
                question.reason,
                question.status,
                question.proposed_rule_id,
                question.user_action,
            ),
        )
        self._conn.commit()
        return question

    def list_pending_questions(self) -> list[PendingQuestion]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM pending_questions WHERE status = 'pending' ORDER BY created_at"
            ).fetchall()
            return [self._question_from_row(row) for row in rows]

    def get_question(self, question_id: str) -> Optional[PendingQuestion]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM pending_questions WHERE id = ?", (question_id,)
            ).fetchone()
            return self._question_from_row(row) if row else None

    def answer_question(self, question_id: str, action: str, proposed_rule_id: Optional[str] = None) -> None:
        with self._lock:
            self._answer_question(question_id, action, proposed_rule_id)

    def _answer_question(self, question_id: str, action: str, proposed_rule_id: Optional[str] = None) -> None:
        self._conn.execute(
            """
            UPDATE pending_questions
            SET status = 'answered', user_action = ?, proposed_rule_id = ?
            WHERE id = ?
            """,
            (action, proposed_rule_id, question_id),
        )
        self._conn.commit()

    def save_rule(self, rule: Rule) -> Rule:
        with self._lock:
            return self._save_rule(rule)

    def _save_rule(self, rule: Rule) -> Rule:
        if not rule.id:
            rule.id = str(uuid.uuid4())
        self._conn.execute(
            """
            INSERT INTO rules (
                id, name, action, enabled, match_from, match_subject, match_body,
                created_from_question_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,
                action=excluded.action,
                enabled=excluded.enabled,
                match_from=excluded.match_from,
                match_subject=excluded.match_subject,
                match_body=excluded.match_body
            """,
            (
                rule.id,
                rule.name,
                rule.action,
                int(rule.enabled),
                rule.match_from,
                rule.match_subject,
                rule.match_body,
                rule.created_from_question_id,
            ),
        )
        self._conn.commit()
        return rule

    def list_rules(self, enabled_only: bool = False) -> list[Rule]:
        with self._lock:
            sql = "SELECT * FROM rules"
            if enabled_only:
                sql += " WHERE enabled = 1"
            sql += " ORDER BY name"
            return [self._rule_from_row(row) for row in self._conn.execute(sql).fetchall()]

    def get_rule(self, rule_id: str) -> Optional[Rule]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM rules WHERE id = ?", (rule_id,)).fetchone()
            return self._rule_from_row(row) if row else None

    def delete_rule(self, rule_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,))
            self._conn.commit()

    def delete_disabled_rules(self) -> int:
        with self._lock:
            cursor = self._conn.execute("DELETE FROM rules WHERE enabled = 0")
            self._conn.commit()
            return int(cursor.rowcount or 0)

    def load_settings(self) -> AppSettings:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
            data = {row["key"]: json.loads(row["value"]) for row in rows}
            settings = AppSettings()
            for field_name in (
                "lm_studio_url",
                "lm_studio_model",
                "confidence_threshold",
                "poll_interval_seconds",
                "autostart",
                "auto_start_lm_studio",
                "auto_select_lm_model",
                "quit_on_window_close",
                "mail_load_limit",
                "parallel_workers",
                "category_personal",
                "category_receipt",
                "category_spam",
                "category_trash",
            ):
                if field_name in data:
                    setattr(settings, field_name, data[field_name])
            return settings

    def save_settings(self, settings: AppSettings) -> None:
        with self._lock:
            payload = {
                "lm_studio_url": settings.lm_studio_url,
                "lm_studio_model": settings.lm_studio_model,
                "confidence_threshold": settings.confidence_threshold,
                "poll_interval_seconds": settings.poll_interval_seconds,
                "autostart": settings.autostart,
                "auto_start_lm_studio": settings.auto_start_lm_studio,
                "auto_select_lm_model": settings.auto_select_lm_model,
                "quit_on_window_close": settings.quit_on_window_close,
                "mail_load_limit": settings.mail_load_limit,
                "parallel_workers": settings.parallel_workers,
                "category_personal": settings.category_personal,
                "category_receipt": settings.category_receipt,
                "category_spam": settings.category_spam,
                "category_trash": settings.category_trash,
            }
            for key, value in payload.items():
                self._conn.execute(
                    "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
                    (key, json.dumps(value)),
                )
            self._conn.commit()

    @staticmethod
    def _account_from_row(row: sqlite3.Row) -> Account:
        return Account(
            id=row["id"],
            email=row["email"],
            provider=row["provider"],
            imap_host=row["imap_host"],
            imap_port=row["imap_port"],
            username=row["username"],
            inbox_folder=row["inbox_folder"],
            personal_folder=row["personal_folder"],
            receipt_folder=row["receipt_folder"],
            spam_folder=row["spam_folder"] if "spam_folder" in row.keys() else "Spam",
            trash_folder=row["trash_folder"],
            enabled=bool(row["enabled"]),
            use_ssl=bool(row["use_ssl"]),
        )

    @staticmethod
    def _question_from_row(row: sqlite3.Row) -> PendingQuestion:
        return PendingQuestion(
            id=row["id"],
            account_id=row["account_id"],
            uid=row["uid"],
            message_id=row["message_id"],
            sender=row["sender"],
            subject=row["subject"],
            snippet=row["snippet"],
            reason=row["reason"],
            status=row["status"],
            proposed_rule_id=row["proposed_rule_id"],
            user_action=row["user_action"],
        )

    @staticmethod
    def _rule_from_row(row: sqlite3.Row) -> Rule:
        return Rule(
            id=row["id"],
            name=row["name"],
            action=row["action"],
            enabled=bool(row["enabled"]),
            match_from=row["match_from"],
            match_subject=row["match_subject"],
            match_body=row["match_body"],
            created_from_question_id=row["created_from_question_id"],
        )


def new_account_id() -> str:
    return str(uuid.uuid4())
