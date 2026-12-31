"""Sends previews to Telegram, reads button taps, updates queue.json.

Usage:
  python -m agents.approver --read   # process callback taps + redo notes
"""

from __future__ import annotations

import argparse
import json
import time
from datetime import date

import requests

from agents import designer, writer
from agents.common import (
    DATA_DIR,
    get_logger,
    load_json,
    now_sydney,
    require_env,
    save_json,
)

log = get_logger("approver")

QUEUE_PATH = DATA_DIR / "queue.json"
OFFSET_PATH = DATA_DIR / "tg_offset.json"
TAP_LOG_PATH = DATA_DIR / "telegram_taps.jsonl"
RECENT_EXPIRED_PATH = DATA_DIR / "recent_expired.json"

ACTION_TO_STATUS = {"approve": "approved", "redo": "redo_requested", "drop": "dropped"}


def _token() -> str:
    return require_env("TELEGRAM_BOT_TOKEN")


def _chat_id() -> str:
    return require_env("TELEGRAM_CHAT_ID")


TELEGRAM_MAX_RETRIES = 2
# A media-group upload (multiple carousel slides) from a GitHub Actions
# runner can legitimately take a while -- 30s was observed to time out
# sending an 8-slide carousel (27 Dec 2026: "Connection aborted... write
# operation timed out"), silently losing that day's post with no retry and
# no notification, since this had no retry logic at all.
TELEGRAM_TIMEOUT = 60


def _call(method: str, files=None, **params):
    url = f"https://api.telegram.org/bot{_token()}/{method}"
    last_error = None
    for attempt in range(TELEGRAM_MAX_RETRIES + 1):
        if attempt > 0 and files:
            for f in files.values():
                f.seek(0)
        try:
            resp = requests.post(url, data=params, files=files, timeout=TELEGRAM_TIMEOUT)
        except requests.RequestException as e:
            last_error = e
            if attempt < TELEGRAM_MAX_RETRIES:
                log.warning("Telegram network error on %s (attempt %d/%d): %s", method, attempt + 1, TELEGRAM_MAX_RETRIES + 1, e)
                time.sleep(3)
                continue
            raise
        break
    # requests.raise_for_status()'s HTTPError includes the full request URL,
    # which would leak the bot token into logs -- read the JSON body (which
    # Telegram returns even on 4xx, with a human-readable "description")
    # instead of letting that exception surface.
    try:
        data = resp.json()
    except ValueError:
        resp.raise_for_status()
        raise
    if not data.get("ok"):
        raise RuntimeError(f"Telegram API error on {method} ({resp.status_code}): {data.get('description')}")
    return data["result"]


def _approval_keyboard(item_id: str) -> str:
    return json.dumps(
        {
            "inline_keyboard": [
                [
                    {"text": "✅ Approve", "callback_data": f"approve:{item_id}"},
                    {"text": "🔁 Redo", "callback_data": f"redo:{item_id}"},
                    {"text": "❌ Drop", "callback_data": f"drop:{item_id}"},
                ]
            ]
        }
    )


#  Telegram's sendMediaGroup caps albums at 10 items (confirmed 22 Dec
# 2026, after a 12-slide NBA post failed with "too many messages to send
# as an album") -- separate from and much tighter than Instagram's own
# 20-item carousel limit. Chunking here only affects the Telegram preview;
# publisher.py builds the real Instagram carousel independently.
TELEGRAM_MEDIA_GROUP_MAX = 10


