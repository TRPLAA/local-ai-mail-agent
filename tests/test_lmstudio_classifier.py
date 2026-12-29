import json
import threading

import httpx

from mail_agent.classifier import Classifier, build_system_prompt, normalize_classification
from mail_agent.llm.lmstudio import LmStudioClient, parse_json_content
from mail_agent.models import AppSettings, EmailMessage


def _message() -> EmailMessage:
    return EmailMessage(
        account_id="acc",
        uid="1",
        message_id="<1>",
        folder="INBOX",
        sender="friend@example.com",
        subject="Привет",
        snippet="Как дела?",
        body="Как дела?",
    )


class FakeLm:
    def __init__(self, available=True, payload=None, error=None):
        self.available = available
        self.payload = payload or {}
        self.error = error
        self.calls = 0
        self.last_system_prompt = ""
        self.last_user_prompt = ""
        self._lock = threading.Lock()

    def is_available(self) -> bool:
        return self.available

    def chat_json(self, system_prompt: str, user_prompt: str, max_tokens: int = 160) -> dict:
        with self._lock:
            self.calls += 1
            self.last_system_prompt = system_prompt
            self.last_user_prompt = user_prompt
        if self.error:
            raise self.error
        return self.payload


def test_parse_json_from_fenced_block():
    parsed = parse_json_content('```json\n{"action":"spam","confidence":0.9,"reason":"ads"}\n```')
    assert parsed["action"] == "spam"


def test_offline_lm_studio_asks_user():
    classifier = Classifier(FakeLm(available=False))
    result = classifier.classify(_message())
    assert result.uncertain is True
    assert result.action == "ask_user"
    assert "недоступен" in result.reason.lower() or "LM Studio" in result.reason


def test_unknown_or_low_confidence_asks_user():
    unknown = normalize_classification({"action": "archive", "confidence": 0.99, "reason": "?"}, 0.7)
    low = normalize_classification({"action": "personal", "confidence": 0.2, "reason": "maybe"}, 0.7)
    assert unknown.uncertain and unknown.action == "ask_user"
    assert low.uncertain and low.action == "ask_user"


def test_confident_builtin_actions():
    for action in ("personal", "receipt", "spam", "trash"):
        result = normalize_classification({"action": action, "confidence": 0.91, "reason": "ok"}, 0.7)
        assert result.action == action
        assert result.uncertain is False


def test_lm_studio_client_uses_local_openai_api():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "qwen-local"}]})
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content.decode())
            assert body["model"] == "qwen-local"
            assert body["max_tokens"] == 160
            assert body["reasoning_effort"] == "none"
            assert "127.0.0.1" in str(request.url) or request.url.host in {"127.0.0.1", "localhost"}
            content = json.dumps({"action": "receipt", "confidence": 0.88, "reason": "чек"})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": content}}]},
            )
        return httpx.Response(404)

    client = LmStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen-local",
        transport=httpx.MockTransport(handler),
    )
    assert client.is_available() is True
    assert client.list_models() == ["qwen-local"]
    payload = client.chat_json("sys", "user")
    assert payload["action"] == "receipt"


def test_lm_studio_http_error_includes_response_body():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(400, text='{"error":"context length exceeded"}')
        return httpx.Response(200, json={"data": []})

    client = LmStudioClient(
        base_url="http://127.0.0.1:1234/v1",
        model="qwen-local",
        transport=httpx.MockTransport(handler),
    )
    try:
        client.chat_json("sys", "user")
    except Exception as exc:
        assert "400" in str(exc)
        assert "context length exceeded" in str(exc)
    else:
        raise AssertionError("ожидалась ошибка LM Studio")


def test_classifier_uses_model_payload():
    classifier = Classifier(
        FakeLm(payload={"action": "personal", "confidence": 0.95, "reason": "друг"}),
        confidence_threshold=0.7,
    )
    result = classifier.classify(_message())
    assert result.action == "personal"
    assert result.uncertain is False


def test_classifier_uses_edited_category_rules():
    prompt = build_system_prompt(AppSettings(category_receipt="только фискальные чеки"))
    assert "только фискальные чеки" in prompt
    fake = FakeLm(payload={"action": "receipt", "confidence": 0.95, "reason": "чек"})
    classifier = Classifier(fake, system_prompt=prompt)
    classifier.classify(_message())
    assert "только фискальные чеки" in fake.last_system_prompt
