import threading
import time

from mail_agent.classifier import Classifier
from mail_agent.engine import MailEngine
from mail_agent.models import Account, AppSettings, EmailMessage
from mail_agent.providers.presets import apply_preset
from mail_agent.rule_learning import RuleLearner
from mail_agent.storage import Storage
from tests.fakes import FakeMailProvider, FakeMailbox


def _account():
    return apply_preset(
        Account(id="acc", email="user@yandex.ru", provider="", imap_host=""),
        "yandex",
    )


def _message(uid: str, subject: str) -> EmailMessage:
    return EmailMessage(
        account_id="acc",
        uid=uid,
        message_id=f"<{uid}>",
        folder="INBOX",
        sender="News <news@shop.example>",
        subject=subject,
        snippet=subject,
        body=subject,
    )


class SlowLm:
    def __init__(self, payload, delay: float = 0.08) -> None:
        self.payload = payload
        self.delay = delay
        self.calls = 0
        self.current = 0
        self.max_current = 0
        self._lock = threading.Lock()

    def is_available(self) -> bool:
        return True

    def chat_json(self, system_prompt: str, user_prompt: str, max_tokens: int = 160) -> dict:
        with self._lock:
            self.calls += 1
            self.current += 1
            self.max_current = max(self.max_current, self.current)
        time.sleep(self.delay)
        with self._lock:
            self.current -= 1
        return self.payload


def test_parallel_workers_classify_several_emails_at_once(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_settings(AppSettings(parallel_workers=4))
    provider = FakeMailProvider(account)
    for index in range(1, 5):
        provider.add_message(_message(str(index), f"Письмо {index}"))
    fake_lm = SlowLm({"action": "receipt", "confidence": 0.96, "reason": "чек"})
    engine = MailEngine(storage, Classifier(fake_lm))

    report = engine.process_account(account, provider)

    assert report.processed == 4
    assert fake_lm.calls == 4
    assert fake_lm.max_current >= 2
    assert all(storage.is_processed(account.id, str(index)) for index in range(1, 5))
    storage.close()


def test_single_worker_keeps_sequential_mail_processing(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_settings(AppSettings(parallel_workers=1))
    provider = FakeMailProvider(account)
    for index in range(1, 4):
        provider.add_message(_message(str(index), f"Письмо {index}"))
    fake_lm = SlowLm({"action": "receipt", "confidence": 0.96, "reason": "чек"}, delay=0.04)
    engine = MailEngine(storage, Classifier(fake_lm))
    progress = []

    report = engine.process_account(account, provider, progress=progress.append)

    assert report.processed == 3
    assert fake_lm.max_current == 1
    assert any(text.startswith("Разбираю 1 из 3:") for text in progress)
    storage.close()


def test_user_answers_are_applied_in_parallel(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_settings(AppSettings(parallel_workers=4))
    mailbox = FakeMailbox()
    provider = FakeMailProvider(account, mailbox)
    for index in range(1, 5):
        provider.add_message(_message(str(index), f"Вопрос {index}"))
    engine = MailEngine(
        storage,
        Classifier(SlowLm({"action": "uncertain", "confidence": 0.1, "reason": "?"}, delay=0.01)),
        learner=RuleLearner(client=None),
        provider_factory=lambda acc: FakeMailProvider(acc, mailbox),
    )
    engine.process_account(account, provider)
    questions = storage.list_pending_questions()
    assert len(questions) == 4

    slow_learner = SlowLm({"name": "Правило", "match_from": "shop.example", "action": "trash"}, delay=0.08)
    engine.learner = RuleLearner(slow_learner)
    answer_provider = FakeMailProvider(account, mailbox)
    applied, errors = engine.answer_questions([question.id for question in questions], "trash", answer_provider)

    assert applied == 4
    assert errors == []
    assert slow_learner.max_current >= 2
    assert storage.list_pending_questions() == []
    assert all(str(index) in mailbox.folders[account.trash_folder] for index in range(1, 5))
    storage.close()


def test_settings_roundtrip_keeps_parallel_workers(tmp_path):
    storage = Storage(tmp_path / "settings.sqlite3")
    storage.save_settings(AppSettings(parallel_workers=3))
    assert storage.load_settings().parallel_workers == 3
    assert AppSettings().parallel_workers == 2
    storage.close()
