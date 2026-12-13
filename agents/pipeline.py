"""Morning run: digest (data + writer) -> designer -> approver.

Usage: python -m agents.pipeline [--until write|design|approve]
"""

from __future__ import annotations

import argparse
import json

from agents import approver, designer, digest
from agents.common import DATA_DIR, get_logger, load_json, save_json, today_str

log = get_logger("pipeline")

QUEUE_PATH = DATA_DIR / "queue.json"

STAGES = ["write", "design", "approve"]


def run(until: str = "approve") -> None:
    if until not in STAGES:
        raise ValueError(f"--until must be one of {STAGES}")

    date = today_str()
    drafts = digest.assemble_today()
    print(f"\n=== Digest: {len(drafts)}/3 slots filled ===")
    for slot, post in drafts.items():
        print(f"\n--- {slot}: [{post['league']}] {post['headline']} ({post['format']}) ---")
        print(json.dumps(post, indent=2))

    queue_data = load_json(QUEUE_PATH, {"date": date})
    queue_data["date"] = date
    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)

    if until == "write":
        return

    from playwright.sync_api import sync_playwright

    live_comps = designer.load_live_comps()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        print(f"\n=== Designer: rendering {len(drafts)} items ===")
        for slot, post in drafts.items():
            media = designer.render_item(post, date, page, live_comps)
            post["media"] = media
            post["status"] = "designed"
            print(f"\n--- {slot}: [{post['league']}] {post['headline']} ---")
            print(json.dumps(media, indent=2))
        browser.close()

    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)

    if until == "design":
        return

    print(f"\n=== Approver: sending {len(drafts)} items to Telegram ===")
    approver.send_all_for_approval(drafts)
    queue_data["posts"] = drafts
    save_json(QUEUE_PATH, queue_data)
    print("Sent. Run `python -m agents.approver --read` (or wait for tick.yml) to pick up button taps.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--until", choices=STAGES, default="approve")
    args = parser.parse_args()
    run(until=args.until)
