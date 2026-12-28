"""Классификация писем локальной моделью. При сомнении решение не принимается."""

from __future__ import annotations

from typing import Optional, Protocol

from mail_agent.models import BUILTIN_ACTIONS, ASK_USER, AppSettings, Classification, EmailMessage
from mail_agent.llm.lmstudio import LmStudioError, LmStudioOffline

DEFAULT_CATEGORY_RULES = AppSettings()


def build_system_prompt(settings: AppSettings | None = None) -> str:
    rules = settings or DEFAULT_CATEGORY_RULES
    return f"""
Ты локальный сортировщик почты. Нельзя отправлять данные в облако.
Для письма выбери одно действие:
- personal: {rules.category_personal}
- receipt: {rules.category_receipt}
- spam: {rules.category_spam}
- trash: {rules.category_trash}
- uncertain: нельзя уверенно решить

Верни только JSON:
{{"action":"personal|receipt|spam|trash|uncertain","confidence":0.0-1.0,"reason":"кратко"}}
Если сомневаешься, всегда ставь action=uncertain.
""".strip()


SYSTEM_PROMPT = build_system_prompt()


class SupportsChatJson(Protocol):
    def is_available(self) -> bool: ...
    def chat_json(self, system_prompt: str, user_prompt: str) -> dict: ...


class Classifier:
    def __init__(
        self,
        client: SupportsChatJson,
        confidence_threshold: float = 0.7,
        system_prompt: str | None = None,
    ) -> None:
        self.client = client
        self.confidence_threshold = confidence_threshold
        self.system_prompt = system_prompt or SYSTEM_PROMPT

    def classify(self, message: EmailMessage) -> Classification:
        if not self.client.is_available():
            return Classification(
                action=ASK_USER,
                confidence=0.0,
                reason="LM Studio недоступен, решение должен принять пользователь",
                source="offline",
                uncertain=True,
            )
        prompt = (
            f"From: {message.sender}\n"
            f"Subject: {message.subject}\n"
            f"Snippet: {message.snippet}\n"
            f"Body: {' '.join(message.body.split())[:800]}"
        )
        try:
            payload = self.client.chat_json(self.system_prompt, prompt)
        except LmStudioOffline as exc:
            return Classification(
                action=ASK_USER,
                confidence=0.0,
                reason=str(exc),
                source="offline",
                uncertain=True,
            )
        except LmStudioError as exc:
            return Classification(
                action=ASK_USER,
                confidence=0.0,
                reason=str(exc),
                source="error",
                uncertain=True,
            )
        return normalize_classification(payload, self.confidence_threshold)


def normalize_classification(payload: dict, threshold: float) -> Classification:
    action = str(payload.get("action") or "").strip().lower()
    reason = str(payload.get("reason") or "Модель не объяснила решение")
    try:
        confidence = float(payload.get("confidence", 0))
    except (TypeError, ValueError):
        confidence = 0.0
    if action not in BUILTIN_ACTIONS or confidence < threshold:
        return Classification(
            action=ASK_USER,
            confidence=confidence,
            reason=reason if action in BUILTIN_ACTIONS or action == "uncertain" else f"Неизвестное действие: {action or 'пусто'}",
            source="model",
            uncertain=True,
        )
    return Classification(
        action=action,
        confidence=confidence,
        reason=reason,
        source="model",
        uncertain=False,
    )
