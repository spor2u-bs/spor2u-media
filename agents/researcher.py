"""Per-league stat fetchers, plus scoreboard/leaders/ladder/upset extraction.

One fetch function per league. Every raw response is cached to
data/cache/YYYY-MM-DD/<key>.json so a day's pipeline run never hits the
same endpoint twice.

Data coverage is uneven across free tiers (confirmed 13 Dec 2026):
  - NBA (balldontlie): scores only. /stats and /season_averages are both
    401 on the free key -- no player stats, so no NBA stat leaders and no
    NBA ladder (no free standings endpoint either).
  - EPL (football-data.org): scores, stat leaders (/scorers, also used for
    assist leaders), ladder (/standings), clean sheets (computed from
    scores) and win/unbeaten/clean-sheet/scoring streaks (computed from a
    full season of finished matches) -- full coverage.
  - AFL (Squiggle): scores, ladder (/standings) -- /pav (player value)
    returned empty for every param combination tried, including a
    definitely-completed 2024 round, so treated as unusable for now.
  - NRL (fixturedownload.com, confirmed 25 Dec 2026): the same free,
    no-key JSON feed the Spor2u app itself uses for NRL fixtures/results
    (netlify/functions/lib/fixtureDownload.mjs in the app repo). Scores and
    a computed ladder (no standings endpoint, so built here from the
    season's results -- 2 competition points per win, 1 each for a draw,
    sorted by points then points differential then points for). No player
    stats are in the feed at all, so no NRL leaders/assists/clean
    sheets/streaks -- those stay empty rather than invented.
"""

from __future__ import annotations

import calendar
import re
import time
from datetime import datetime, timedelta, timezone
from urllib.parse import quote, urlparse

import feedparser
import requests

from agents.common import (
    cache_dir_for_today,
    get_logger,
    load_json,
    now_sydney,
    require_env,
    save_json,
    to_sydney_date,
    to_sydney_display,
)

log = get_logger("researcher")

CONTACT_EMAIL = "blake1711@gmail.com"
REQUEST_TIMEOUT = 15

BALLDONTLIE_BASE = "https://api.balldontlie.io/v1"
FOOTBALL_DATA_BASE = "https://api.football-data.org/v4"
SQUIGGLE_BASE = "https://api.squiggle.com.au/"
SPORTAPI_BASE = "https://sportapi.ai/api"
FIXTUREDOWNLOAD_BASE = "https://fixturedownload.com/feed/json"

# The NRL season this pipeline tracks -- fixturedownload.com's "nrl-2027"
# feed is the 2027 season (round 1 kicks off 28 Feb 2027), same season the
# app itself syncs (netlify/functions/nrl-sync-scheduled.mjs). Confirmed via
# robots.txt (25 Dec 2026) that /feed/json/ is allowed for a plain, honestly
# identified User-Agent -- only /download/ and a named list of AI/training
# crawlers are disallowed.
NRL_CURRENT_SEASON = 2027

# Squiggle's own fixtures already cover AFL's 2027 Round 1 (confirmed 25 Dec
# 2026: kicks off 17 Mar 2027) -- same "track the upcoming season by a fixed
# year" reasoning as NRL_CURRENT_SEASON above.
AFL_CURRENT_SEASON = 2027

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


def _bdl_get_all_games(params: dict) -> list[dict]:
    """Paginated /games fetch -- a 10-day window has more than one page's
    worth of games (the default page size is 25), and without pagination
    the earliest dates alone fill the page, silently cutting off every game
    from "today" onward. Confirmed as the root cause of nba_in_season()
    wrongly reporting NBA as not in season on 21 Dec 2026, with zero games
    in the "upcoming" bucket despite 9 completed games that same day."""
    all_games = []
    cursor = None
    for _ in range(10):  # safety cap
        page_params = {**params, "per_page": 100}
        if cursor:
            page_params["cursor"] = cursor
        raw = _bdl_get("/games", page_params) or {}
        all_games.extend(raw.get("data", []))
        cursor = (raw.get("meta") or {}).get("next_cursor")
        if not cursor:
            break
    return all_games