def send_for_approval(slot: str, post: dict) -> None:
    item_id = post["item_id"]
    media = post["media"]
    message_ids = []

    if post["format"] == "carousel":
        slide_paths = media["slide_paths"]
        for chunk_start in range(0, len(slide_paths), TELEGRAM_MEDIA_GROUP_MAX):
            chunk = slide_paths[chunk_start:chunk_start + TELEGRAM_MEDIA_GROUP_MAX]
            attach_names = [f"slide{chunk_start + i}" for i in range(len(chunk))]
            files = {name: open(path, "rb") for name, path in zip(attach_names, chunk)}
            media_group = [{"type": "photo", "media": f"attach://{name}"} for name in attach_names]
            try:
                result = _call(
                    "sendMediaGroup", chat_id=_chat_id(), media=json.dumps(media_group), files=files
                )
            finally:
                for f in files.values():
                    f.close()
            message_ids.extend(m["message_id"] for m in result)
    else:
        with open(media["video_path"], "rb") as f:
            result = _call("sendVideo", chat_id=_chat_id(), files={"video": f})
        message_ids.append(result["message_id"])

    caption_text = f"[{slot.upper()}] {post['headline']}\n\n{post['caption']}"
    control_msg = _call(
        "sendMessage",
        chat_id=_chat_id(),
        text=caption_text,
        reply_markup=_approval_keyboard(item_id),
    )
    message_ids.append(control_msg["message_id"])

    post["media"]["message_ids"] = message_ids
    post["media"]["control_message_id"] = control_msg["message_id"]
    post["status"] = "sent_for_approval"


def send_all_for_approval(posts: dict) -> list[str]:
    """Returns the slots that failed to send. Previously a failure here was
    logged and swallowed with no way for the caller to know -- confirmed
    27 Dec 2026 as the exact cause of a missed EPL post: a Telegram upload
    timeout left it stuck at status="designed" forever, silently, with
    nothing ever reaching Telegram and no retry, since the pipeline still
    treated generation as having succeeded."""
    failed = []
    for slot, post in posts.items():
        try:
            send_for_approval(slot, post)
            log.info("Sent %s (%s) for approval", post["item_id"], slot)
        except Exception as e:
            log.error("Failed to send %s for approval: %s", post.get("item_id"), e)
            failed.append(slot)
    return failed


def _find_post_by_item_id(posts: dict, item_id: str):
    for slot, post in posts.items():
        if post.get("item_id") == item_id:
            return slot, post
    return None, None


def _find_post_by_message_id(posts: dict, message_id: int):
    for slot, post in posts.items():
        mids = post.get("media", {}).get("message_ids", [])
        if message_id in mids:
            return slot, post
    return None, None


def _find_in_recent_expired(item_id: str):
    """A post that expired across a date rollover (see
    agents.pipeline._archive_orphaned_posts) but whose approve/drop tap
    still arrives within RECENT_EXPIRED_RETENTION_DAYS -- returns
    (expired_date, slot, post) or (None, None, None)."""
    archive = load_json(RECENT_EXPIRED_PATH, {})
    for expired_date, posts in archive.items():
        for slot, post in posts.items():
            if post.get("item_id") == item_id:
                return expired_date, slot, post
    return None, None, None


def _remove_from_recent_expired(expired_date: str, slot: str) -> None:
    archive = load_json(RECENT_EXPIRED_PATH, {})
    if expired_date in archive and slot in archive[expired_date]:
        del archive[expired_date][slot]
        if not archive[expired_date]:
            del archive[expired_date]
        save_json(RECENT_EXPIRED_PATH, archive)


def _parse_date(s: str | None):
    return date.fromisoformat(s) if s else None


def _redo_preseason_team_preview(source, item_id, pick, note):
    return writer.write_preseason_post(
        source["league"], "team_preview", item_id,
        team=source["team"], row=source["last_season_row"],
        last_year=source["last_year"], new_year=source["new_year"],
        round1_date=_parse_date(source.get("round1_date")),
    )


def _redo_preseason_top8(source, item_id, pick, note):
    return writer.write_preseason_post(
        source["league"], "top8", item_id,
        ladder=source["last_season_ladder"], last_year=source["last_year"],
        round1_date=_parse_date(source.get("round1_date")),
    )


