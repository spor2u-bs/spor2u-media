"""Gathers feeds -> 8 ranked candidates, saved to data/queue.json."""

from __future__ import annotations

import json
from datetime import datetime, timedelta
from urllib.parse import quote

import feedparser

from agents import researcher
from agents.common import (
    DATA_DIR,
    call_gemini_json,
    get_logger,
    load_json,
    now_sydney,
    render_prompt,
    save_json,
    today_str,
)

log = get_logger("scout")

QUEUE_PATH = DATA_DIR / "queue.json"
POSTED_PATH = DATA_DIR / "posted.json"

MAX_ITEMS = 60
RECENT_TOPICS_DAYS = 14

NEWS_TERMS = {
    "NBA": "NBA",
    "NRL": "NRL",
    "AFL": "AFL",
    "EPL": '"Premier League"',
}

REDDIT_SUBS = {
    "NBA": "nba",
    "NRL": "nrl",
    "AFL": "AFL",
    "EPL": "PremierLeague",
}

USER_AGENT = "spor2u-media/1.0 (Instagram content scout; contact: blake1711@gmail.com)"


def _google_news_items(league: str, term: str) -> list[dict]:
    url = f"https://news.google.com/rss/search?q={quote(term)}&hl=en-AU&gl=AU&ceid=AU:en"
    try:
        feed = feedparser.parse(url, request_headers={"User-Agent": USER_AGENT})
    except Exception as e:
        log.warning("Google News RSS failed for %s: %s", league, e)
        return []
    return [
        {
            "league": league,
            "headline": entry.get("title", ""),
            "source": entry.get("source", {}).get("title", "Google News"),
            "url": entry.get("link", ""),
            "published": entry.get("published", ""),
        }
        for entry in feed.entries
    ]


def _reddit_items(league: str, sub: str) -> list[dict]:
    url = f"https://www.reddit.com/r/{sub}/top/.rss?t=day"
    try:
        feed = feedparser.parse(url, request_headers={"User-Agent": USER_AGENT})
    except Exception as e:
        log.warning("Reddit RSS failed for r/%s: %s", sub, e)
        return []
    if getattr(feed, "status", 200) in (403, 429):
        log.info("Reddit RSS blocked for r/%s, skipping", sub)
        return []
    return [
        {
            "league": league,
            "headline": entry.get("title", ""),
            "source": f"r/{sub}",
            "url": entry.get("link", ""),
            "published": entry.get("published", ""),
        }
        for entry in feed.entries
    ]


def _fixture_result_items(league: str) -> list[dict]:
    """Yesterday's results and today's fixtures, as brief scout items."""
    try:
        if league == "NBA":
            data = researcher.fetch_nba()
            games = (data.get("yesterday_games") or {}).get("data", []) + (
                data.get("today_games") or {}
            ).get("data", [])
            return [
                {
                    "league": league,
                    "headline": f"{g.get('visitor_team', '?')} @ {g.get('home_team', '?')}",
                    "source": "balldontlie",
                    "url": "",
                    "published": g.get("date_sydney", ""),
                }
                for g in games
            ]
        if league == "EPL":
            data = researcher.fetch_epl()
            matches = (data.get("recent_matches") or {}).get("matches", [])
            return [
                {
                    "league": league,
                    "headline": f"{m.get('home_team', '?')} vs {m.get('away_team', '?')}",
                    "source": "football-data.org",
                    "url": "",
                    "published": m.get("date_sydney", ""),
                }
                for m in matches
            ]
        if league == "AFL":
            data = researcher.fetch_afl()
            games = (data.get("games") or {}).get("games", [])
            today = now_sydney().date().isoformat()
            return [
                {
                    "league": league,
                    "headline": f"{g.get('ateam', '?')} vs {g.get('hteam', '?')}",
                    "source": "Squiggle",
                    "url": "",
                    "published": g.get("date", ""),
                }
                for g in games
                if str(g.get("date", "")).startswith(today)
            ]
    except Exception as e:
        log.warning("Could not fetch fixtures/results for %s: %s", league, e)
    return []


def _normalize_score(score) -> float:
    """The scout prompt asks for a single 'score' but the model sometimes
    returns the per-dimension breakdown (heat/aussie_angle/etc.) as a nested
    object instead -- coerce either shape down to one float so every
    downstream sort/compare can assume a plain number."""
    if isinstance(score, dict):
        if isinstance(score.get("overall"), (int, float)):
            return float(score["overall"])
        numeric_vals = [v for v in score.values() if isinstance(v, (int, float))]
        return sum(numeric_vals) / len(numeric_vals) if numeric_vals else 0.0
    if isinstance(score, (int, float)):
        return float(score)
    return 0.0


def _recent_topics(days: int = RECENT_TOPICS_DAYS) -> list[str]:
    posted = load_json(POSTED_PATH, [])
    cutoff = now_sydney() - timedelta(days=days)
    topics = []
    for p in posted:
        try:
            posted_at = datetime.fromisoformat(p["posted_at"])
        except (KeyError, ValueError):
            continue
        if posted_at >= cutoff:
            topics.append(p.get("topic", ""))
    return topics


def gather_items() -> list[dict]:
    in_season = researcher.in_season_leagues()
    items = []
    for league, term in NEWS_TERMS.items():
        items.extend(_google_news_items(league, term))
    for league, sub in REDDIT_SUBS.items():
        items.extend(_reddit_items(league, sub))
    for league in in_season:
        items.extend(_fixture_result_items(league))
    return items[:MAX_ITEMS]


def run() -> list[dict]:
    date = today_str()
    items = gather_items()
    in_season = researcher.in_season_leagues()
    recent_topics = _recent_topics()

    prompt = render_prompt(
        "scout",
        date=date,
        in_season=json.dumps(in_season),
        items=json.dumps(items)[:20000],
        recent_topics=json.dumps(recent_topics),
    )
    candidates = call_gemini_json(prompt)

    for i, c in enumerate(candidates):
        c["id"] = f"{date}-{i}"
        c["status"] = "scouted"
        c["score"] = _normalize_score(c.get("score"))

    save_json(QUEUE_PATH, {"date": date, "items": candidates})
    log.info("Scout produced %d candidates for %s", len(candidates), date)
    return candidates


if __name__ == "__main__":
    run()
