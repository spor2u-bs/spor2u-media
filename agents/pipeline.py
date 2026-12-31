"""Two entry points:

- run(until=...): manual/testing -- assembles every in-season league's post
  at once, regardless of its post_time. `python -m agents.pipeline [--until write|design|approve]`
- run_tick(): production -- called every ~20 minutes by tick.yml. Each
  league finishes its own day's slate at a different time (NBA ~4:30pm,
  EPL ~7am), so generation can't happen once in a single morning window --
  this checks which in-season leagues are due and not yet generated today,
  generates+sends just those, then processes approvals and publishes.
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta

from agents import approver, designer, digest, publisher, writer
from agents.common import DATA_DIR, get_logger, load_json, now_sydney, save_json, today_str

log = get_logger("pipeline")

QUEUE_PATH = DATA_DIR / "queue.json"
RECENT_EXPIRED_PATH = DATA_DIR / "recent_expired.json"
RECENT_EXPIRED_RETENTION_DAYS = 2

STAGES = ["write", "design", "approve"]

# A backup trigger (cron-job.org, every 15 min) now runs alongside GitHub's
# own schedule, so tick.yml can fire every ~7 min combined -- confirmed to
# hammer a failing Gemini call every 15 min during a sustained outage (24 Dec
# 2026: EPL retried, failed, and Telegram-notified every 15 min for 5+ hours
# straight). These two cooldowns are independent: attempts are throttled
# mainly to stop burning Gemini's daily quota on a call that's going to fail
# anyway; notifications are throttled separately (longer) so retrying more
# often than you're told about doesn't mean spam.
GENERATION_RETRY_COOLDOWN = timedelta(minutes=30)
NOTIFY_COOLDOWN = timedelta(minutes=60)


def _cooldown_elapsed(timestamps: dict, key: str, cooldown: timedelta) -> bool:
    last = timestamps.get(key)
    if not last:
        return True
    return now_sydney() - datetime.fromisoformat(last) >= cooldown


def _mark(timestamps: dict, key: str) -> None:
    timestamps[key] = now_sydney().isoformat()


def _design(posts: dict, date: str) -> None:
    from playwright.sync_api import sync_playwright

    live_comps = designer.load_live_comps()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        for league, post in posts.items():
            media = designer.render_item(post, date, page, live_comps)
            post["media"] = media
            post["status"] = "designed"
            log.info("Rendered %s (%s)", league, post["headline"])
        browser.close()


def run(until: str = "approve") -> None:
    if until not in STAGES:
        raise ValueError(f"--until must be one of {STAGES}")

    date = today_str()
    drafts = digest.assemble_today()
    print(f"\n=== Digest: {len(drafts)} posts ===")
    for slot, post in drafts.items():
        print(f"\n--- {slot}: [{post['league']}] {post['headline']} ({post['format']}) ---")
        print(json.dumps(post, indent=2))

    queue_data = load_json(QUEUE_PATH, {"date": date})
    queue_data["date"] = date
    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)

    if until == "write":
        return

    print(f"\n=== Designer: rendering {len(drafts)} items ===")
    _design(drafts, date)
    for slot, post in drafts.items():
        print(f"\n--- {slot}: [{post['league']}] {post['headline']} ---")
        print(json.dumps(post["media"], indent=2))

    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)

    if until == "design":
        return

    print(f"\n=== Approver: sending {len(drafts)} items to Telegram ===")
    approver.send_all_for_approval(drafts)
    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)
    print("Sent. Run `python -m agents.approver --read` (or wait for tick.yml) to pick up button taps.")


# Sentinel distinguishing "genuinely nothing to report today" (e.g. a
# no-games day -- stop checking until tomorrow) from an actual failure
# (None -- retry after GENERATION_RETRY_COOLDOWN). Before this, a no-games
# day was indistinguishable from a failure, so it was retried every tick
# forever, uselessly re-fetching scoreboard/leaders/news each time even
# after writer.write_league_digest's own nothing-to-report check correctly
# stopped it from wasting an actual Gemini call.
SKIP_NO_CONTENT = object()


def _generate_one(league: str, date: str, last_notified: dict):
    """Generate, render, and send a single league's post. Returns the post
    dict on success, SKIP_NO_CONTENT if there's genuinely nothing to report
    today, or None on an actual failure (logged + Telegram-notified,
    subject to NOTIFY_COOLDOWN). Isolating this per league means one
    failure (e.g. a Gemini outage) can't abort the whole tick and block
    approvals/publishing for every other league until the next scheduled
    window, hours later -- confirmed as the exact cause of a missed NBA
    post on 22 Dec 2026, where a single Gemini 503 while generating NBA
    crashed run_tick() before approver.read_updates(), process_redos(), or
    publisher.run() ever got a chance to execute, and the date rolled over
    before the next successful tick."""
    try:
        posts = digest.assemble_for_leagues([league])
    except Exception as e:
        log.error("Failed to assemble %s: %s", league, e)
        _notify_failure(league, e, last_notified)
        return None
    post = posts.get(league)
    if not post:
        log.info("Nothing to report for %s today -- won't check again until tomorrow", league)
        return SKIP_NO_CONTENT
    try:
        _design({league: post}, date)
        failed = approver.send_all_for_approval({league: post})
        if failed:
            raise RuntimeError("Telegram send failed after retries")
    except Exception as e:
        log.error("Failed to design/send %s: %s", league, e)
        _notify_failure(league, e, last_notified)
        return None
    return post


def _generate_preseason_one(league: str, date: str, last_notified: dict):
    """Pre-season equivalent of _generate_one (M5) -- generates one league's
    team-preview/top8/countdown post and sends it for approval. Isolated
    the same way: a failure here can't block the other pre-season league,
    the in-season leagues above, or approvals/publishing below."""
    slot = digest._preseason_slot_key(league)
    try:
        post = digest.assemble_preseason_for_league(league)
    except Exception as e:
        log.error("Failed to assemble preseason post for %s: %s", league, e)
        _notify_failure(f"{league} pre-season", e, last_notified)
        return None
    if not post:
        return SKIP_NO_CONTENT
    try:
        _design({slot: post}, date)
        failed = approver.send_all_for_approval({slot: post})
        if failed:
            raise RuntimeError("Telegram send failed after retries")
    except Exception as e:
        log.error("Failed to design/send preseason post for %s: %s", league, e)
        _notify_failure(f"{league} pre-season", e, last_notified)
        return None
    return post


# "Push reels harder" (Blake's call, 28 Dec 2026, after a review of what
# drives engagement/shareability): NBA and EPL each also get a short
# "Overnight in 60" recap reel alongside their daily carousel, built from
# the SAME already-generated, already-fact-checked digest post -- no extra
# Gemini call, no new fetch, just a second format of the same real content,
# sent to Telegram as its own independent approval item.
OVERNIGHT_REEL_LEAGUES = ["NBA", "EPL"]


def _overnight_reel_slot(league: str) -> str:
    return f"{league}_reel"


def _generate_overnight_reel(league: str, digest_post: dict, date: str, last_notified: dict):
    """Isolated the same way as _generate_one/_generate_preseason_one: a
    failure here can't block the main digest (already generated/sent by the
    time this runs) or anything else this tick."""
    slot = _overnight_reel_slot(league)
    item_id = f"{date}-{league.lower()}-overnight-reel"
    try:
        post = writer.write_overnight_reel(digest_post, item_id)
    except Exception as e:
        log.error("Failed to build overnight reel for %s: %s", league, e)
        _notify_failure(f"{league} reel", e, last_notified)
        return None
    try:
        _design({slot: post}, date)
        failed = approver.send_all_for_approval({slot: post})
        if failed:
            raise RuntimeError("Telegram send failed after retries")
    except Exception as e:
        log.error("Failed to design/send overnight reel for %s: %s", league, e)
        _notify_failure(f"{league} reel", e, last_notified)
        return None
    return post


def _notify_failure(league: str, e: Exception, last_notified: dict) -> None:
    _notify_error(
        last_notified, f"generate_{league}",
        f"⚠️ Failed to generate today's {league} post: {e}\nWill retry (checked every ~30 min while this persists).",
    )


def _notify_error(last_notified: dict, key: str, text: str) -> None:
    """Best-effort Telegram alert for a pipeline failure, throttled to at
    most once per NOTIFY_COOLDOWN per distinct failure (keyed by `key`) --
    so a problem surfaces promptly without repeating every single tick for
    as long as it persists (confirmed as a real problem 24 Dec 2026: EPL's
    generation failure notified every 15 min for 5+ hours straight once the
    cron-job.org backup trigger was added)."""
    if not _cooldown_elapsed(last_notified, key, NOTIFY_COOLDOWN):
        return
    _mark(last_notified, key)
    try:
        publisher._notify(text)
    except Exception:
        log.error("Could not send failure notification (original text: %s)", text)


def run_tick() -> None:
    try:
        _run_tick_body()
    except Exception as e:
        log.error("run_tick crashed: %s", e)
        # Can't key this on queue_data's own last_notified (it may not have
        # loaded yet), so a top-level crash always notifies -- expected to
        # be rare, unlike the per-league failures above.
        try:
            publisher._notify(f"🔥 Pipeline crashed this tick: {e}\nCheck GitHub Actions logs.")
        except Exception:
            log.error("Could not send crash notification")
        raise  # still fail the GitHub Actions run so it's visible there too


def _archive_orphaned_posts(old_date: str, orphaned: list) -> None:
    """Persists the about-to-be-discarded posts for RECENT_EXPIRED_RETENTION_DAYS
    so a late approval tap (confirmed 1 Jan 2027: a real tap, correctly
    formed, arriving 1-2 minutes after midnight -- right as the queue
    rolled over to the new day) can still be honoured instead of silently
    dropped. See approver.read_updates's archive fallback."""
    archive = load_json(RECENT_EXPIRED_PATH, {})
    archive[old_date] = {slot: post for slot, post in orphaned}
    cutoff = (now_sydney().date() - timedelta(days=RECENT_EXPIRED_RETENTION_DAYS)).isoformat()
    archive = {d: posts for d, posts in archive.items() if d >= cutoff}
    save_json(RECENT_EXPIRED_PATH, archive)


