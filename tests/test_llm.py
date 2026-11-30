# pytest gives us monkeypatch (replace a function for one test)
import pytest

# The module under test
from collector import llm
from collector.llm import LLMError, Settings

# Fake settings: an unusable base URL on purpose, so a real request could never succeed
FAKE_SETTINGS = Settings(api_key="test-key", base_url="http://example.invalid", model="test-model")


# A stand-in for requests.Response: only the attributes our code touches
class FakeResponse:
    def __init__(self, payload, status_code=200):
        self.payload = payload
        self.status_code = status_code
        self.text = str(payload)

    # The real method raises on 4xx/5xx; the fake never does
    def raise_for_status(self):
        return None

    # The real method parses the JSON body
    def json(self):
        return self.payload


# The request body must follow the documented chat-completions shape
def test_build_payload_has_expected_shape():
    body = llm.build_payload(FAKE_SETTINGS, "system rules", "user question")
    assert body["model"] == "test-model"
    # Low temperature keeps a retrieval answer repeatable
    assert body["temperature"] == 0.2
    assert body["stream"] is False
    # System first, user second: the order matters to the API
    assert body["messages"][0] == {"role": "system", "content": "system rules"}
    assert body["messages"][1] == {"role": "user", "content": "user question"}


# No API key anywhere means no settings object, and no request
def test_load_settings_without_key_returns_none(monkeypatch):
    # Do not read a real .env file from the developer's machine
    monkeypatch.setattr(llm, "load_dotenv", lambda *args, **kwargs: None)
    # Make sure the key is absent even if the shell exports it
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    assert llm.load_settings() is None


# A key in the environment is enough; the defaults fill in the rest
def test_load_settings_uses_defaults(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("LLM_API_KEY", "secret")
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    settings = llm.load_settings()
    assert settings.api_key == "secret"
    assert settings.base_url == llm.DEFAULT_BASE_URL
    assert settings.model == llm.DEFAULT_MODEL


# A trailing slash in the base URL must not produce a double slash in the path
def test_load_settings_strips_trailing_slash(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.setenv("LLM_API_KEY", "secret")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.example.com/v1/")
    monkeypatch.setenv("LLM_MODEL", "custom")
    settings = llm.load_settings()
    assert settings.base_url == "https://api.example.com/v1"
    assert settings.model == "custom"


# Calling complete() without any configuration must fail loudly, before any network use
def test_complete_without_settings_raises(monkeypatch):
    monkeypatch.setattr(llm, "load_dotenv", lambda *args, **kwargs: None)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    with pytest.raises(LLMError):
        llm.complete("system", "user")


# The full HTTP contract, checked without touching the network:
# URL, auth header, body, and the path we walk through the JSON response.
def test_complete_sends_request_and_parses_reply(monkeypatch):
    seen = {}

    def fake_post(url, json=None, headers=None, timeout=None):
        seen["url"] = url
        seen["json"] = json
        seen["headers"] = headers
        seen["timeout"] = timeout
        # Add padding spaces: the client is expected to strip them
        return FakeResponse({"choices": [{"message": {"content": "  hello there  "}}]})

    monkeypatch.setattr(llm.requests, "post", fake_post)
    answer = llm.complete("sys rules", "the question", settings=FAKE_SETTINGS)
    assert answer == "hello there"
    assert seen["url"] == "http://example.invalid/chat/completions"
    # The key travels in a header, never in the URL
    assert seen["headers"]["Authorization"] == "Bearer test-key"
    assert seen["json"]["messages"][1]["content"] == "the question"
    assert seen["timeout"] == llm.TIMEOUT_SECONDS


# A 200 response with an unexpected body must raise our own error type
def test_complete_rejects_unexpected_payload(monkeypatch):
    def fake_post(*args, **kwargs):
        return FakeResponse({"error": "quota exceeded"})

    monkeypatch.setattr(llm.requests, "post", fake_post)
    with pytest.raises(LLMError):
        llm.complete("sys", "user", settings=FAKE_SETTINGS)


# An empty answer is a failure, not a valid result
def test_complete_rejects_empty_answer(monkeypatch):
    def fake_post(*args, **kwargs):
        return FakeResponse({"choices": [{"message": {"content": "   "}}]})

    monkeypatch.setattr(llm.requests, "post", fake_post)
    with pytest.raises(LLMError):
        llm.complete("sys", "user", settings=FAKE_SETTINGS)