"""Assembles one post per in-season league, each combining results, stat
leaders, real news from reputable sources, and (when relevant) a weekly
ladder or today's upset -- all from structured data, no LLM judgment about
"what's an interesting story" needed.

Each league posts at a fixed time of day (spread across the day so the
audience gets a predictable schedule per sport) -- a day with fewer
in-season leagues simply has fewer posts, rather than forcing unrelated
leagues together into shared slots.
"""

from __future__ import annotations

from agents import researcher, writer
from agents.common import get_logger, now_sydney, today_str

log = get_logger("digest")

# Spread across the day; a league only posts if it's actually in season.
# Change here to retime any league -- see README.
LEAGUE_POST_TIME = {
    "NBA": (7, 30),
    "NRL": (12, 0),
    "AFL": (16, 0),
    "EPL": (19, 30),
}


def is_ladder_day() -> bool:
    """Weekly cadence for the ladder/award-favourites addition."""
    return now_sydney().weekday() == 0  # Monday


def _build_extra(league: str) -> dict | None:
    if is_ladder_day():
        ladder = researcher.get_ladder(league)
        if ladder:
            return {"type": "ladder", "ladder": ladder}
    upset = researcher.detect_upset(league)
    if upset:
        return {"type": "upset", **upset}
    return None


def assemble_today() -> dict:
    date = today_str()
    leagues = researcher.in_season_leagues()
    log.info("In-season leagues: %s", leagues)

    posts = {}
    for league in leagues:
        scoreboard = researcher.get_scoreboard(league)
        leaders = researcher.get_stat_leaders(league)
        news = researcher.get_news(league)
        extra = _build_extra(league)
        has_real_pick = True  # the app always supports predicting this league while it's in season

        post = writer.write_league_digest(
            league, scoreboard, leaders, news, extra, f"{date}-{league.lower()}", has_real_pick
        )
        if post:
            hour, minute = LEAGUE_POST_TIME.get(league, (12, 0))
            post["slot"] = league
            post["post_time"] = f"{hour:02d}:{minute:02d}"
            posts[league] = post

    return posts