def _warn_about_orphaned_posts(old_queue_data: dict) -> None:
    """A post still sitting un-approved when the date rolls over is about to
    be replaced below (queue.json is keyed by a single "today", so
    yesterday's posts dict is simply swapped out) -- confirmed 28 Dec 2026
    as a real, repeated problem: posts across several separate days sat at
    "sent_for_approval" and just vanished with no warning, discovered only
    days later. Archives them (so a tap arriving just after the rollover
    still works -- confirmed 1 Jan 2027 as exactly what was happening) and
    notifies Telegram the same day either way, rather than leaving Blake to
    notice on his own."""
    old_date = old_queue_data.get("date")
    orphaned = [
        (slot, post) for slot, post in old_queue_data.get("posts", {}).items()
        if post.get("status") in ("sent_for_approval", "designed", "redo_requested")
    ]
    if not orphaned:
        return
    _archive_orphaned_posts(old_date, orphaned)
    lines = [f"⚠️ {len(orphaned)} post(s) from {old_date} were never approved and just expired with the new day:"]
    for slot, post in orphaned:
        lines.append(f"- {slot}: {post.get('headline', post.get('item_id'))} ({post.get('status')})")
    lines.append(f"A late approve/drop tap on these still works for the next {RECENT_EXPIRED_RETENTION_DAYS} days.")
    try:
        publisher._notify("\n".join(lines))
    except Exception:
        log.error("Could not send orphaned-post warning")


