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
# Used automatically (no manual GEMINI_MODEL switch needed) if GEMINI_MODEL's
# free-tier daily quota is exhausted (confirmed to happen -- 20 req/day on
# gemini-3.8-flash, hit in full on 21-22 Dec 2026). A different model has its
# own separate quota bucket. Once switched, stays switched for the rest of
# this process's lifetime (each tick.yml run is a fresh process, so the
# primary model gets retried fresh on the very next run).
GEMINI_FALLBACK_MODEL = os.environ.get("GEMINI_FALLBACK_MODEL", "gemini-3.6-flash")
_active_gemini_model = GEMINI_MODEL
GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
# Free-tier requests-per-minute caps vary a lot by model; this is 0 (no
# pacing) by default and only needed if you point GEMINI_MODEL at a model
# with a tight RPM limit.
GEMINI_CALL_DELAY_SECONDS = float(os.environ.get("GEMINI_CALL_DELAY_SECONDS", "0"))
# raw.githubusercontent.com, not the spor2u-bs.github.io Pages URL -- Pages
# requires Jekyll processing (or a .nojekyll file) and was silently dropping
# the whole docs/media/ directory; raw.githubusercontent.com serves the exact
# committed file with no build step and no propagation delay, and needs the
# full path including "docs/media" since that's where images actually live.
MEDIA_BASE_URL = os.environ.get(
    "MEDIA_BASE_URL", "https://raw.githubusercontent.com/spor2u-bs/spor2u-media/main/docs/media"
)

logging.basicConfig(
    level=os.environ.get("LOG_LEVEL", "INFO"),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


def now_sydney() -> datetime:
    return datetime.now(SYDNEY_TZ)


def to_sydney_display(iso_utc_str: str) -> str:
    """Parse a UTC ISO8601 timestamp (as returned by balldontlie,
    football-data.org, etc.) into a human-readable Sydney-time string, e.g.
    "7:00 AM AEDT, Mon 14 Dec". Raw UTC timestamps have leaked into post copy
    before (e.g. "20:00:00.000Z") because the model was handed them
    unconverted -- fetchers should convert before building a fact sheet."""
    if not iso_utc_str:
        return ""
    cleaned = iso_utc_str.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return iso_utc_str
    sydney_dt = dt.astimezone(SYDNEY_TZ)
    return sydney_dt.strftime("%-I:%M %p %Z, %a %d %b")


def to_sydney_date(iso_utc_str: str):
    """Like to_sydney_display, but returns the plain Sydney-local date --
    for bucketing games/matches by Sydney day. Needed because a provider's
    own date-filter params (e.g. balldontlie's dates[]) are anchored to
    that sport's home country's date, not Sydney's: a US night game can
    fall on a different Sydney calendar date than the US date you queried,
    so query a wide window and bucket by this instead of trusting the
    provider's own per-day filtering to line up with Sydney."""
    if not iso_utc_str:
        return None
    cleaned = iso_utc_str.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    return dt.astimezone(SYDNEY_TZ).date()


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


def _is_quota_exhausted(e: Exception) -> bool:
    msg = str(e)
    return "RESOURCE_EXHAUSTED" in msg or "429" in msg.split(" ", 1)[0]


def call_gemini_json(prompt_text: str, retry: bool = True):
    """Call Gemini with response_mime_type=application/json.

    Retries on two distinct failure modes: a transient server error (e.g. a
    503 "high demand" response, which Gemini's free tier hits often enough to
    matter) and an invalid-JSON response from the model itself. A daily
    free-tier quota exhaustion (a 429 ClientError, a third and distinct
    failure mode -- confirmed live 21-22 Dec 2026) switches to
    GEMINI_FALLBACK_MODEL automatically and retries immediately, rather than
    needing someone to notice and flip the GEMINI_MODEL repo variable by hand.
    """
    global _active_gemini_model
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
        if GEMINI_CALL_DELAY_SECONDS:
            time.sleep(GEMINI_CALL_DELAY_SECONDS)
        try:
            response = client.models.generate_content(
                model=_active_gemini_model,
                contents=prompt_text,
                config={"response_mime_type": "application/json"},
            )
        except genai_errors.ClientError as e:
            if _is_quota_exhausted(e) and _active_gemini_model != GEMINI_FALLBACK_MODEL:
                log.warning(
                    "Gemini quota exhausted on %s; switching to fallback %s",
                    _active_gemini_model, GEMINI_FALLBACK_MODEL,
                )
                _active_gemini_model = GEMINI_FALLBACK_MODEL
                return call_gemini_json(prompt_text, retry=retry)
            raise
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