def fetch_nba() -> dict:
    """Today's and yesterday's games, plus upcoming games in the next 7 days.

    balldontlie's dates[]/start_date/end_date params are anchored to the US
    game date, not Sydney's -- an evening US game can land on the *next*
    Sydney calendar day. Querying Sydney dates directly against those params
    silently returned the wrong, still-"scheduled" games (confirmed 14 Dec
    2026). Fixed by fetching a window wide enough to cover the offset either
    way, then bucketing every game by its own actual Sydney date instead of
    trusting the provider's per-day filtering to agree with Sydney's."""
    today = now_sydney().date()
    window_start = today - timedelta(days=3)
    window_end = today + timedelta(days=7)

    def fetch():
        games = _bdl_get_all_games({"start_date": str(window_start), "end_date": str(window_end)})

        yesterday_games, today_games, upcoming_games = [], [], []
        for g in games:
            game_date = to_sydney_date(g.get("datetime") or "")
            if game_date is None:
                continue
            if game_date == today - timedelta(days=1):
                yesterday_games.append(g)
            elif game_date == today:
                today_games.append(g)
            elif today < game_date <= today + timedelta(days=7):
                upcoming_games.append(g)

        return {
            "yesterday_games": {"data": [_slim_bdl_game(g) for g in yesterday_games]},
            "today_games": {"data": [_slim_bdl_game(g) for g in today_games]},
            "upcoming_games": {"data": [_slim_bdl_game(g) for g in upcoming_games]},
        }

    return _cached_or("nba", fetch) or {}


def nba_in_season() -> bool:
    data = fetch_nba()
    upcoming = (data.get("upcoming_games") or {}).get("data") or []
    return len(upcoming) > 0


# balldontlie's /stats and /season_averages are still 401 on the free key
# (confirmed again 21 Dec 2026, despite their own marketing copy suggesting
# otherwise -- tested directly, not taken on faith). SportAPI.ai's free tier
# (1000 req/day, no card) has the box-score data instead -- note its
# /leagues/nba/leaders endpoint is season-to-date averages with no date
# filter, which is NOT what's used below (Blake's call, 22 Dec 2026: today's
# games only, not the season) -- see get_nba_league_leaders.
NBA_DAILY_STAT_KEYS = {
    "pts": "Points", "reb": "Rebounds", "ast": "Assists",
    "stl": "Steals", "blk": "Blocks", "tov": "Turnovers", "tpm": "3-Pointers Made",
}

NBA_LEADERS_PER_CATEGORY = 5


def _sportapi_get(path: str, params: dict | None = None):
    headers = {"X-Api-Key": require_env("SPORTAPI_KEY")}
    resp = requests.get(f"{SPORTAPI_BASE}{path}", headers=headers, params=params, timeout=REQUEST_TIMEOUT)
    resp.raise_for_status()
    return resp.json()


def _sportapi_games_on_date(date_str: str) -> list[dict]:
    """league="nba" and tz=Australia/Sydney both confirmed live (21 Dec
    2026): the tz param buckets games by Sydney's calendar day itself, so
    (unlike balldontlie/football-data) there's no US/UK-date-boundary
    class of bug to work around here."""
    resp = _sportapi_get(
        f"/basketball/games/date/{date_str}", {"tz": "Australia/Sydney", "league": "nba"}
    )
    if not resp.get("success"):
        return []
    return resp.get("data", [])


def _sportapi_box_score_with_teams(game: dict) -> list[dict]:
    resp = _sportapi_get(f"/basketball/games/{game['id']}/players")
    if not resp.get("success"):
        return []
    data = resp.get("data", {})
    home_abbr = (game.get("home") or {}).get("abbreviation", "")
    away_abbr = (game.get("away") or {}).get("abbreviation", "")
    return [
        {**p, "team_abbr": home_abbr} for p in (data.get("home") or [])
    ] + [
        {**p, "team_abbr": away_abbr} for p in (data.get("away") or [])
    ]


