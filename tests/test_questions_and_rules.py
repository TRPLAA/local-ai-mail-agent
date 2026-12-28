from mail_agent.classifier import Classifier
from mail_agent.engine import MailEngine
from mail_agent.models import Account, AppSettings, EmailMessage, Rule
from mail_agent.providers.presets import apply_preset
from mail_agent.rule_learning import RuleLearner
from mail_agent.rules import find_matching_rule
from mail_agent.storage import Storage
from tests.fakes import FakeMailProvider
from tests.test_lmstudio_classifier import FakeLm


def _account():
    return apply_preset(
        Account(id="acc", email="user@yandex.ru", provider="", imap_host=""),
        "yandex",
    )


def _message(uid="7", sender="News <news@shop.example>", subject="Купи сейчас", snippet="Скидка 90%"):
    return EmailMessage(
        account_id="acc",
        uid=uid,
        message_id=f"<{uid}>",
        folder="INBOX",
        sender=sender,
        subject=subject,
        snippet=snippet,
        body=snippet,
    )


def test_uncertain_email_creates_persistent_question(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    provider.add_message(_message())
    engine = MailEngine(storage, Classifier(FakeLm(payload={"action": "uncertain", "confidence": 0.2, "reason": "мало данных"})))

    report = engine.process_account(account, provider)
    pending = storage.list_pending_questions()

    assert report.asked == 1
    assert len(pending) == 1
    assert pending[0].subject == "Купи сейчас"
    assert provider.mailbox.moves == []
    assert any(event.startswith("Вопрос:") for event in report.events)
    storage.close()


def test_offline_model_asks_user_instead_of_guessing(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    provider.add_message(_message())
    engine = MailEngine(storage, Classifier(FakeLm(available=False)))

    report = engine.process_account(account, provider)

    assert report.asked == 1
    assert report.lm_studio_online is False
    assert storage.list_pending_questions()
    storage.close()


def test_answering_question_applies_action_and_proposes_disabled_rule(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    message = _message(sender="Магазин <receipts@shop.example>", subject="Ваш чек", snippet="Оплата прошла")
    provider.add_message(message)
    engine = MailEngine(
        storage,
        Classifier(FakeLm(payload={"action": "uncertain", "confidence": 0.1, "reason": "?"})),
        learner=RuleLearner(client=None),
    )
    engine.process_account(account, provider)
    question = storage.list_pending_questions()[0]

    rule_id = engine.answer_question(question.id, "receipt", provider)
    rule = storage.get_rule(rule_id)

    assert storage.list_pending_questions() == []
    assert storage.is_processed(account.id, message.uid)
    assert message.uid in provider.mailbox.folders[account.receipt_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert rule is not None
    assert rule.enabled is False
    assert rule.action == "receipt"
    assert "receipts@shop.example" in rule.match_from
    storage.close()


def test_enabled_rule_is_applied_before_model(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_rule(
        Rule(
            id="r1",
            name="Чеки магазина",
            action="receipt",
            enabled=True,
            match_from="receipts@shop.example",
        )
    )
    provider = FakeMailProvider(account)
    message = _message(sender="Магазин <receipts@shop.example>", subject="Документ", snippet="внутри")
    provider.add_message(message)
    fake_lm = FakeLm(payload={"action": "spam", "confidence": 0.99, "reason": "не должно вызываться"})
    engine = MailEngine(storage, Classifier(fake_lm))

    report = engine.process_account(account, provider)

    assert report.processed == 1
    assert fake_lm.calls == 0
    assert message.uid in provider.mailbox.folders[account.receipt_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    storage.close()


def test_rule_can_be_edited_disabled_and_deleted(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    rule = storage.save_rule(Rule(id="r2", name="tmp", action="personal", enabled=False, match_from="a@b.c"))
    rule.enabled = True
    rule.match_subject = "привет"
    storage.save_rule(rule)
    loaded = storage.get_rule("r2")
    assert loaded.enabled is True
    assert loaded.match_subject == "привет"
    storage.delete_rule("r2")
    assert storage.get_rule("r2") is None
    storage.close()


def test_rule_matching_requires_enabled_rule():
    message = _message(sender="A <a@b.c>")
    disabled = Rule(id="1", name="x", action="spam", enabled=False, match_from="a@b.c")
    enabled = Rule(id="2", name="y", action="spam", enabled=True, match_from="a@b.c")
    assert find_matching_rule([disabled], message) is None
    assert find_matching_rule([enabled], message) is enabled


def test_spam_rule_moves_message_to_spam_folder(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_rule(Rule(id="spam-rule", name="spam", action="spam", enabled=True, match_subject="скидка"))
    provider = FakeMailProvider(account)
    message = _message(subject="Скидка только сегодня")
    provider.add_message(message)
    engine = MailEngine(storage, Classifier(FakeLm(available=False)))

    engine.process_account(account, provider)

    assert message.uid in provider.mailbox.folders[account.spam_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    assert message.uid not in provider.mailbox.folders.get(account.trash_folder, [])
    storage.close()


def test_trash_rule_moves_message_to_trash(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_rule(Rule(id="trash-rule", name="trash", action="trash", enabled=True, match_subject="мусор"))
    provider = FakeMailProvider(account)
    message = _message(subject="Мусор из рассылки")
    provider.add_message(message)
    engine = MailEngine(storage, Classifier(FakeLm(available=False)))

    engine.process_account(account, provider)

    assert message.uid in provider.mailbox.folders[account.trash_folder]
    assert message.uid not in provider.mailbox.folders["INBOX"]
    storage.close()


def test_answering_several_questions_applies_same_action(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    first = _message(uid="11", subject="Первое")
    second = _message(uid="12", subject="Второе")
    provider.add_message(first)
    provider.add_message(second)
    engine = MailEngine(
        storage,
        Classifier(FakeLm(payload={"action": "uncertain", "confidence": 0.1, "reason": "?"})),
        learner=RuleLearner(client=None),
    )
    engine.process_account(account, provider)
    questions = storage.list_pending_questions()
    assert len(questions) == 2

    applied, errors = engine.answer_questions([question.id for question in questions], "trash", provider)

    assert applied == 2
    assert errors == []
    assert storage.list_pending_questions() == []
    assert first.uid in provider.mailbox.folders[account.trash_folder]
    assert second.uid in provider.mailbox.folders[account.trash_folder]
    storage.close()


def test_all_unsorted_inbox_mail_is_loaded_beyond_forty(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    for index in range(1, 46):
        provider.add_message(_message(uid=str(index), subject=f"Письмо {index}"))
    storage.mark_processed(account.id, "1", "<1>", "skip")
    engine = MailEngine(
        storage,
        Classifier(FakeLm(payload={"action": "receipt", "confidence": 0.96, "reason": "чек"})),
    )

    progress = []
    report = engine.process_account(account, provider, progress=progress.append)

    assert report.skipped == 1
    assert report.processed == 44
    assert any(event == "Неотсортированных: 44" for event in report.events)
    assert any(text.startswith("Загружаю письма user@yandex.ru:") for text in progress)
    assert any(
        text.startswith("Разбираю 1 из 44:") or text.startswith("Разбираю параллельно:")
        for text in progress
    )
    assert storage.is_processed(account.id, "45")
    storage.close()


def test_mail_load_limit_takes_newest_unsorted_messages(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    storage.save_settings(AppSettings(mail_load_limit=10))
    provider = FakeMailProvider(account)
    for index in range(1, 26):
        provider.add_message(_message(uid=str(index), subject=f"Письмо {index}"))
    engine = MailEngine(
        storage,
        Classifier(FakeLm(payload={"action": "receipt", "confidence": 0.96, "reason": "чек"})),
    )

    report = engine.process_account(account, provider)

    assert report.processed == 10
    assert storage.is_processed(account.id, "25")
    assert storage.is_processed(account.id, "16")
    assert not storage.is_processed(account.id, "15")
    assert any(event == "Неотсортированных: 25, загружаю 10" for event in report.events)
    storage.close()


def test_already_opened_inbox_mail_is_still_classified(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    account = _account()
    storage.upsert_account(account)
    provider = FakeMailProvider(account)
    message = _message(uid="seen-1", subject="Чек из магазина")
    provider.add_message(message)
    provider.mark_seen(message.uid)
    engine = MailEngine(
        storage,
        Classifier(FakeLm(payload={"action": "receipt", "confidence": 0.96, "reason": "чек"})),
    )

    report = engine.process_account(account, provider)

    assert report.processed == 1
    assert storage.is_processed(account.id, message.uid)
    assert any(event.startswith("Чек:") for event in report.events)
    storage.close()
