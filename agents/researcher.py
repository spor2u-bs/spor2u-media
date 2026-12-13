"""Per-league stat fetchers, plus scoreboard/leaders/ladder/upset extraction.

One fetch function per league. Every raw response is cached to
data/cache/YYYY-MM-DD/<key>.json so a day's pipeline run never hits the
same endpoint twice.

Data coverage is uneven across free tiers (confirmed 13 Dec 2026):
  - NBA (balldontlie): scores only. /stats and /season_averages are both
    401 on the free key -- no player stats, so no NBA stat leaders and no
    NBA ladder (no free standings endpoint either).
  - EPL (football-data.org): scores, stat leaders (/scorers), ladder
    (/standings) -- full coverage.
  - AFL (Squiggle): scores, ladder (/standings) -- /pav (player value)
    returned empty for every param combination tried, including a
    definitely-completed 2024 round, so treated as unusable for now.
  - NRL: no free official API at all. Only Blake's manually-updated
    data/nrl_ladder.csv, when present, so NRL can only ever contribute a
    ladder -- never scores, leaders or upsets.
"""

from __future__ import annotations

import csv
import time
from datetime import timedelta

import requests

from agents.common import (
    DATA_DIR,
    cache_dir_for_today,
    get_logger,
    load_json,
    now_sydney,
    require_env,
    save_json,
    to_sydney_display,
)

log = get_logger("researcher")

CONTACT_EMAIL = "blake1711@gmail.com"
REQUEST_TIMEOUT = 15

BALLDONTLIE_BASE = "https://api.balldontlie.io/v1"
FOOTBALL_DATA_BASE = "https://api.football-data.org/v4"
SQUIGGLE_BASE = "https://api.squiggle.com.au/"

# An upset is a lower-ranked team beating a team at least this many ladder
# places above it -- a position-based definition only, deliberately not
# involving odds/probabilities, per the no-betting-language rule.
UPSET_RANK_GAP = 6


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
    """Keep only what a prompt should ever cite -- not balldontlie's dozens
    of quarter-by-quarter/timeout fields -- and convert the UTC datetime to
    Sydney time so it never leaks into copy unconverted (this is exactly how
    a raw "20:00:00.000Z" ended up in a carousel slide once)."""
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


def _slim_fd_standings(resp: dict | None) -> list[dict]:
    if not resp or not resp.get("standings"):
        return []
    table = resp["standings"][0].get("table", [])
    return [
        {
            "rank": row["position"],
            "team": row["team"]["name"],
            "played": row["playedGames"],
            "won": row["won"],
            "drawn": row["draw"],
            "lost": row["lost"],
            "points": row["points"],
        }
        for row in table
    ]


def _slim_fd_scorers(resp: dict | None) -> list[dict]:
    return [
        {
            "player": s["player"]["name"],
            "team": s["team"]["name"],
            "goals": s.get("goals"),
            "assists": s.get("assists"),
            "played": s.get("playedMatches"),
        }
        for s in (resp or {}).get("scorers", [])
    ]


def fetch_epl() -> dict:
    today = now_sydney().date()
    in_7_days = today + timedelta(days=7)

    def fetch():
        return {
            "standings": _slim_fd_standings(_fd_get("/competitions/PL/standings")),
            "scorers": _slim_fd_scorers(_fd_get("/competitions/PL/scorers", {"limit": 10})),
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


def _slim_sq_standings(resp: dict | None) -> list[dict]:
    rows = (resp or {}).get("standings", [])
    return [
        {
            "rank": row["rank"],
            "team": row["name"],
            "played": row["played"],
            "won": row["wins"],
            "lost": row["losses"],
            "drawn": row["draws"],
            "points": row["pts"],
            "percentage": row["percentage"],
        }
        for row in rows
    ]


def fetch_afl() -> dict:
    year = now_sydney().year

    def fetch():
        return {
            "games": _sq_get({"q": "games", "year": str(year)}),
            "standings": _slim_sq_standings(_sq_get({"q": "standings"})),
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

def read_nrl_ladder() -> list[dict]:
    path = DATA_DIR / "nrl_ladder.csv"
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def nrl_has_data() -> bool:
    """NRL has no API at all -- the only thing it can ever contribute is
    Blake's manually-updated ladder CSV, when he's kept it current."""
    return len(read_nrl_ladder()) > 0


IN_SEASON_CHECKS = {
    "NBA": nba_in_season,
    "EPL": epl_in_season,
    "AFL": afl_in_season,
    "NRL": nrl_has_data,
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


# --- Scoreboard / stat leaders / ladder / upsets --------------------------

def get_scoreboard(league: str) -> list[dict]:
    """Yesterday's completed games for this league, as clean rows."""
    if league == "NBA":
        games = fetch_nba().get("yesterday_games", {}).get("data", [])
        return [g for g in games if g.get("status") == "final"]
    if league == "EPL":
        matches = fetch_epl().get("recent_matches", {}).get("matches", [])
        return [m for m in matches if m.get("status") == "FINISHED"]
    if league == "AFL":
        games = fetch_afl().get("games", {}).get("games", [])
        yesterday = (now_sydney().date() - timedelta(days=1)).isoformat()
        return [g for g in games if str(g.get("date", "")).startswith(yesterday) and g.get("complete") == 100]
    return []  # NRL: no free API


def get_stat_leaders(league: str) -> list[dict]:
    """Only EPL has a free stat-leaders source (top scorers)."""
    if league == "EPL":
        return fetch_epl().get("scorers", [])
    return []


def get_ladder(league: str) -> list[dict]:
    if league == "EPL":
        return fetch_epl().get("standings", [])
    if league == "AFL":
        return fetch_afl().get("standings", [])
    if league == "NRL":
        return read_nrl_ladder()
    return []  # NBA: no free standings endpoint


def detect_upset(league: str) -> dict | None:
    """The day's biggest upset, if any: the winner was ranked at least
    UPSET_RANK_GAP places below the loser. Position-based only -- no odds
    or betting-style probability involved."""
    ladder = get_ladder(league)
    if not ladder:
        return None
    rank_by_team = {row["team"]: row["rank"] for row in ladder}

    games = get_scoreboard(league)
    best = None
    for g in games:
        if league == "EPL":
            home, away = g["home_team"], g["away_team"]
            home_score, away_score = g["home_score"], g["away_score"]
        elif league == "AFL":
            home, away = g.get("hteam"), g.get("ateam")
            home_score, away_score = g.get("hscore"), g.get("ascore")
        else:
            continue
        if home_score is None or away_score is None or home_score == away_score:
            continue
        winner, loser = (home, away) if home_score > away_score else (away, home)
        winner_rank, loser_rank = rank_by_team.get(winner), rank_by_team.get(loser)
        if winner_rank is None or loser_rank is None:
            continue
        gap = winner_rank - loser_rank
        if gap >= UPSET_RANK_GAP and (best is None or gap > best["rank_gap"]):
            best = {
                "league": league,
                "winner": winner,
                "winner_rank": winner_rank,
                "loser": loser,
                "loser_rank": loser_rank,
                "rank_gap": gap,
                "score": f"{home_score}-{away_score}",
            }
    return best
