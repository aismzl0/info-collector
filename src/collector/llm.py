# logging so a failed API call shows up in the same log file as everything else
import logging
# os reads environment variables; load_dotenv fills them from the .env file
import os
# dataclass gives us a tiny, typed settings object without boilerplate
from dataclasses import dataclass

# requests sends the HTTPS POST; the same library the fetcher already uses
import requests
# python-dotenv reads a local .env file so the API key never lives in the code
from dotenv import load_dotenv

# A logger named after this module
logger = logging.getLogger(__name__)

# Any OpenAI-compatible endpoint works; these defaults point at DeepSeek
DEFAULT_BASE_URL = "https://api.deepseek.com/v1"
DEFAULT_MODEL = "deepseek-chat"
# Seconds to wait for the model before giving up (generation is slower than a page download)
TIMEOUT_SECONDS = 60


# One exception type for every way a model call can fail, so callers catch one thing
class LLMError(RuntimeError):
    """Raised when the language model cannot produce an answer."""


# Everything we need to talk to the API, loaded once
@dataclass(frozen=True)
class Settings:
    """Immutable snapshot of the API configuration."""

    api_key: str
    base_url: str
    model: str


# Read the configuration from the environment (and from .env)
# Returns None when no API key is configured.
def load_settings() -> Settings | None:
    """Load API settings from .env / environment variables."""
    # load_dotenv does nothing if .env is missing, and never overrides real env vars
    load_dotenv()
    # .strip() removes accidental spaces or newlines copied into the file
    api_key = os.getenv("LLM_API_KEY", "").strip()
    # Without a key we cannot call anything: report it and let the caller decide
    if not api_key:
        logger.warning("LLM_API_KEY is not set, so the model cannot be called")
        return None
    # rstrip("/") avoids a double slash when we append "/chat/completions"
    base_url = os.getenv("LLM_BASE_URL", DEFAULT_BASE_URL).strip().rstrip("/")
    model = os.getenv("LLM_MODEL", DEFAULT_MODEL).strip()
    # Hand back a frozen dataclass instead of three loose variables
    return Settings(api_key=api_key, base_url=base_url, model=model)


# Build the JSON body the /chat/completions endpoint expects.
# Kept separate from complete() so it can be tested without any network access.
def build_payload(settings: Settings, system_prompt: str, user_prompt: str) -> dict:
    """Build the request body for an OpenAI-compatible chat completion."""
    return {
        "model": settings.model,
        # The system message sets the rules; the user message carries the question
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        # Low temperature = less creative, more repeatable wording (good for RAG)
        "temperature": 0.2,
        # We want one complete answer, not a token stream
        "stream": False,
    }


# Ask the model one question with one system prompt and return the answer text.
def complete(
    system_prompt: str,
    user_prompt: str,
    settings: Settings | None = None,
    timeout: float = TIMEOUT_SECONDS,
) -> str:
    """Call the chat completions API and return the answer as plain text."""
    # Use the caller's settings, or load them from .env if none were passed
    settings = settings or load_settings()
    if settings is None:
        raise LLMError("LLM_API_KEY is not set")
    # OpenAI-compatible APIs share this path
    url = f"{settings.base_url}/chat/completions"
    # The key travels in a header, never in the URL and never in the log
    headers = {
        "Authorization": f"Bearer {settings.api_key}",
        "Content-Type": "application/json",
    }
    try:
        # json= serializes the dict and sets the Content-Type header for us
        response = requests.post(
            url,
            json=build_payload(settings, system_prompt, user_prompt),
            headers=headers,
            timeout=timeout,
        )
        # Raise HTTPError for 401, 429, 500 and friends
        response.raise_for_status()
    # Timeout must be caught before RequestException (it is a subclass)
    except requests.exceptions.Timeout as exc:
        logger.error("Model request timed out after %s seconds", timeout)
        raise LLMError(f"model request timed out after {timeout} seconds") from exc
    # Authentication, rate limit or server errors: keep the status code in the message
    except requests.exceptions.HTTPError as exc:
        status = exc.response.status_code
        logger.error("Model API returned HTTP %s: %s", status, exc.response.text[:300])
        raise LLMError(f"model API returned HTTP {status}") from exc
    # Connection problems, DNS failures, ...
    except requests.exceptions.RequestException as exc:
        logger.error("Model request failed: %s", exc)
        raise LLMError(f"model request failed: {exc}") from exc

    # A 200 response can still be HTML or an error object, so parsing can fail
    try:
        data = response.json()
        # Walk the documented response shape: choices -> first -> message -> content
        answer = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        logger.error("Unexpected response from the model: %s", response.text[:300])
        raise LLMError("unexpected response from the model") from exc

    # Strip leading/trailing whitespace the model sometimes adds
    answer = (answer or "").strip()
    if not answer:
        raise LLMError("model returned an empty answer")
    # Record the call: the key is never included
    logger.info("Model %s answered (%s characters)", settings.model, len(answer))
    return answer