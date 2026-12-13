"""Carousel/reel copy + caption, then an editor fact-check pass.

Picks one item for each of the 3 slots (07:30 reel, 12:30 carousel,
19:30 reel-or-carousel), writes it, and runs the editor. If the editor
rejects it, retries once with its own fixed_copy; if that still fails,
drops the candidate and tries the next-best one for that slot.
"""

from __future__ import annotations

import json

from agents.common import call_gemini_json, get_logger, render_prompt

log = get_logger("writer")

SLOT_ORDER = ["am", "midday", "pm"]
# The AM slot is always the "Overnight in 60" recap reel and midday is
# always the stat-story carousel; only the PM slot's format is up to the
# candidate's own suggestion.
FORCED_FORMAT = {"am": "reel", "midday": "carousel"}


def _write_content(fact_sheet: dict, format_: str, redo_note: str = "") -> dict:
    prompt_name = "reel" if format_ == "reel" else "carousel"
    prompt = render_prompt(prompt_name, fact_sheet=json.dumps(fact_sheet), redo_note=redo_note)
    content = call_gemini_json(prompt)

    slides_or_beats = content.get("beats") if format_ == "reel" else content.get("slides")
    caption_prompt = render_prompt(
        "caption",
        slides_or_beats=json.dumps(slides_or_beats),
        fact_sheet=json.dumps(fact_sheet),
        next_fixture=fact_sheet.get("next_fixture", ""),
    )
    caption_result = call_gemini_json(caption_prompt)

    post = dict(content)
    post["caption"] = caption_result["caption"]
    post["format"] = format_
    return post


def _run_editor(post: dict, fact_sheet: dict) -> dict:
    prompt = render_prompt(
        "editor",
        post_json=json.dumps(post),
        fact_sheet=json.dumps(fact_sheet),
    )
    return call_gemini_json(prompt)


def write_and_check(candidate: dict, format_: str, redo_note: str = "") -> dict | None:
    """Write -> edit -> (one fix attempt) -> pass or give up."""
    fact_sheet = candidate["fact_sheet"]
    post = _write_content(fact_sheet, format_, redo_note=redo_note)
    verdict = _run_editor(post, fact_sheet)
    if verdict.get("pass"):
        return post

    log.warning("Editor failed %s (%s): %s", candidate["id"], format_, verdict.get("problems"))
    fixed = verdict.get("fixed_copy")
    if not fixed:
        return None

    verdict2 = _run_editor(fixed, fact_sheet)
    if verdict2.get("pass"):
        return fixed

    log.warning("Editor failed again after fix for %s: %s", candidate["id"], verdict2.get("problems"))
    return None


def select_and_write(researched: list[dict]) -> dict:
    chosen = {}
    used_ids = set()

    for slot in SLOT_ORDER:
        pool = sorted(
            (c for c in researched if c["id"] not in used_ids),
            key=lambda c: (c.get("slot") != slot, -(c.get("score", 0))),
        )
        for candidate in pool:
            format_ = FORCED_FORMAT.get(slot, candidate.get("format", "reel"))
            post = write_and_check(candidate, format_)
            if post:
                post["item_id"] = candidate["id"]
                post["league"] = candidate["league"]
                post["headline"] = candidate["headline"]
                post["slot"] = slot
                # The final beat/slide is only allowed to pose a two-option
                # "pick" when next_fixture is real (reel.md/carousel.md are
                # instructed accordingly) -- so this is a reliable signal for
                # whether the CTA button can honestly say "Make your pick"
                # without implying a prediction feature that doesn't exist.
                post["has_real_pick"] = bool(candidate["fact_sheet"].get("next_fixture"))
                chosen[slot] = post
                used_ids.add(candidate["id"])
                break
        else:
            log.error("No candidate could fill the %s slot", slot)

    return chosen
