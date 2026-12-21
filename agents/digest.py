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

# Each time is set for when that day's Sydney-dated slate has actually
# finished -- get_scoreboard only shows *today's* completed games (not
# yesterday's), so posting before the slate wraps up would mean an empty
# or incomplete post. A league only posts if it's actually in season.
# Change here to retime any league -- see README.
LEAGUE_POST_TIME = {
    # NBA tips off US-evening, landing Sydney-morning through ~2pm AEDT;
    # games run ~2.5h, so the full day's slate isn't done until ~4:30pm.
    # Posted at 7pm (Blake's call, 21 Dec 2026) rather than right at ~4:30pm
    # for extra buffer.
    "NBA": (19, 0),
    # EPL kicks off UK-afternoon/evening, landing Sydney ~2-5am AEDT and
    # wrapping by ~7am -- posted at 9am (Blake's call, 21 Dec 2026) for
    # extra buffer beyond the ~7am full-slate finish.
    "EPL": (9, 0),
    # AFL/NRL are Australian-local competitions that often play night
    # fixtures -- no real season data to validate against yet (both
    # off-season as of Dec 2026), so these are a reasonable placeholder;
    # revisit once each season actually starts.
    "AFL": (21, 0),
    "NRL": (21, 30),
}


def is_ladder_day() -> bool:
    """Weekly cadence for the ladder/award-favourites addition."""
    return now_sydney().weekday() == 0  # Monday


def _build_extra(league: str) -> dict | None:
    if is_ladder_day():
        # NBA has no free ladder/standings source at all (see researcher.py),
        # so its weekly addition is an awards-race media roundup instead.
        if league == "NBA":
            tracker = researcher.get_award_tracker(league)
            if tracker:
                return {"type": "awards", "items": tracker}
        else:
            ladder = researcher.get_ladder(league)
            if ladder:
                return {"type": "ladder", "ladder": ladder}
    upset = researcher.detect_upset(league)
    if upset:
        return {"type": "upset", **upset}
    return None


def post_time_has_passed(league: str) -> bool:
    hour, minute = LEAGUE_POST_TIME.get(league, (12, 0))
    now = now_sydney()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= target


def due_leagues_to_generate(already_generated: set) -> list[str]:
    """In-season leagues whose post_time has arrived and that haven't had
    their content generated yet today. Different leagues finish their day's
    slate at very different times (NBA ~4:30pm, EPL ~7am), so this has to be
    checked repeatedly through the day (see agents.pipeline.run_tick),
    not just once in a single morning window."""
    return [
        league for league in researcher.in_season_leagues()
        if league not in already_generated and post_time_has_passed(league)
    ]


def assemble_for_leagues(leagues: list[str]) -> dict:
    date = today_str()
    posts = {}
    for league in leagues:
        scoreboard = researcher.get_scoreboard(league)
        leaders = researcher.get_stat_leaders(league)
        news = researcher.get_news(league)
        extra = _build_extra(league)
        assist_leaders = researcher.get_assist_leaders(league)
        clean_sheets = researcher.get_clean_sheets(league)
        win_streaks = researcher.get_win_streaks(league)
        has_real_pick = True  # the app always supports predicting this league while it's in season

        post = writer.write_league_digest(
            league, scoreboard, leaders, news, extra, f"{date}-{league.lower()}", has_real_pick,
            assist_leaders=assist_leaders, clean_sheets=clean_sheets, win_streaks=win_streaks,
        )
        if post:
            hour, minute = LEAGUE_POST_TIME.get(league, (12, 0))
            post["slot"] = league
            post["post_time"] = f"{hour:02d}:{minute:02d}"
            posts[league] = post

    return posts


def assemble_today() -> dict:
    """Assembles every in-season league's post regardless of post_time --
    for manual runs/testing (`python -m agents.pipeline --until write`).
    Production generation uses due_leagues_to_generate + assemble_for_leagues
    instead, via agents.pipeline.run_tick, since leagues finish their day's
    slate at different times."""
    leagues = researcher.in_season_leagues()
    log.info("In-season leagues: %s", leagues)
    return assemble_for_leagues(leagues)
