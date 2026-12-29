"""Сводка правил и предложения по категориям."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from mail_agent.llm.lmstudio import LmStudioError, LmStudioOffline
from mail_agent.models import BUILTIN_ACTIONS, AppSettings, Rule

SUMMARY_PROMPT = """
Ты локальный помощник сортировки почты. Нельзя отправлять данные в облако.
По текущим описаниям категорий, включённым и неактивным правилам сортировки предложи улучшения.
Неактивные правила тоже учитывай: в них могут быть полезные условия, которые стоит перенести в категории или в новое правило.
Верни только JSON:
{
  "summary": "краткая сводка правил",
  "category_personal": "новый текст или пустая строка, если менять не нужно",
  "category_receipt": "",
  "category_spam": "",
  "category_trash": "",
  "new_rule": null
}
Если нужно новое правило сортировки, вместо null верни:
{"name":"...","action":"personal|receipt|spam|trash|skip","match_from":"...","match_subject":"...","match_body":"..."}
Хотя бы одно условие нового правила должно быть заполнено.
""".strip()

CHUNK_PROMPT = """
Кратко опиши повторяющиеся условия этих правил сортировки почты.
Учитывай и включённые, и неактивные правила.
Верни только JSON: {"summary":"не больше 8 строк"}
""".strip()

RULES_PER_REQUEST = 30


@dataclass
class RuleSummaryProposal:
    summary: str
    deleted_inactive: int = 0
    inactive_count: int = 0
    category_personal: str = ""
    category_receipt: str = ""
    category_spam: str = ""
    category_trash: str = ""
    new_rule: Optional[Rule] = None
    error: str = ""
    notes: list[str] = field(default_factory=list)

    def has_category_changes(self) -> bool:
        return any(
            [
                self.category_personal,
                self.category_receipt,
                self.category_spam,
                self.category_trash,
            ]
        )


class RuleSummarizer:
    def __init__(self, client: Optional[object] = None) -> None:
        self.client = client

    def summarize(self, settings: AppSettings, rules: list[Rule], deleted_inactive: int = 0) -> RuleSummaryProposal:
        proposal = RuleSummaryProposal(
            summary="",
            deleted_inactive=deleted_inactive,
            inactive_count=sum(1 for rule in rules if not rule.enabled),
        )
        if deleted_inactive:
            proposal.notes.append(f"Удалено неактивных правил: {deleted_inactive}")
        if not self.client or not getattr(self.client, "is_available", lambda: False)():
            proposal.error = "LM Studio недоступен, сводку правил сделать нельзя"
            proposal.summary = proposal.error
            return proposal

        try:
            payload = self._request_summary(settings, rules)
        except (LmStudioOffline, LmStudioError, Exception) as exc:
            proposal.error = str(exc)
            proposal.summary = f"Не удалось суммаризировать правила: {exc}"
            return proposal

        proposal.summary = str(payload.get("summary") or "Модель не вернула текстовую сводку").strip()
        proposal.category_personal = _changed_text(payload.get("category_personal"), settings.category_personal)
        proposal.category_receipt = _changed_text(payload.get("category_receipt"), settings.category_receipt)
        proposal.category_spam = _changed_text(payload.get("category_spam"), settings.category_spam)
        proposal.category_trash = _changed_text(payload.get("category_trash"), settings.category_trash)
        proposal.new_rule = _parse_new_rule(payload.get("new_rule"))
        return proposal

    def _request_summary(self, settings: AppSettings, rules: list[Rule]) -> dict:
        if len(rules) <= RULES_PER_REQUEST:
            return self._chat(SUMMARY_PROMPT, _build_user_prompt(settings, rules), max_tokens=500)
        parts: list[str] = []
        for index in range(0, len(rules), RULES_PER_REQUEST):
            chunk = rules[index : index + RULES_PER_REQUEST]
            text = self._chat_text(CHUNK_PROMPT, _build_user_prompt(settings, chunk), max_tokens=220)
            parts.append(text.strip() or "без заметных повторов")
        final_prompt = _build_user_prompt(settings, []) + "\nСводки групп правил:\n" + "\n".join(
            f"{number}. {part}" for number, part in enumerate(parts, 1)
        )
        return self._chat(SUMMARY_PROMPT, final_prompt, max_tokens=500)

    def _chat(self, system_prompt: str, user_prompt: str, max_tokens: int) -> dict:
        try:
            payload = self.client.chat_json(system_prompt, user_prompt, max_tokens=max_tokens)
        except TypeError:
            payload = self.client.chat_json(system_prompt, user_prompt)
        if not isinstance(payload, dict):
            raise LmStudioError("LM Studio вернул неожиданный ответ")
        return payload

    def _chat_text(self, system_prompt: str, user_prompt: str, max_tokens: int) -> str:
        payload = self._chat(system_prompt, user_prompt, max_tokens)
        return str(payload.get("summary") or "").strip()


def apply_rule_summary(settings: AppSettings, proposal: RuleSummaryProposal) -> AppSettings:
    if proposal.category_personal:
        settings.category_personal = proposal.category_personal
    if proposal.category_receipt:
        settings.category_receipt = proposal.category_receipt
    if proposal.category_spam:
        settings.category_spam = proposal.category_spam
    if proposal.category_trash:
        settings.category_trash = proposal.category_trash
    return settings


def _changed_text(value, current: str) -> str:
    text = str(value or "").strip()
    if not text or text == (current or "").strip():
        return ""
    return text


def _parse_new_rule(payload) -> Optional[Rule]:
    if not isinstance(payload, dict):
        return None
    action = str(payload.get("action") or "").strip().lower()
    if action not in BUILTIN_ACTIONS and action != "skip":
        return None
    match_from = str(payload.get("match_from") or "").strip()
    match_subject = str(payload.get("match_subject") or "").strip()
    match_body = str(payload.get("match_body") or "").strip()
    if not any([match_from, match_subject, match_body]):
        return None
    return Rule(
        id="",
        name=str(payload.get("name") or "Новое правило из сводки").strip() or "Новое правило из сводки",
        action=action,
        enabled=False,
        match_from=match_from,
        match_subject=match_subject,
        match_body=match_body,
    )


def _build_user_prompt(settings: AppSettings, rules: list[Rule]) -> str:
    lines = [
        "Категории:",
        f"- personal: {settings.category_personal}",
        f"- receipt: {settings.category_receipt}",
        f"- spam: {settings.category_spam}",
        f"- trash: {settings.category_trash}",
        "Правила:",
    ]
    if not rules:
        lines.append("- правил нет")
    for rule in rules:
        state = "включено" if rule.enabled else "неактивно"
        lines.append(
            f"- [{state}] {rule.name}: action={rule.action}; from={rule.match_from}; "
            f"subject={rule.match_subject}; body={rule.match_body}"
        )
    return "\n".join(lines)