def _redo_preseason_countdown(source, item_id, pick, note):
    fixtures = [
        {**f, "date": _parse_date(f.get("date"))} for f in source["round1_fixtures"]
    ]
    return writer.write_preseason_post(
        source["league"], "countdown", item_id,
        fixtures=fixtures, round1_date=_parse_date(source.get("round1_date")),
        new_year=source["new_year"],
    )


def _redo_preseason_countdown_reel(source, item_id, pick, note):
    fixtures = [
        {**f, "date": _parse_date(f.get("date"))} for f in source["round1_fixtures"]
    ]
    return writer.write_preseason_post(
        source["league"], "countdown_reel", item_id,
        fixtures=fixtures, round1_date=_parse_date(source.get("round1_date")),
        new_year=source["new_year"],
    )


def _redo_overnight_reel(source, item_id, pick, note):
    fake_digest_post = {
        "league": source["league"],
        "slides": source["digest_slides"],
        "caption": source["digest_caption"],
        "source": source["digest_source"],
        "has_real_pick": source.get("has_real_pick", True),
    }
    return writer.write_overnight_reel(fake_digest_post, item_id)


# Pre-season posts (M5) have no Gemini call -- every fact is a ladder row or
# fixture list, nothing for a redo note to adjust -- so a redo here just
# regenerates the same deterministic content from the frozen source
# snapshot (useful if the original render/send step itself failed).
_REDO_DISPATCH = {
    "league_digest": lambda source, item_id, pick, note: writer.write_league_digest(
        source["league"], source["scoreboard"], source["leaders"], source["news"], source["extra"],
        item_id, pick,
        assist_leaders=source.get("assist_leaders"), clean_sheets=source.get("clean_sheets"),
        win_streaks=source.get("win_streaks"), redo_note=note,
    ),
    "preseason_team_preview": _redo_preseason_team_preview,
    "preseason_top8": _redo_preseason_top8,
    "preseason_countdown": _redo_preseason_countdown,
    "countdown_reel": _redo_preseason_countdown_reel,
    "overnight_reel": _redo_overnight_reel,
}


def _rebuild_and_resend(slot: str, post: dict, live_comps: dict, page):
    """Redo: re-run writer -> editor -> designer for this item with Blake's
    note (re-using the same data snapshot, not a fresh fetch), then resend."""
    content_type = post.get("content_type")
    build_fn = _REDO_DISPATCH.get(content_type)
    if not build_fn:
        log.error("Unknown content_type %r for redo of %s", content_type, post["item_id"])
        return None

    redo_note = post.get("redo_note", "")
    new_post = build_fn(post["source"], post["item_id"], post.get("has_real_pick", False), redo_note)
    if not new_post:
        log.error("Redo produced no post for %s; leaving as-is", post["item_id"])
        return None

    new_post["slot"] = slot
    if "headline" not in new_post or not new_post["headline"]:
        new_post["headline"] = post["headline"]

    from agents.common import today_str

    media = designer.render_item(new_post, today_str(), page, live_comps)
    new_post["media"] = media
    send_for_approval(slot, new_post)
    return new_post


def process_redos() -> None:
    queue_data = load_json(QUEUE_PATH, None)
    if not queue_data:
        return
    posts = queue_data.get("posts", {})

    pending = [(slot, post) for slot, post in posts.items() if post.get("status") == "redo_requested"]
    if not pending:
        return

    from playwright.sync_api import sync_playwright

    live_comps = designer.load_live_comps()
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        for slot, post in pending:
            new_post = _rebuild_and_resend(slot, post, live_comps, page)
            if new_post:
                posts[slot] = new_post
        browser.close()

    queue_data["posts"] = posts
    save_json(QUEUE_PATH, queue_data)


