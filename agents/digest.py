"""Assembles the day's 3 posts directly from structured stats data.

No LLM judgment about "what's an interesting story" happens here -- every
post type is fixed: scores (am), scores + stat leaders (midday), and a
weekly ladder or an upset alert (pm, whichever applies that day).
"""

from __future__ import annotations

from agents import researcher, writer
from agents.common import get_logger, now_sydney, today_str

log = get_logger("digest")

FIXTURE_LEAGUES = ("NBA", "EPL", "AFL")  # leagues whose in-season check means "has upcoming fixtures"


def _has_upcoming_fixture(leagues: list[str]) -> bool:
    return any(league in FIXTURE_LEAGUES for league in leagues)


def _pick_ladder_league(leagues: list[str]) -> tuple[str, list[dict]] | None:
    for league in leagues:
        ladder = researcher.get_ladder(league)
        if ladder:
            return league, ladder
    return None


def _pick_upset(leagues: list[str]) -> dict | None:
    best = None
    for league in leagues:
        upset = researcher.detect_upset(league)
        if upset and (best is None or upset["rank_gap"] > best["rank_gap"]):
            best = upset
    return best


def is_ladder_day() -> bool:
    """Weekly cadence for the ladder/award-favourites post."""
    return now_sydney().weekday() == 0  # Monday


def assemble_today() -> dict:
    date = today_str()
    leagues = researcher.in_season_leagues()
    log.info("In-season leagues: %s", leagues)

    scoreboard = {league: researcher.get_scoreboard(league) for league in leagues}
    leaders = {league: researcher.get_stat_leaders(league) for league in leagues}
    has_real_pick = _has_upcoming_fixture(leagues)

    posts = {}

    am_post = writer.write_scoreboard_reel(scoreboard, f"{date}-am", has_real_pick)
    if am_post:
        am_post["slot"] = "am"
        posts["am"] = am_post

    midday_post = writer.write_scoreboard_carousel(scoreboard, leaders, f"{date}-midday", has_real_pick)
    if midday_post:
        midday_post["slot"] = "midday"
        posts["midday"] = midday_post

    pm_post = None
    if is_ladder_day():
        picked = _pick_ladder_league(leagues)
        if picked:
            league, ladder = picked
            pm_post = writer.write_ladder_carousel(league, ladder, f"{date}-pm", has_real_pick)
    if pm_post is None:
        upset = _pick_upset(leagues)
        if upset:
            pm_post = writer.write_upset_carousel(upset, f"{date}-pm", has_real_pick)
    if pm_post is None:
        # Fallback: no ladder day and no upset today -- reuse the scoreboard
        # carousel content rather than leave the slot empty.
        pm_post = writer.write_scoreboard_carousel(scoreboard, leaders, f"{date}-pm", has_real_pick)
    if pm_post:
        pm_post["slot"] = "pm"
        posts["pm"] = pm_post

    return posts
