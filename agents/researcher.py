"""Per-league stat fetchers and fact-sheet building.

One fetch function per league. Every raw response is cached to
data/cache/YYYY-MM-DD/<key>.json so a day's pipeline run never
hits the same endpoint twice.
"""

from __future__ import annotations

import csv
import json
import re
import time
from datetime import timedelta

import requests

from agents.common import (
    DATA_DIR,
    cache_dir_for_today,
    call_gemini_json,
    get_logger,
    load_json,
    now_sydney,
    render_prompt,
    to_sydney_display,
    require_env,
    save_json,
)

log = get_logger("researcher")

CONTACT_EMAIL = "blake1711@gmail.com"
REQUEST_TIMEOUT = 15

BALLDONTLIE_BASE = "https://api.balldontlie.io/v1"
FOOTBALL_DATA_BASE = "https://api.football-data.org/v4"
SQUIGGLE_BASE = "https://api.squiggle.com.au/"


def _cache(key: str, data) -> None:
    save_json(cache_dir_for_today() / f"{key}.json", data)


def _cached_or(key: str, fetch_fn):
    path = cache_dir_for_today() / f"{key}.json"
    cached = load_json(path, None)
    if cached is not None:
        return cached
    data = fetch_fn()
    if data is not None:
        _cache(key, data)
    return data


# --- NBA (balldontlie) ---------------------------------------------------

def _bdl_get(path: str, params: dict | None = None):
    url = f"{BALLDONTLIE_BASE}{path}"
    headers = {"Authorization": require_env("BALLDONTLIE_API_KEY")}
    try:
        resp = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
        if resp.status_code == 401:
            log.warning("balldontlie 401 on %s (likely a paid-tier endpoint), skipping", path)
            return None
        resp.raise_for_status()
        data = resp.json()
    finally:
        time.sleep(12)  # free tier: ~5 req/min
    return data


def _slim_bdl_game(g: dict) -> dict:
    """Keep only what a researcher/writer prompt should ever cite -- not
    balldontlie's dozens of quarter-by-quarter/timeout fields -- and convert
    the UTC datetime to Sydney time so it never leaks into copy unconverted
    (this is exactly how a raw "20:00:00.000Z" ended up in a carousel slide)."""
    return {
        "date_sydney": to_sydney_display(g.get("datetime") or ""),
        "home_team": (g.get("home_team") or {}).get("full_name"),
        "visitor_team": (g.get("visitor_team") or {}).get("full_name"),
        "home_team_score": g.get("home_team_score"),
        "visitor_team_score": g.get("visitor_team_score"),
        "status": g.get("status_state"),
        "postseason": g.get("postseason"),
    }


def _slim_bdl_games_response(resp: dict | None) -> dict:
    return {"data": [_slim_bdl_game(g) for g in (resp or {}).get("data", [])]}


def fetch_nba() -> dict:
    """Today's and yesterday's games, plus upcoming games in the next 7 days."""
    today = now_sydney().date()
    yesterday = today - timedelta(days=1)
    in_7_days = today + timedelta(days=7)

    def fetch():
        return {
            "yesterday_games": _slim_bdl_games_response(
                _bdl_get("/games", {"dates[]": str(yesterday)})
            ),
            "today_games": _slim_bdl_games_response(
                _bdl_get("/games", {"dates[]": str(today)})
            ),
            "upcoming_games": _slim_bdl_games_response(
                _bdl_get("/games", {"start_date": str(today), "end_date": str(in_7_days)})
            ),
        }

    return _cached_or("nba", fetch) or {}


def nba_in_season() -> bool:
    data = fetch_nba()
    upcoming = (data.get("upcoming_games") or {}).get("data") or []
    return len(upcoming) > 0


# --- EPL (football-data.org) --------------------------------------------