def get_nba_league_leaders(date_str: str | None = None) -> list[dict]:
    """Top 5 performers in each of 7 box-score categories from a single
    day's games, not season averages (Blake's call, 22 Dec 2026) -- one
    slide per category. Defaults to today (Sydney), but accepts an
    explicit ISO date for backfills/one-off re-sends of an earlier day.
    Aggregates every non-DNP player's box score across that day's
    completed NBA games (SportAPI.ai's /leaders endpoint has no date
    filter, so this hits the per-game box-score endpoint once per game
    instead -- ~10 calls/day, well within the free tier's 1000 req/day).
    Returns a list of {"stat", "leaders": [...]} dicts, one per category,
    each "leaders" entry shaped {"player", "team", "value"}."""
    date_str = date_str or now_sydney().date().isoformat()

    def fetch():
        games = [g for g in _sportapi_games_on_date(date_str) if g.get("status") == "FT"]

        all_stats = []
        for g in games:
            all_stats.extend(p for p in _sportapi_box_score_with_teams(g) if not p.get("dnp"))

        categories = []
        for stat_key, label in NBA_DAILY_STAT_KEYS.items():
            ranked = sorted(
                (p for p in all_stats if p.get(stat_key) is not None),
                key=lambda p: p[stat_key], reverse=True,
            )[:NBA_LEADERS_PER_CATEGORY]
            if ranked:
                categories.append({
                    "stat": label,
                    "leaders": [
                        {"player": p["player"]["name"], "team": p["team_abbr"], "value": p[stat_key]}
                        for p in ranked
                    ],
                })
        return categories

    return _cached_or(f"nba_leaders_{date_str}", fetch) or []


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
    """football-data's dateFrom/dateTo filter on UTC date, not Sydney's --
    a Saturday UK-evening kickoff is already Sunday morning AEDT, so (per
    the same class of bug found in fetch_nba) query a window wide enough to
    cover the offset either way and bucket each match by its own actual
    Sydney date, rather than trusting the provider's date filter to agree
    with Sydney's calendar."""
    today = now_sydney().date()
    window_start = today - timedelta(days=3)
    window_end = today + timedelta(days=7)

    def fetch():
        raw = _fd_get(
            "/competitions/PL/matches", {"dateFrom": str(window_start), "dateTo": str(window_end)}
        ) or {}
        matches = raw.get("matches", [])

        yesterday_matches, today_matches, upcoming_matches = [], [], []
        for m in matches:
            match_date = to_sydney_date(m.get("utcDate", ""))
            if match_date is None:
                continue
            if match_date == today - timedelta(days=1):
                yesterday_matches.append(m)
            elif match_date == today:
                today_matches.append(m)
            elif today < match_date <= today + timedelta(days=7):
                upcoming_matches.append(m)

        # limit=100 (confirmed the API's actual max, 21 Dec 2026) rather than
        # the original 10 -- /scorers is sorted by goals with no assists-sort
        # option, so a wide pool is needed for get_assist_leaders() to find
        # genuine assist leaders rather than just the top goalscorers' own
        # assist counts. Still won't surface a 0-goal pure playmaker, a real
        # but narrow gap given there's no dedicated assists endpoint.
        scorers = _slim_fd_scorers(_fd_get("/competitions/PL/scorers", {"limit": 100}))

        # Full season of finished matches, for get_win_streaks() -- used to
        # compute each team's current form across all their matches, not
        # just today's. One extra call/day, well within the free tier's
        # 10 req/min limit; 159 matches so far this season (confirmed 21 Dec
        # 2026) is small enough to hold and process in memory directly.
        season_raw = _fd_get("/competitions/PL/matches", {"status": "FINISHED"}) or {}
        season_matches = [_slim_fd_match(m) for m in season_raw.get("matches", [])]

        return {
            "standings": _slim_fd_standings(_fd_get("/competitions/PL/standings")),
            "scorers": scorers,
            "season_matches": season_matches,
            "yesterday_matches": {"matches": [_slim_fd_match(m) for m in yesterday_matches]},
            "today_matches": {"matches": [_slim_fd_match(m) for m in today_matches]},
            "upcoming_matches": {"matches": [_slim_fd_match(m) for m in upcoming_matches]},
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


# --- NRL (fixturedownload.com, no key needed) -----------------------------

def _fd_date_to_iso(date_utc: str) -> str:
    """fixturedownload's DateUtc is "YYYY-MM-DD HH:MM:SSZ" (a space, not
    "T") -- normalize so to_sydney_date/to_sydney_display (which expect
    real ISO8601) can parse it."""
    return date_utc.replace(" ", "T", 1) if date_utc else date_utc


def fetch_nrl(year: int = NRL_CURRENT_SEASON) -> dict:
    headers = {"User-Agent": f"spor2u-media (contact: {CONTACT_EMAIL})"}

    def fetch():
        resp = requests.get(f"{FIXTUREDOWNLOAD_BASE}/nrl-{year}", headers=headers, timeout=REQUEST_TIMEOUT)
        resp.raise_for_status()
        return {"matches": resp.json()}

    return _cached_or(f"nrl_{year}", fetch) or {}


def _nrl_matches() -> list[dict]:
    return (fetch_nrl() or {}).get("matches") or []


def nrl_in_season() -> bool:
    """Same "anything in the next 7 days" pattern as afl_in_season --
    correctly False for most of the year (NRL 2027 doesn't kick off until
    28 Feb 2027), which is exactly why M5's pre-season series exists as a
    separate, deliberately out-of-season posting path."""
    today = now_sydney().date()
    in_7_days = today + timedelta(days=7)
    for m in _nrl_matches():
        g_date = to_sydney_date(_fd_date_to_iso(m.get("DateUtc") or ""))
        if g_date and today <= g_date <= in_7_days:
            return True
    return False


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


# --- Scoreboard / stat leaders / ladder / upsets --------------------------

def get_scoreboard(league: str) -> list[dict]:
    """Today's (Sydney calendar date) completed games for this league --
    deliberately not yesterday's, per Blake's call; each league's
    LEAGUE_POST_TIME in agents/digest.py is set for when that day's own
    slate has actually finished, so "today" is always a real, complete
    picture by the time this is read, not an empty/partial one."""
    if league == "NBA":
        games = fetch_nba().get("today_games", {}).get("data", [])
        return [g for g in games if g.get("status") == "final"]
    if league == "EPL":
        matches = fetch_epl().get("today_matches", {}).get("matches", [])
        return [m for m in matches if m.get("status") == "FINISHED"]
    if league == "AFL":
        games = fetch_afl().get("games", {}).get("games", [])
        today_str_ = now_sydney().date().isoformat()
        return [
            g for g in games
            if str(g.get("date", "")).startswith(today_str_) and g.get("complete") == 100
        ]
    if league == "NRL":
        today = now_sydney().date()
        games = []
        for m in _nrl_matches():
            if m.get("HomeTeamScore") is None or m.get("AwayTeamScore") is None:
                continue
            g_date = to_sydney_date(_fd_date_to_iso(m.get("DateUtc") or ""))
            if g_date != today:
                continue
            games.append({
                "home_team": m["HomeTeam"], "away_team": m["AwayTeam"],
                "home_score": m["HomeTeamScore"], "away_score": m["AwayTeamScore"],
            })
        return games
    return []


def get_stat_leaders(league: str) -> list[dict]:
    """EPL: top scorers. NBA: top 5 per box-score category (see
    get_nba_league_leaders) -- a differently-shaped list (one slide per
    category), handled by writer._nba_leader_slides rather than
    writer._leaders_rows."""
    if league == "EPL":
        return fetch_epl().get("scorers", [])
    if league == "NBA":
        return get_nba_league_leaders()
    return []


def get_assist_leaders(league: str) -> list[dict]:
    """EPL only -- the same /scorers data as get_stat_leaders, re-sorted by
    assists. Only includes players with at least one goal this season (the
    endpoint has no separate assists-only listing), so a pure 0-goal
    playmaker wouldn't appear -- a narrow but real gap worth being upfront
    about."""
    if league != "EPL":
        return []
    scorers = fetch_epl().get("scorers", [])
    with_assists = [s for s in scorers if s.get("assists")]
    return sorted(with_assists, key=lambda s: s["assists"], reverse=True)


def get_clean_sheets(league: str) -> list[dict]:
    """Teams that didn't concede in today's completed matches -- computed
    directly from scores already fetched, no extra API call needed."""
    if league != "EPL":
        return []
    sheets = []
    for g in get_scoreboard(league):
        home, away = g["home_team"], g["away_team"]
        home_score, away_score = g["home_score"], g["away_score"]
        if home_score is None or away_score is None:
            continue
        if away_score == 0:
            sheets.append({"team": home, "result": f"{home_score}-{away_score} vs {away}"})
        if home_score == 0:
            sheets.append({"team": away, "result": f"{away_score}-{home_score} vs {home}"})
    return sheets


# A streak shorter than this isn't really newsworthy -- avoids calling a
# 2-game win run a "streak".
MIN_WIN_STREAK_LENGTH = 3

# Only "win" is offered as a cross-league streak -- NBA has no free
# per-player match-log endpoint and EPL's /scorers is season-totals only
# (confirmed 21 Dec 2026: /matches/{id} on this tier returns no goals/
# bookings events), so there's no way to compute a player's "scored in each
# of the last N matches" streak. Team win streaks are fully computable for
# both leagues from scores alone, which is what's offered here.


def _streak_length(games_newest_first: list[tuple[int, int]]) -> int:
    """How many of the most recent games (newest first) this team won."""
    n = 0
    for gf, ga in games_newest_first:
        if gf <= ga:
            break
        n += 1
    return n


def _team_game_outcomes(matches: list[tuple[str, str, int, int]]) -> dict[str, list[tuple[int, int]]]:
    """matches: chronologically-ordered (team_a, team_b, score_a, score_b).
    Returns each team's (goals/points_for, goals/points_against) per game,
    oldest first."""
    team_games: dict[str, list[tuple[int, int]]] = {}
    for a, b, sa, sb in matches:
        team_games.setdefault(a, []).append((sa, sb))
        team_games.setdefault(b, []).append((sb, sa))
    return team_games


def _fetch_nba_season_games() -> list[dict]:
    """All of this season's balldontlie games so far (scores only, free
    tier) -- paginated (see _bdl_get_all_games), since the season already
    exceeds one page by December. Cached once/day like everything else in
    this module."""
    season_start = "2026-10-01"  # NBA 2026-27 regular season start
    today = now_sydney().date()
    return _bdl_get_all_games({"start_date": season_start, "end_date": str(today)})


def get_win_streaks(league: str, min_length: int = MIN_WIN_STREAK_LENGTH, top_n: int = 5) -> list[dict]:
    """Every team currently on a win streak of at least min_length, longest
    first -- a daily list slide, not a single highlight. EPL: from this
    season's finished matches (same data as get_clean_sheets). NBA: from a
    separate paginated balldontlie fetch, since fetch_nba() only keeps a
    rolling window, not the full season."""
    if league == "EPL":
        matches = [
            (m["home_team"], m["away_team"], m["home_score"], m["away_score"])
            for m in sorted(fetch_epl().get("season_matches", []), key=lambda m: m.get("date_sydney") or "")
            if m.get("home_score") is not None and m.get("away_score") is not None
        ]
    elif league == "NBA":
        def fetch():
            return _fetch_nba_season_games()
        games = _cached_or("nba_season_games", fetch) or []
        finished = [g for g in games if g.get("status_state") == "final"]
        finished.sort(key=lambda g: g.get("datetime") or "")
        matches = [
            ((g.get("home_team") or {}).get("full_name"), (g.get("visitor_team") or {}).get("full_name"),
             g.get("home_team_score"), g.get("visitor_team_score"))
            for g in finished
            if g.get("home_team_score") is not None and g.get("visitor_team_score") is not None
        ]
    else:
        return []

    team_games = _team_game_outcomes(matches)
    streaks = [
        {"team": team, "length": _streak_length(list(reversed(games)))}
        for team, games in team_games.items()
    ]
    streaks = [s for s in streaks if s["length"] >= min_length]
    return sorted(streaks, key=lambda s: s["length"], reverse=True)[:top_n]


def _compute_nrl_ladder(matches: list[dict]) -> list[dict]:
    """fixturedownload.com has no standings endpoint, so this is computed
    from the season's played results -- standard NRL competition points
    (2 for a win, 1 each for a draw, 0 for a loss), ranked by points then
    points differential then points for."""
    table: dict[str, dict] = {}

    def row(team: str) -> dict:
        return table.setdefault(team, {"team": team, "played": 0, "won": 0, "lost": 0, "drawn": 0, "for": 0, "against": 0, "points": 0})

    for m in matches:
        hs, as_ = m.get("HomeTeamScore"), m.get("AwayTeamScore")
        if hs is None or as_ is None:
            continue
        home, away = row(m["HomeTeam"]), row(m["AwayTeam"])
        home["played"] += 1; away["played"] += 1
        home["for"] += hs; home["against"] += as_
        away["for"] += as_; away["against"] += hs
        if hs > as_:
            home["won"] += 1; home["points"] += 2
            away["lost"] += 1
        elif as_ > hs:
            away["won"] += 1; away["points"] += 2
            home["lost"] += 1
        else:
            home["drawn"] += 1; away["drawn"] += 1
            home["points"] += 1; away["points"] += 1

    ranked = sorted(
        table.values(),
        key=lambda r: (r["points"], r["for"] - r["against"], r["for"]),
        reverse=True,
    )
    for i, r in enumerate(ranked):
        r["rank"] = i + 1
        r["differential"] = r["for"] - r["against"]
    return ranked


def get_ladder(league: str) -> list[dict]:
    if league == "EPL":
        return fetch_epl().get("standings", [])
    if league == "AFL":
        return fetch_afl().get("standings", [])
    if league == "NRL":
        return _compute_nrl_ladder(_nrl_matches())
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
        if league in ("EPL", "NRL"):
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


# --- Pre-season (M5): last season's ladder + the new season's Round 1 ----
# NRL/AFL are both off-season right now, so the daily digest above never
# fires for them -- these two helpers feed a separate pre-season posting
# path (agents/digest.py's preseason functions) that can only honestly
# reference what's already real: last season's final table, and the new
# season's actual, already-published Round 1 fixture. No 2027 team news,
# signings or form exists anywhere in our data, so none of that is used.

def fetch_afl_standings_for_year(year: int) -> list[dict]:
    def fetch():
        return _slim_sq_standings(_sq_get({"q": "standings", "year": str(year)}))

    return _cached_or(f"afl_standings_{year}", fetch) or []


def get_last_season_ladder(league: str) -> list[dict]:
    """The most recently COMPLETED season's final ladder. Deliberately
    pinned to CURRENT_SEASON - 1 rather than now_sydney().year - 1, since
    the pre-season window runs right through the calendar's own year
    rollover into the new season's year."""
    if league == "NRL":
        return _compute_nrl_ladder(fetch_nrl(NRL_CURRENT_SEASON - 1).get("matches") or [])
    if league == "AFL":
        return fetch_afl_standings_for_year(AFL_CURRENT_SEASON - 1)
    return []


def get_round1_fixtures(league: str) -> list[dict]:
    """The new season's actual, already-scheduled Round 1 matches -- real
    fixture data (teams + kickoff), not a guessed date. Each dict:
    {"home_team", "away_team", "date"} (a Sydney-local date)."""
    if league == "NRL":
        matches = fetch_nrl(NRL_CURRENT_SEASON).get("matches") or []
        return [
            {
                "home_team": m["HomeTeam"], "away_team": m["AwayTeam"],
                "date": to_sydney_date(_fd_date_to_iso(m.get("DateUtc") or "")),
            }
            for m in matches if m.get("RoundNumber") == 1
        ]
    if league == "AFL":
        def fetch():
            return _sq_get({"q": "games", "year": str(AFL_CURRENT_SEASON)})

        games = (_cached_or(f"afl_games_{AFL_CURRENT_SEASON}", fetch) or {}).get("games") or []
        fixtures = []
        for g in games:
            if g.get("round") != 1:
                continue
            # "localtime" is Sydney-equivalent local time; "date" is the
            # venue's own local time (confirmed different for a WA game) --
            # localtime is what a countdown/date should be built from.
            d = (g.get("localtime") or g.get("date") or "")[:10]
            try:
                date = datetime.fromisoformat(d).date() if d else None
            except ValueError:
                date = None
            fixtures.append({"home_team": g.get("hteam"), "away_team": g.get("ateam"), "date": date})
        return fixtures
    return []


def get_round1_date(league: str):
    """The earliest Round 1 kickoff date, or None if Round 1 isn't in the
    fixture data yet."""
    dates = [f["date"] for f in get_round1_fixtures(league) if f.get("date")]
    return min(dates) if dates else None


# --- News (reputable sources only, not clickbait aggregators) ------------

NEWS_USER_AGENT = f"spor2u-media/1.0 (contact: {CONTACT_EMAIL})"

# Direct RSS feeds from established sports journalism -- real summaries,
# reliable direct article links. Preferred over Google News, whose RSS
# links are obfuscated redirects that need JS to resolve and are frequently
# blocked by the target site's own bot protection (confirmed 14 Dec 2026).
REPUTABLE_FEEDS = {
    "NBA": ["https://www.espn.com/espn/rss/nba/news"],
    "EPL": [
        "http://feeds.bbci.co.uk/sport/football/premier-league/rss.xml",
        "https://www.espn.com/espn/rss/soccer/news",
    ],
}

# Fallback for leagues without a reliable direct feed (AFL, NRL): Google
# News RSS, filtered to only these reputable domains, headline + source
# only (no fabricated body text) since the article link itself can't be
# reliably resolved.
REPUTABLE_DOMAINS = {
    "afl.com.au", "nrl.com", "foxsports.com.au", "news.com.au", "smh.com.au",
    "theage.com.au", "heraldsun.com.au", "abc.net.au", "theguardian.com",
    "espn.com", "bbc.co.uk", "bbc.com", "skysports.com", "theathletic.com",
}

_HTML_TAG_RE = re.compile(r"<[^>]+>")


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", _HTML_TAG_RE.sub(" ", text)).strip()


# Beyond this, a headline isn't "news" for today's post, it's a recycled
# old one -- confirmed as a real bug live on 24 Dec 2026: on a genuine
# no-games EPL day, BBC's RSS "latest" item was still the Dec 21 Villa-
# Chelsea match (already covered in an earlier post), and with no recency
# check it kept counting as fresh content, defeating the "skip when there's
# truly nothing to report" fix in writer.write_league_digest.
NEWS_MAX_AGE_HOURS = 36


def _is_recent(entry, max_age_hours: int = NEWS_MAX_AGE_HOURS) -> bool:
    published = entry.get("published_parsed")
    if not published:
        return True  # no date info to judge by -- don't drop it on that basis alone
    published_dt = datetime.fromtimestamp(calendar.timegm(published), tz=timezone.utc)
    return datetime.now(timezone.utc) - published_dt <= timedelta(hours=max_age_hours)


def _fetch_feed_items(url: str) -> list[dict]:
    try:
        feed = feedparser.parse(url, request_headers={"User-Agent": NEWS_USER_AGENT})
    except Exception as e:
        log.warning("News feed failed for %s: %s", url, e)
        return []
    return [
        {
            "title": e.get("title", ""),
            "summary": _strip_html(e.get("summary", "")),
            "link": e.get("link", ""),
        }
        for e in feed.entries
        if _is_recent(e)
    ]


def _fallback_google_news(league: str, max_items: int) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote(league)}&hl=en-AU&gl=AU&ceid=AU:en"
    try:
        feed = feedparser.parse(url, request_headers={"User-Agent": NEWS_USER_AGENT})
    except Exception as e:
        log.warning("Google News fallback failed for %s: %s", league, e)
        return []
    items = []
    for e in feed.entries:
        if not _is_recent(e):
            continue
        source_href = (e.get("source") or {}).get("href", "")
        domain = urlparse(source_href).netloc.replace("www.", "")
        if not any(domain == d or domain.endswith("." + d) for d in REPUTABLE_DOMAINS):
            continue
        items.append({
            "title": e.get("title", ""),
            "summary": "",  # Google News RSS has no real body, just the headline repeated
            "source": (e.get("source") or {}).get("title", domain),
        })
        if len(items) >= max_items:
            break
    return items


def get_news(league: str, max_items: int = 3) -> list[dict]:
    """Recent news for this league from reputable sources only. NBA/EPL use
    direct feeds with real summaries; AFL/NRL fall back to source-filtered
    Google News headlines (no body text available for those)."""
    feeds = REPUTABLE_FEEDS.get(league)
    if not feeds:
        return _fallback_google_news(league, max_items)
    items = []
    for url in feeds:
        items.extend(_fetch_feed_items(url))
    return items[:max_items]
