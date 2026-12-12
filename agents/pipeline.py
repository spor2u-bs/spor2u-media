"""Morning run: scout -> researcher -> writer -> designer -> approver.

Usage: python -m agents.pipeline [--until scout|research|write|design|approve]
"""

from __future__ import annotations

import argparse
import json

from agents import designer, researcher, scout, writer
from agents.common import DATA_DIR, get_logger, load_json, save_json, today_str

log = get_logger("pipeline")

QUEUE_PATH = DATA_DIR / "queue.json"

STAGES = ["scout", "research", "write", "design", "approve"]
# Phase D (approver) lands in a later checkpoint.
NOT_YET_BUILT = {"approve"}


def run(until: str = "approve") -> None:
    if until not in STAGES:
        raise ValueError(f"--until must be one of {STAGES}")

    candidates = scout.run()
    print(f"\n=== Scout: {len(candidates)} candidates ===")
    for c in candidates:
        print(f"[{c['league']}] score={c['score']} slot={c['slot']} {c['headline']}")

    if until == "scout":
        return

    researched = researcher.research_top_candidates(candidates, top_n=5)
    researched_by_id = {r["id"]: r for r in researched}
    for c in candidates:
        r = researched_by_id.get(c["id"])
        if r:
            c["fact_sheet"] = r["fact_sheet"]
            c["status"] = "researched"

    queue_data = load_json(QUEUE_PATH, {"date": today_str(), "items": candidates})
    queue_data["items"] = candidates
    save_json(QUEUE_PATH, queue_data)

    print(f"\n=== Researcher: {len(researched)} fact sheets ===")
    for r in researched:
        print(f"\n[{r['league']}] {r['headline']}")
        print(json.dumps(r["fact_sheet"], indent=2))

    if until == "research":
        return

    drafts = writer.select_and_write(researched)
    print(f"\n=== Writer: {len(drafts)}/3 slots filled ===")
    for slot, post in drafts.items():
        print(f"\n--- {slot}: [{post['league']}] {post['headline']} ({post['format']}) ---")
        print(json.dumps(post, indent=2))

    if until == "write":
        return

    from playwright.sync_api import sync_playwright

    live_comps = designer.load_live_comps()
    date = today_str()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        print(f"\n=== Designer: rendering {len(drafts)} items ===")
        for slot, post in drafts.items():
            media_urls = designer.render_item(post, date, page, live_comps)
            print(f"\n--- {slot}: [{post['league']}] {post['headline']} ---")
            print(json.dumps(media_urls, indent=2))
        browser.close()

    if until == "design":
        return

    raise NotImplementedError(
        f"Phase for '--until {until}' isn't built yet (coming in a later checkpoint)."
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--until", choices=STAGES, default="approve")
    args = parser.parse_args()
    run(until=args.until)