def _fd_get(path: str, params: dict | None = None):
    url = f"{FOOTBALL_DATA_BASE}{path}"
    headers = {"X-Auth-Token": require_env("FOOTBALL_DATA_API_KEY")}
    resp = requests.get(url, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _slim_fd_match(m: dict) -> dict:
    """Drop crests/referees/lastUpdated/etc, convert utcDate to Sydney time,
    and -- important given the no-betting-language rule -- drop the 'odds'
    key football-data.org includes by default (just an "activate odds
    package" message on our tier, but not something a prompt should see)."""
    full_time = ((m.get("score") or {}).get("fullTime")) or {}
    return {
        "date_sydney": to_sydney_display(m.get("utcDate", "")),
        "home_team": (m.get("homeTeam") or {}).get("name"),
        "away_team": (m.get("awayTeam") or {}).get("name"),
        "status": m.get("status"),
        "matchday": m.get("matchday"),
        "home_score": full_time.get("home"),
        "away_score": full_time.get("away"),
    }


def _slim_fd_matches_response(resp: dict | None) -> dict:
    return {"matches": [_slim_fd_match(m) for m in (resp or {}).get("matches", [])]}


def fetch_epl() -> dict:
    today = now_sydney().date()
    in_7_days = today + timedelta(days=7)

    def fetch():
        return {
            "standings": _fd_get("/competitions/PL/standings"),
            "scorers": _fd_get("/competitions/PL/scorers"),
            "recent_matches": _slim_fd_matches_response(
                _fd_get(
                    "/competitions/PL/matches",
                    {"dateFrom": str(today - timedelta(days=1)), "dateTo": str(today)},
                )
            ),
            "upcoming_matches": _slim_fd_matches_response(
                _fd_get(
                    "/competitions/PL/matches",
                    {"dateFrom": str(today), "dateTo": str(in_7_days)},
                )
            ),
        }

    return _cached_or("epl", fetch) or {}


def epl_in_season() -> bool:
    data = fetch_epl()
    upcoming = (data.get("upcoming_matches") or {}).get("matches") or []
    return len(upcoming) > 0


# --- AFL (Squiggle, no key needed) ---------------------------------------

def _sq_get(params: dict):
    headers = {"User-Agent": f"spor2u-media (contact: {CONTACT_EMAIL})"}
    resp = requests.get(SQUIGGLE_BASE, headers=headers, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def fetch_afl() -> dict:
    year = now_sydney().year

    def fetch():
        return {
            "games": _sq_get({"q": "games", "year": str(year)}),
            "standings": _sq_get({"q": "standings"}),
            "tips": _sq_get({"q": "tips", "year": str(year)}),
        }

    return _cached_or("afl", fetch) or {}


def afl_in_season() -> bool:
    data = fetch_afl()
    games = (data.get("games") or {}).get("games") or []
    today = now_sydney().date()
    in_7_days = today + timedelta(days=7)
    for g in games:
        date_str = (g.get("date") or "")[:10]
        if not date_str:
            continue
        try:
            from datetime import date as _date

            g_date = _date.fromisoformat(date_str)
        except ValueError:
            continue
        if today <= g_date <= in_7_days:
            return True
    return False


# --- NRL (no free official API) ------------------------------------------

_TAG_RE = re.compile(r"<[^>]+>")


def _extract_text(html: str) -> str:
    text = _TAG_RE.sub(" ", html)
    return re.sub(r"\s+", " ", text).strip()


def _fetch_article_text(url: str) -> str:
    try:
        resp = requests.get(
            url,
            headers={"User-Agent": f"spor2u-media (contact: {CONTACT_EMAIL})"},
            timeout=REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        return _extract_text(resp.text)[:4000]
    except requests.RequestException as e:
        log.warning("Could not fetch NRL source %s: %s", url, e)
        return ""


def _read_nrl_ladder() -> list[dict]:
    path = DATA_DIR / "nrl_ladder.csv"
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def fetch_nrl(candidate: dict) -> dict:
    """NRL has no free official API: lean on the candidate's own source
    articles plus an optional, manually-updated ladder CSV. Do not scrape
    NRL.com heavily -- only the handful of URLs the Scout already found."""
    urls = (candidate.get("source_urls") or [])[:2]
    articles = [{"url": u, "text": _fetch_article_text(u)} for u in urls]
    return {"articles": articles, "ladder": _read_nrl_ladder()}


def nrl_in_season() -> bool:
    # No fixtures API to check against. Off-season NRL simply produces very
    # little news/Reddit heat, so the Scout naturally deprioritises it instead
    # of us hard-coding season dates here.
    return True


IN_SEASON_CHECKS = {
    "NBA": nba_in_season,
    "EPL": epl_in_season,
    "AFL": afl_in_season,
    "NRL": nrl_in_season,
}


def in_season_leagues() -> list[str]:
    leagues = []
    for league, check in IN_SEASON_CHECKS.items():
        try:
            if check():
                leagues.append(league)
        except requests.RequestException as e:
            log.warning("Could not determine in-season status for %s (%s); assuming in season", league, e)
            leagues.append(league)
    return leagues


LEAGUE_DATA_FETCHERS = {
    "NBA": lambda candidate: fetch_nba(),
    "EPL": lambda candidate: fetch_epl(),
    "AFL": lambda candidate: fetch_afl(),
    "NRL": fetch_nrl,
}


#  Only the fields that describe *what the story is* -- never internal
# pipeline bookkeeping (score, slot, status, id), which has shown up in
# fact sheets cited as if it were a real-world stat (e.g. "8.4" as a
# "Trade Watch Priority Score").
_STORY_CONTEXT_FIELDS = ("league", "headline", "why_now", "angle", "source_urls")


def build_fact_sheet(candidate: dict) -> dict:
    fetch_fn = LEAGUE_DATA_FETCHERS.get(candidate["league"])
    data = fetch_fn(candidate) if fetch_fn else {}
    story_context = {k: candidate[k] for k in _STORY_CONTEXT_FIELDS if k in candidate}
    prompt = render_prompt(
        "researcher",
        candidate_json=json.dumps(story_context),
        data=json.dumps(data)[:12000],
    )
    return call_gemini_json(prompt)


def research_top_candidates(candidates: list[dict], top_n: int = 5) -> list[dict]:
    ranked = sorted(candidates, key=lambda c: c.get("score", 0), reverse=True)[:top_n]
    results = []
    for candidate in ranked:
        try:
            fact_sheet = build_fact_sheet(candidate)
        except Exception as e:
            log.error("Failed to research candidate %s: %s", candidate.get("id"), e)
            continue
        item = dict(candidate)
        item["fact_sheet"] = fact_sheet
        results.append(item)
    return results
