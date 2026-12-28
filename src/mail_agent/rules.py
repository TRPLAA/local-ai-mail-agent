"""Правила сортировки, которые применяются раньше модели."""

from __future__ import annotations

import re
from typing import Iterable, Optional

from mail_agent.models import BUILTIN_ACTIONS, Classification, EmailMessage, Rule


def extract_email_address(sender: str) -> str:
    match = re.search(r"<([^>]+)>", sender or "")
    if match:
        return match.group(1).strip().lower()
    return (sender or "").strip().lower()


def rule_matches(rule: Rule, message: EmailMessage) -> bool:
    if not rule.enabled:
        return False
    sender = (message.sender or "").lower()
    subject = (message.subject or "").lower()
    body = f"{message.snippet} {message.body}".lower()
    checks = []
    if rule.match_from:
        checks.append(rule.match_from.lower() in sender)
    if rule.match_subject:
        checks.append(rule.match_subject.lower() in subject)
    if rule.match_body:
        checks.append(rule.match_body.lower() in body)
    return bool(checks) and all(checks)


def find_matching_rule(rules: Iterable[Rule], message: EmailMessage) -> Optional[Rule]:
    for rule in rules:
        if rule.action in BUILTIN_ACTIONS or rule.action == "skip":
            if rule_matches(rule, message):
                return rule
    return None


def classification_from_rule(rule: Rule) -> Classification:
    return Classification(
        action=rule.action,
        confidence=1.0,
        reason=f"Сработало правило «{rule.name}»",
        source="rule",
        uncertain=False,
    )


def fallback_rule_from_answer(message: EmailMessage, action: str, question_id: str) -> Rule:
    sender = extract_email_address(message.sender)
    name = f"{action}: {sender or message.subject[:40]}"
    return Rule(
        id="",
        name=name,
        action=action,
        enabled=False,
        match_from=sender,
        match_subject="",
        match_body="",
        created_from_question_id=question_id,
    )