def _log_tap(entry: dict) -> None:
    """Append-only record of every Telegram update seen, matched or not --
    so a recurring double-tap/no-toast issue (observed repeatedly this
    week) can be diagnosed later. Telegram's own getUpdates can't be used
    for this retroactively: once the offset advances past an update, it's
    gone from their side for good."""
    entry = {"logged_at": now_sydney().isoformat(), **entry}
    with open(TAP_LOG_PATH, "a") as f:
        f.write(json.dumps(entry) + "\n")


def read_updates() -> None:
    chat_id = str(_chat_id())
    offset_data = load_json(OFFSET_PATH, {"offset": 0})
    offset = offset_data.get("offset", 0)

    updates = _call("getUpdates", offset=offset, timeout=0)

    queue_data = load_json(QUEUE_PATH, None)
    posts = queue_data.get("posts", {}) if queue_data else {}
    changed = False

    for update in updates:
        offset = max(offset, update["update_id"] + 1)

        if "callback_query" in update:
            cq = update["callback_query"]
            if str(cq["message"]["chat"]["id"]) != chat_id:
                log.warning("Ignoring callback from untrusted chat %s", cq["message"]["chat"]["id"])
                continue
            action, item_id = cq["data"].split(":", 1)
            slot, post = _find_post_by_item_id(posts, item_id)
            from_archive = False
            if post is None and action in ACTION_TO_STATUS:
                # The post expired across a date rollover between being sent
                # and this tap arriving (confirmed 1 Jan 2027: a real tap,
                # correctly formed, landing 1-2 minutes after midnight) --
                # agents.pipeline archives orphaned posts for exactly this.
                expired_date, exp_slot, exp_post = _find_in_recent_expired(item_id)
                if exp_post is not None:
                    from_archive = True
                    if action == "approve":
                        # Spliced into TODAY's posts under its own slot so
                        # publisher.run()'s normal approved+due-by-post_time
                        # check picks it up exactly like any other post --
                        # no separate publish path to keep in sync.
                        exp_post["status"] = "approved"
                        posts[f"late_{exp_slot}_{expired_date}"] = exp_post
                        changed = True
                        _remove_from_recent_expired(expired_date, exp_slot)
                    elif action == "drop":
                        _remove_from_recent_expired(expired_date, exp_slot)
                    else:
                        log.warning("Redo on an expired post (%s) isn't supported -- leaving it archived", item_id)
            matched = (post is not None or from_archive) and action in ACTION_TO_STATUS
            _log_tap({
                "type": "callback_query", "update_id": update["update_id"],
                "data": cq["data"], "action": action, "item_id": item_id, "matched": matched,
                **({"from_archive": True} if from_archive else {}),
            })
            if post and action in ACTION_TO_STATUS:
                post["status"] = ACTION_TO_STATUS[action]
                changed = True
            try:
                _call("answerCallbackQuery", callback_query_id=cq["id"], text=f"Marked {action}")
            except RuntimeError as e:
                # Telegram callback_query ids expire; the status update above
                # already landed regardless, so don't let this abort
                # processing of the remaining updates.
                log.warning("Could not answer callback %s: %s", cq["id"], e)

        elif "message" in update:
            msg = update["message"]
            if str(msg["chat"]["id"]) != chat_id:
                log.warning("Ignoring message from untrusted chat %s", msg["chat"]["id"])
                continue
            reply_to = msg.get("reply_to_message", {}).get("message_id")
            text = msg.get("text")
            _log_tap({
                "type": "message", "update_id": update["update_id"],
                "reply_to": reply_to, "has_text": bool(text),
            })
            if reply_to and text:
                slot, post = _find_post_by_message_id(posts, reply_to)
                if post:
                    post["redo_note"] = text
                    changed = True

    save_json(OFFSET_PATH, {"offset": offset})
    if changed and queue_data:
        queue_data["posts"] = posts
        save_json(QUEUE_PATH, queue_data)


def run_read() -> None:
    read_updates()
    process_redos()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--read", action="store_true")
    args = parser.parse_args()
    if args.read:
        run_read()
    else:
        parser.print_help()
