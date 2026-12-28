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
from agents.common import DATA_DIR, get_logger, load_json, now_sydney, save_json, today_str

log = get_logger("digest")

PRESEASON_STATE_PATH = DATA_DIR / "preseason_state.json"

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
    """Weekly cadence for the ladder addition."""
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


# --- Pre-season series (M5) -------------------------------------------------
# NRL and AFL are off-season right now, so due_leagues_to_generate/
# assemble_for_leagues above never fire for them -- this is a separate,
# deliberately out-of-season posting path that cycles through team
# previews, a "lock in your top 8" post, and a Round 1 countdown, 3x/week,
# reusing each league's own (otherwise idle) LEAGUE_POST_TIME slot.

PRESEASON_LEAGUES = ["NRL", "AFL"]
PRESEASON_POST_WEEKDAYS = {0, 2, 4}  # Monday, Wednesday, Friday (Sydney)


def _preseason_slot_key(league: str) -> str:
    return f"{league}_preseason"


def preseason_due(league: str, already_generated: set) -> bool:
    if _preseason_slot_key(league) in already_generated:
        return False
    if now_sydney().weekday() not in PRESEASON_POST_WEEKDAYS:
        return False
    if researcher.IN_SEASON_CHECKS[league]():
        # The real season has actually started -- the daily digest takes
        # over and this path should stay quiet.
        return False
    round1 = researcher.get_round1_date(league)
    if not round1 or now_sydney().date() >= round1:
        return False
    return post_time_has_passed(league)


def due_preseason_leagues(already_generated: set) -> list[str]:
    return [league for league in PRESEASON_LEAGUES if preseason_due(league, already_generated)]


def _load_preseason_state() -> dict:
    return load_json(PRESEASON_STATE_PATH, {})


def _next_preseason_slot(league: str) -> tuple[str, dict]:
    """Advances and persists this league's rotation, then returns the kind
    ("team_preview"/"top8"/"countdown") and context writer.write_preseason_post
    needs. Pattern repeats every 3 posts: two team previews (cycling the
    full last-season ladder in finishing order), then one post alternating
    between "top8" and "countdown_reel" ("push reels harder" -- Blake's
    call, 28 Dec 2026)."""
    state = _load_preseason_state()
    league_state = state.setdefault(league, {"team_cursor": 0, "special_cursor": 0, "post_count": 0})
    slot = league_state["post_count"] % 3

    last_year, new_year = researcher.NRL_CURRENT_SEASON - 1, researcher.NRL_CURRENT_SEASON
    if league == "AFL":
        last_year, new_year = researcher.AFL_CURRENT_SEASON - 1, researcher.AFL_CURRENT_SEASON
    round1_date = researcher.get_round1_date(league)

    if slot in (0, 1):
        ladder = researcher.get_last_season_ladder(league)
        kind, ctx = None, None
        if ladder:
            row = ladder[league_state["team_cursor"] % len(ladder)]
            league_state["team_cursor"] += 1
            kind, ctx = "team_preview", {
                "team": row["team"], "row": row, "last_year": last_year,
                "new_year": new_year, "round1_date": round1_date,
            }
    else:
        if league_state["special_cursor"] % 2 == 0:
            kind, ctx = "top8", {
                "ladder": researcher.get_last_season_ladder(league),
                "last_year": last_year, "round1_date": round1_date,
            }
        else:
            kind, ctx = "countdown_reel", {
                "fixtures": researcher.get_round1_fixtures(league),
                "round1_date": round1_date, "new_year": new_year,
            }
        league_state["special_cursor"] += 1

    league_state["post_count"] += 1
    save_json(PRESEASON_STATE_PATH, state)
    return kind, ctx


def assemble_preseason_for_league(league: str) -> dict | None:
    kind, ctx = _next_preseason_slot(league)
    if kind is None:
        log.warning("No pre-season ladder data for %s yet -- skipping", league)
        return None
    item_id = f"{today_str()}-{league.lower()}-preseason-{kind}"
    post = writer.write_preseason_post(league, kind, item_id, **ctx)
    if post:
        hour, minute = LEAGUE_POST_TIME.get(league, (12, 0))
        post["slot"] = _preseason_slot_key(league)
        post["post_time"] = f"{hour:02d}:{minute:02d}"
    return post
