import json
import sqlite3

from mail_agent.gui.app import AppController
from mail_agent.models import AppSettings, Rule
from mail_agent.rule_summary import RuleSummarizer, apply_rule_summary
from mail_agent.storage import Storage
from tests.test_lmstudio_classifier import FakeLm


def test_disabled_rules_are_deleted_and_enabled_rules_stay(tmp_path):
    storage = Storage(tmp_path / "db.sqlite3")
    storage.save_rule(Rule(id="on", name="Чеки", action="receipt", enabled=True, match_from="shop.example"))
    storage.save_rule(Rule(id="off", name="Черновик", action="spam", enabled=False, match_from="ads.example"))

    deleted = storage.delete_disabled_rules()

    assert deleted == 1
    assert storage.get_rule("off") is None
    assert storage.get_rule("on") is not None
    storage.close()


def test_rule_summarizer_proposes_category_change_and_new_rule():
    summarizer = RuleSummarizer(
        FakeLm(
            payload={
                "summary": "Чеки магазина уже покрыты правилом, личные письма лучше уточнить.",
                "category_personal": "письма от знакомых людей",
                "category_receipt": "",
                "category_spam": "",
                "category_trash": "",
                "new_rule": {
                    "name": "Чеки магазина",
                    "action": "receipt",
                    "match_from": "shop.example",
                    "match_subject": "",
                    "match_body": "",
                },
            }
        )
    )
    settings = AppSettings()
    proposal = summarizer.summarize(
        settings,
        [Rule(id="on", name="Чеки", action="receipt", enabled=True, match_from="shop.example")],
        deleted_inactive=2,
    )

    assert proposal.deleted_inactive == 2
    assert "Чеки магазина" in proposal.summary
    assert proposal.category_personal == "письма от знакомых людей"
    assert proposal.category_receipt == ""
    assert proposal.new_rule is not None
    assert proposal.new_rule.enabled is False
    updated = apply_rule_summary(settings, proposal)
    assert updated.category_personal == "письма от знакомых людей"


def test_rule_summarizer_analyzes_inactive_rules_too():
    fake = FakeLm(
        payload={
            "summary": "Неактивное правило про рекламу стоит учесть в категории спама.",
            "category_personal": "",
            "category_receipt": "",
            "category_spam": "реклама и неактивные рассылки",
            "category_trash": "",
            "new_rule": None,
        }
    )
    proposal = RuleSummarizer(fake).summarize(
        AppSettings(),
        [
            Rule(id="on", name="Чеки", action="receipt", enabled=True, match_from="shop.example"),
            Rule(id="off", name="Реклама", action="spam", enabled=False, match_from="ads.example"),
        ],
    )

    assert "неактивно" in fake.last_user_prompt
    assert "ads.example" in fake.last_user_prompt
    assert "Реклама" in fake.last_user_prompt
    assert proposal.category_spam == "реклама и неактивные рассылки"


def test_controller_summarizes_inactive_rules_before_deleting_them(tmp_path, monkeypatch):
    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "agent-data"))
    controller = AppController()
    controller.storage.save_rule(Rule(id="on", name="Чеки", action="receipt", enabled=True, match_from="shop.example"))
    controller.storage.save_rule(Rule(id="off", name="Реклама", action="spam", enabled=False, match_from="ads.example"))
    fake = FakeLm(
        payload={
            "summary": "Учтены включённые и неактивные правила.",
            "category_personal": "",
            "category_receipt": "",
            "category_spam": "",
            "category_trash": "",
            "new_rule": None,
        }
    )
    controller.rule_summarizer = RuleSummarizer(fake)

    proposal = controller.summarize_rules()

    assert "ads.example" in fake.last_user_prompt
    assert "[неактивно]" in fake.last_user_prompt
    assert proposal.inactive_count == 1
    assert proposal.deleted_inactive == 0
    assert controller.storage.get_rule("off") is not None
    deleted = controller.apply_rule_summary(proposal)
    assert deleted == 1
    assert controller.storage.get_rule("off") is None
    assert controller.storage.get_rule("on") is not None
    controller.storage.close()


def test_failed_summary_does_not_delete_inactive_rules(tmp_path, monkeypatch):
    from mail_agent.llm.lmstudio import LmStudioError

    monkeypatch.setenv("MAIL_AGENT_DATA_DIR", str(tmp_path / "agent-data-error"))
    controller = AppController()
    controller.storage.save_rule(Rule(id="off", name="Реклама", action="spam", enabled=False, match_from="ads.example"))
    controller.rule_summarizer = RuleSummarizer(FakeLm(error=LmStudioError("Ошибка запроса к LM Studio: 400")))

    proposal = controller.summarize_rules()

    assert "400" in proposal.error
    assert controller.storage.get_rule("off") is not None
    controller.storage.close()


def test_large_rule_list_is_summarized_in_parts():
    fake = FakeLm(
        payload={
            "summary": "Повторяются чеки и реклама.",
            "category_personal": "",
            "category_receipt": "",
            "category_spam": "",
            "category_trash": "",
            "new_rule": None,
        }
    )
    rules = [
        Rule(id=str(index), name=f"Правило {index}", action="spam", enabled=False, match_from=f"sender{index}@example.com")
        for index in range(31)
    ]
    proposal = RuleSummarizer(fake).summarize(AppSettings(), rules)

    assert proposal.error == ""
    assert fake.calls == 3
    assert proposal.inactive_count == 31


def test_rule_summarizer_reports_offline_model():
    proposal = RuleSummarizer(FakeLm(available=False)).summarize(AppSettings(), [])
    assert "недоступен" in proposal.error.lower() or "LM Studio" in proposal.error


def test_old_default_parallel_workers_migrate_to_two(tmp_path):
    path = tmp_path / "settings.sqlite3"
    storage = Storage(path)
    storage.close()
    conn = sqlite3.connect(path)
    conn.execute("DELETE FROM settings WHERE key = ?", ("parallel_workers_default_migrated",))
    conn.execute(
        "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
        ("parallel_workers", json.dumps(4)),
    )
    conn.commit()
    conn.close()

    migrated = Storage(path)
    assert migrated.load_settings().parallel_workers == 2
    migrated.close()
