"""Config, Sydney time helpers, Gemini JSON calls, state load/save, logging."""

from __future__ import annotations

import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
PROMPTS_DIR = BASE_DIR / "prompts"
TEMPLATES_DIR = BASE_DIR / "templates"
DATA_DIR = BASE_DIR / "data"
CACHE_DIR = DATA_DIR / "cache"
DOCS_MEDIA_DIR = BASE_DIR / "docs" / "media"

SYDNEY_TZ = ZoneInfo("Australia/Sydney")

DRY_RUN = os.environ.get("DRY_RUN", "true").strip().lower() != "false"
GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "gemini-3.8-flash")
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def now_sydney() -> datetime:
    return datetime.now(SYDNEY_TZ)


def today_str() -> str:
    return now_sydney().strftime("%Y-%m-%d")


def require_env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        raise RuntimeError(f"Missing required env var: {name}")
    return value


def load_json(path: Path, default):
    if not path.exists():
        return default
    with open(path, "r") as f:
        return json.load(f)


def save_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")


def cache_dir_for_today() -> Path:
    d = CACHE_DIR / today_str()
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_prompt(name: str) -> str:
    return (PROMPTS_DIR / f"{name}.md").read_text()


def render_prompt(name: str, **kwargs) -> str:
    """Fill {placeholder} slots in a prompt template via plain string
    substitution rather than str.format, because the templates also contain
    literal example-JSON braces (e.g. the "Return JSON only: {...}" schemas)
    that str.format would try to parse as fields."""
    text = load_prompt(name)
    for key, value in kwargs.items():
        text = text.replace("{" + key + "}", str(value))
    return text


class GeminiJSONError(RuntimeError):
    pass


def call_gemini_json(prompt_text: str, retry: bool = True):
    """Call Gemini with response_mime_type=application/json.

    Retries on two distinct failure modes: a transient server error (e.g. a
    503 "high demand" response, which Gemini's free tier hits often enough to
    matter) and an invalid-JSON response from the model itself.
    """
    from google import genai
    from google.genai import errors as genai_errors

    if not GEMINI_API_KEY:
        raise RuntimeError("Missing required env var: GEMINI_API_KEY")

    client = genai.Client(api_key=GEMINI_API_KEY)
    log = get_logger("common.gemini")

    attempts = 3 if retry else 1
    last_error = None
    text = ""
    for attempt in range(attempts):
        try:
            response = client.models.generate_content(
                model=GEMINI_MODEL,
                contents=prompt_text,
                config={"response_mime_type": "application/json"},
            )
        except genai_errors.ServerError as e:
            last_error = e
            log.warning("Gemini server error (attempt %d/%d): %s", attempt + 1, attempts, e)
            if attempt < attempts - 1:
                time.sleep(5 * (attempt + 1))
            continue

        text = response.text or ""
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            last_error = e
            log.warning("Gemini returned invalid JSON (attempt %d/%d): %s", attempt + 1, attempts, e)

    raise GeminiJSONError(f"Gemini did not return valid JSON after {attempts} attempt(s): {last_error}\n{text}")
