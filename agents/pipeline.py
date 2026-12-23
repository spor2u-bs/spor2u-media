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

from agents import approver, designer, digest, publisher
from agents.common import DATA_DIR, get_logger, load_json, save_json, today_str

log = get_logger("pipeline")

QUEUE_PATH = DATA_DIR / "queue.json"

STAGES = ["write", "design", "approve"]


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


def _generate_one(league: str, date: str) -> dict | None:
    """Generate, render, and send a single league's post. Returns the post
    on success, None on failure (logged + Telegram-notified). Isolating
    this per league means one failure (e.g. a Gemini outage) can't abort
    the whole tick and block approvals/publishing for every other league
    until the next scheduled window, hours later -- confirmed as the exact
    cause of a missed NBA post on 22 Dec 2026, where a single Gemini 503
    while generating NBA crashed run_tick() before approver.read_updates(),
    process_redos(), or publisher.run() ever got a chance to execute, and
    the date rolled over before the next successful tick."""
    try:
        posts = digest.assemble_for_leagues([league])
    except Exception as e:
        log.error("Failed to assemble %s: %s", league, e)
        _notify_failure(league, e)
        return None
    post = posts.get(league)
    if not post:
        return None
    try:
        _design({league: post}, date)
        approver.send_all_for_approval({league: post})
    except Exception as e:
        log.error("Failed to design/send %s: %s", league, e)
        _notify_failure(league, e)
        return None
    return post


def _notify_failure(league: str, e: Exception) -> None:
    _notify_error(f"⚠️ Failed to generate today's {league} post: {e}\nWill retry next tick.")


def _notify_error(text: str) -> None:
    """Best-effort Telegram alert for any pipeline failure -- so a problem
    surfaces within 20 minutes on your phone instead of being discovered
    hours later by noticing a post never arrived."""
    try:
        publisher._notify(text)
    except Exception:
        log.error("Could not send failure notification (original text: %s)", text)


def run_tick() -> None:
    try:
        _run_tick_body()
    except Exception as e:
        log.error("run_tick crashed: %s", e)
        _notify_error(f"🔥 Pipeline crashed this tick: {e}\nCheck GitHub Actions logs.")
        raise  # still fail the GitHub Actions run so it's visible there too


def _run_tick_body() -> None:
    date = today_str()
    queue_data = load_json(QUEUE_PATH, None)
    if not queue_data or queue_data.get("date") != date:
        queue_data = {"date": date, "posts": {}, "generated": []}

    generated = set(queue_data.get("generated", []))
    due = digest.due_leagues_to_generate(generated)

    if due:
        log.info("Generating today's post for: %s", due)
        posts = queue_data.setdefault("posts", {})
        for league in due:
            post = _generate_one(league, date)
            if post:
                posts[league] = post
                generated.add(league)
        queue_data["generated"] = sorted(generated)
        save_json(QUEUE_PATH, queue_data)
    else:
        log.info("No leagues due for generation right now")

    try:
        approver.read_updates()
        approver.process_redos()
    except Exception as e:
        log.error("Approval processing failed: %s", e)
        _notify_error(f"⚠️ Approval processing failed this tick: {e}\nWill retry next tick.")

    try:
        publisher.run()
    except Exception as e:
        log.error("Publishing failed: %s", e)
        _notify_error(f"⚠️ Publishing failed this tick: {e}\nWill retry next tick.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--until", choices=STAGES, default="approve")
    parser.add_argument("--tick", action="store_true", help="production mode: generate due leagues, approve, publish")
    args = parser.parse_args()
    if args.tick:
        run_tick()
    else:
        run(until=args.until)
