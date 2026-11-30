# pytest gives us monkeypatch (replace a function for one test) and raises
import pytest

# The module under test; we patch collector.rag.complete, not collector.llm.complete
from collector import rag
from collector.llm import LLMError, Settings
from collector.search import init_search_index
from collector.storage import get_connection, init_db, save_stories

# Fake API settings: never used to send anything, only passed around
FAKE_SETTINGS = Settings(api_key="test-key", base_url="http://example.invalid", model="test-model")

# Two stories, one of which matches the test question
STORIES = [
    {"id": "1", "title": "Show HN: A tiny Python ORM", "url": "https://example.com/a"},
    {"id": "2", "title": "Rust rewrite of a database engine", "url": "https://example.com/b"},
]


# Build a fresh, indexed database for each test
def make_db(tmp_path):
    conn = get_connection(tmp_path / "test.db")
    init_db(conn)
    save_stories(conn, STORIES)
    init_search_index(conn)
    return conn


# A question is not a search query: stopwords and punctuation must be removed
def test_extract_keywords_drops_stopwords():
    assert rag.extract_keywords("What is the news about Python?") == "news python"


# If the whole question is stopwords, keep the original text instead of searching nothing
def test_extract_keywords_falls_back_when_all_stopwords():
    assert rag.extract_keywords("what is it") == "what is it"


# The numbered list is what the model cites, so the numbers must start at 1
def test_build_context_numbers_stories():
    context = rag.build_context(STORIES)
    assert context.splitlines()[0].startswith("[1] Show HN: A tiny Python ORM")
    assert context.splitlines()[1].startswith("[2] Rust rewrite")
    # The URL must be visible so the model cannot invent one
    assert "https://example.com/a" in context


# A tiny budget must cut the context short instead of sending everything
def test_build_context_respects_budget():
    context = rag.build_context(STORIES, max_chars=10)
    # The first line alone is longer than 10 characters, so nothing fits
    assert context == ""


# The happy path: retrieval feeds the prompt and the answer comes back with sources
def test_answer_question_uses_retrieved_story(monkeypatch, tmp_path):
    # Everything the fake model receives is recorded here for the assertions
    seen = {}

    def fake_complete(system_prompt, user_prompt, settings=None):
        seen["system"] = system_prompt
        seen["user"] = user_prompt
        seen["settings"] = settings
        return "The Python ORM story is [1]."

    # Replace the real network call with the fake for this test only
    monkeypatch.setattr(rag, "complete", fake_complete)
    conn = make_db(tmp_path)
    result = rag.answer_question(conn, "python", limit=5, settings=FAKE_SETTINGS)
    conn.close()
    # The prompt contains the retrieved title, and NOT the unrelated Rust story
    assert "Python ORM" in seen["user"]
    assert "Rust rewrite" not in seen["user"]
    # The question is part of the prompt
    assert "python" in seen["user"].lower()
    # Our settings object reached the client unchanged
    assert seen["settings"] is FAKE_SETTINGS
    # The system prompt must demand citations and forbid inventing facts
    assert "ONLY" in seen["system"]
    # The answer and the exact sources travel back together
    assert result["answer"] == "The Python ORM story is [1]."
    assert [story["id"] for story in result["sources"]] == ["1"]


# No retrieval hit means no API call at all: the model is never asked to hallucinate
def test_answer_question_skips_model_when_nothing_matches(monkeypatch, tmp_path):
    calls = []

    def fake_complete(*args, **kwargs):
        calls.append(1)
        return "should not be used"

    monkeypatch.setattr(rag, "complete", fake_complete)
    conn = make_db(tmp_path)
    result = rag.answer_question(conn, "kubernetes", settings=FAKE_SETTINGS)
    conn.close()
    assert calls == []
    assert result["sources"] == []
    assert result["answer"] == rag.EMPTY_ANSWER


# A model failure must reach the caller as LLMError so the CLI can print one message
def test_model_error_propagates(monkeypatch, tmp_path):
    def failing_complete(*args, **kwargs):
        raise LLMError("model API returned HTTP 401")

    monkeypatch.setattr(rag, "complete", failing_complete)
    conn = make_db(tmp_path)
    with pytest.raises(LLMError):
        rag.answer_question(conn, "python", settings=FAKE_SETTINGS)
    conn.close()