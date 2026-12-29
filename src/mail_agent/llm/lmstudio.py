"""Клиент локального OpenAI-совместимого API LM Studio."""

from __future__ import annotations

import json
from typing import Any, Optional

import httpx


class LmStudioError(Exception):
    pass


class LmStudioOffline(LmStudioError):
    pass


class LmStudioClient:
    def __init__(
        self,
        base_url: str = "http://127.0.0.1:1234/v1",
        model: str = "local-model",
        timeout: float = 180.0,
        transport: Optional[httpx.BaseTransport] = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self._transport = transport

    def _client(self) -> httpx.Client:
        return httpx.Client(timeout=self.timeout, transport=self._transport, trust_env=False)

    def is_available(self) -> bool:
        try:
            with self._client() as client:
                response = client.get(f"{self.base_url}/models")
                return response.status_code < 400
        except httpx.HTTPError:
            return False

    def list_models(self) -> list[str]:
        try:
            with self._client() as client:
                response = client.get(f"{self.base_url}/models")
                response.raise_for_status()
                payload = response.json()
        except httpx.HTTPError as exc:
            raise LmStudioOffline(f"LM Studio недоступен: {exc}") from exc
        data = payload.get("data") or []
        return [item.get("id", "") for item in data if item.get("id")]

    def chat_json(self, system_prompt: str, user_prompt: str, max_tokens: int = 160) -> dict[str, Any]:
        body = {
            "model": self.model,
            "temperature": 0.1,
            "max_tokens": max_tokens,
            "reasoning_effort": "none",
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        try:
            with self._client() as client:
                response = client.post(f"{self.base_url}/chat/completions", json=body)
                response.raise_for_status()
                payload = response.json()
        except httpx.ConnectError as exc:
            raise LmStudioOffline("LM Studio не запущен или недоступен по указанному адресу") from exc
        except httpx.HTTPStatusError as exc:
            details = (exc.response.text or "").strip().replace("\n", " ")
            if len(details) > 400:
                details = details[:400] + "…"
            message = f"Ошибка запроса к LM Studio: {exc.response.status_code}"
            if details:
                message += f". {details}"
            raise LmStudioError(message) from exc
        except httpx.HTTPError as exc:
            raise LmStudioError(f"Ошибка запроса к LM Studio: {exc}") from exc

        try:
            content = payload["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise LmStudioError("LM Studio вернул неожиданный ответ") from exc
        return parse_json_content(content)


def parse_json_content(content: str) -> dict[str, Any]:
    text = (content or "").strip()
    if text.startswith("```"):
        lines = [line for line in text.splitlines() if not line.strip().startswith("```")]
        text = "\n".join(lines).strip()
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            parsed = json.loads(text[start : end + 1])
            if isinstance(parsed, dict):
                return parsed
    raise LmStudioError("Модель вернула ответ, который нельзя разобрать как JSON")
