from mail_agent.models import EmailMessage
from mail_agent.rule_learning import RuleLearner
from tests.test_lmstudio_classifier import FakeLm


def test_rule_learner_uses_model_proposal_when_available():
    learner = RuleLearner(
        FakeLm(
            payload={
                "name": "Чеки магазина",
                "match_from": "shop.example",
                "match_subject": "чек",
                "match_body": "",
                "action": "receipt",
            }
        )
    )
    message = EmailMessage(
        account_id="acc",
        uid="1",
        message_id="<1>",
        folder="INBOX",
        sender="Shop <bill@shop.example>",
        subject="Ваш чек",
        snippet="оплата",
    )
    rule = learner.propose(message, "receipt", "q1")
    assert rule.enabled is False
    assert rule.match_from == "shop.example"
    assert rule.action == "receipt"


def test_rule_learner_falls_back_when_model_offline():
    learner = RuleLearner(FakeLm(available=False))
    message = EmailMessage(
        account_id="acc",
        uid="1",
        message_id="<1>",
        folder="INBOX",
        sender="Ann <ann@example.com>",
        subject="Привет",
        snippet="как дела",
    )
    rule = learner.propose(message, "personal", "q2")
    assert rule.match_from == "ann@example.com"
    assert rule.enabled is False