def _run_tick_body() -> None:
    date = today_str()
    queue_data = load_json(QUEUE_PATH, None)
    if not queue_data or queue_data.get("date") != date:
        if queue_data:
            _warn_about_orphaned_posts(queue_data)
        queue_data = {"date": date, "posts": {}, "generated": [], "last_attempt": {}, "last_notified": {}}

    generated = set(queue_data.get("generated", []))
    last_attempt = queue_data.setdefault("last_attempt", {})
    last_notified = queue_data.setdefault("last_notified", {})
    due = digest.due_leagues_to_generate(generated)
    ready = [league for league in due if _cooldown_elapsed(last_attempt, league, GENERATION_RETRY_COOLDOWN)]

    if ready:
        log.info("Generating today's post for: %s", ready)
        posts = queue_data.setdefault("posts", {})
        for league in ready:
            _mark(last_attempt, league)
            post = _generate_one(league, date, last_notified)
            if post is SKIP_NO_CONTENT:
                generated.add(league)  # nothing to report today; stop re-checking
            elif post:
                posts[league] = post
                generated.add(league)
            # else: a real failure -- left out of `generated` so it's
            # retried after GENERATION_RETRY_COOLDOWN, not forever skipped
    elif due:
        log.info("Leagues due but within retry cooldown, skipping this tick: %s", due)
    else:
        log.info("No leagues due for generation right now")

    # M5: NRL/AFL pre-season posts, a separate out-of-season path that
    # runs alongside the above rather than instead of it (due_leagues_to_
    # generate is empty for them right now; due_preseason_leagues is not).
    preseason_due = digest.due_preseason_leagues(generated)
    preseason_ready = [
        league for league in preseason_due
        if _cooldown_elapsed(last_attempt, digest._preseason_slot_key(league), GENERATION_RETRY_COOLDOWN)
    ]
    if preseason_ready:
        log.info("Generating today's pre-season post for: %s", preseason_ready)
        posts = queue_data.setdefault("posts", {})
        for league in preseason_ready:
            slot = digest._preseason_slot_key(league)
            _mark(last_attempt, slot)
            post = _generate_preseason_one(league, date, last_notified)
            if post is SKIP_NO_CONTENT:
                generated.add(slot)
            elif post:
                posts[slot] = post
                generated.add(slot)
    elif preseason_due:
        log.info("Pre-season leagues due but within retry cooldown, skipping this tick: %s", preseason_due)

    # "Push reels harder" -- an Overnight-in-60 companion reel for any
    # league whose main digest post already exists today (this tick or an
    # earlier one), independent of that digest's own approval status.
    posts = queue_data.setdefault("posts", {})
    reel_due = [
        league for league in OVERNIGHT_REEL_LEAGUES
        if league in posts and _overnight_reel_slot(league) not in generated
    ]
    reel_ready = [
        league for league in reel_due
        if _cooldown_elapsed(last_attempt, _overnight_reel_slot(league), GENERATION_RETRY_COOLDOWN)
    ]
    if reel_ready:
        log.info("Generating overnight reel for: %s", reel_ready)
        for league in reel_ready:
            slot = _overnight_reel_slot(league)
            _mark(last_attempt, slot)
            reel_post = _generate_overnight_reel(league, posts[league], date, last_notified)
            if reel_post:
                posts[slot] = reel_post
                generated.add(slot)
    elif reel_due:
        log.info("Overnight reels due but within retry cooldown, skipping this tick: %s", reel_due)

    queue_data["generated"] = sorted(generated)
    save_json(QUEUE_PATH, queue_data)

    try:
        approver.read_updates()
        approver.process_redos()
    except Exception as e:
        log.error("Approval processing failed: %s", e)
        _notify_error(last_notified, "approval_processing", f"⚠️ Approval processing failed this tick: {e}\nWill retry next tick.")
        save_json(QUEUE_PATH, queue_data)

    try:
        publisher.run()
    except Exception as e:
        log.error("Publishing failed: %s", e)
        _notify_error(last_notified, "publishing", f"⚠️ Publishing failed this tick: {e}\nWill retry next tick.")
        save_json(QUEUE_PATH, queue_data)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--until", choices=STAGES, default="approve")
    parser.add_argument("--tick", action="store_true", help="production mode: generate due leagues, approve, publish")
    args = parser.parse_args()
    if args.tick:
        run_tick()
    else:
        run(until=args.until)
