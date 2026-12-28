"""Предложение новых правил по ответам пользователя."""

from __future__ import annotations

from typing import Optional

from mail_agent.llm.lmstudio import LmStudioError, LmStudioOffline
from mail_agent.models import BUILTIN_ACTIONS, EmailMessage, Rule
from mail_agent.rules import fallback_rule_from_answer

RULE_PROMPT = """
По ответу пользователя предложи правило сортировки почты.
Верни только JSON:
{"name":"...","match_from":"...","match_subject":"...","match_body":"...","action":"personal|receipt|spam|trash|skip"}
Пустые поля допустимы, но хотя бы одно условие должно быть заполнено.
""".strip()


class RuleLearner:
    def __init__(self, client: Optional[object] = None) -> None:
        self.client = client

    def propose(self, message: EmailMessage, action: str, question_id: str) -> Rule:
        fallback = fallback_rule_from_answer(message, action, question_id)
        if not self.client or not getattr(self.client, "is_available", lambda: False)():
            return fallback
        user_prompt = (
            f"From: {message.sender}\n"
            f"Subject: {message.subject}\n"
            f"Snippet: {message.snippet}\n"
            f"User action: {action}"
        )
        try:
            payload = self.client.chat_json(RULE_PROMPT, user_prompt)
        except (LmStudioOffline, LmStudioError, Exception):
            return fallback
        proposed_action = str(payload.get("action") or action).strip().lower()
        if proposed_action not in BUILTIN_ACTIONS and proposed_action != "skip":
            proposed_action = action
        match_from = str(payload.get("match_from") or "").strip()
        match_subject = str(payload.get("match_subject") or "").strip()
        match_body = str(payload.get("match_body") or "").strip()
        if not any([match_from, match_subject, match_body]):
            return fallback
        return Rule(
            id="",
            name=str(payload.get("name") or fallback.name),
            action=proposed_action,
            enabled=False,
            match_from=match_from,
            match_subject=match_subject,
            match_body=match_body,
            created_from_question_id=question_id,
        )
