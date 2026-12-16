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


def run_tick() -> None:
    date = today_str()
    queue_data = load_json(QUEUE_PATH, None)
    if not queue_data or queue_data.get("date") != date:
        queue_data = {"date": date, "posts": {}, "generated": []}

    generated = set(queue_data.get("generated", []))
    due = digest.due_leagues_to_generate(generated)

    if due:
        log.info("Generating today's post for: %s", due)
        new_posts = digest.assemble_for_leagues(due)
        _design(new_posts, date)
        approver.send_all_for_approval(new_posts)

        queue_data.setdefault("posts", {}).update(new_posts)
        for league in due:
            generated.add(league)
        queue_data["generated"] = sorted(generated)
        save_json(QUEUE_PATH, queue_data)
    else:
        log.info("No leagues due for generation right now")

    approver.read_updates()
    approver.process_redos()
    publisher.run()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--until", choices=STAGES, default="approve")
    parser.add_argument("--tick", action="store_true", help="production mode: generate due leagues, approve, publish")
    args = parser.parse_args()
    if args.tick:
        run_tick()
    else:
        run(until=args.until)
