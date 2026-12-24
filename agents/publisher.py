"""Publishes approved items to Instagram once their slot time has passed.

Uses Unified Login (host graph.facebook.com), not the older "Instagram API
with Instagram Login" (graph.instagram.com) the original handover doc
assumed -- Meta deprecated Instagram Login for new apps in late Oct 2026,
and this app was created after that cutoff. The rest of the Graph API
surface (media/media_publish/content_publishing_limit/insights) is the
same either way.

Usage:
  python -m agents.publisher
"""

from __future__ import annotations

import time

import requests

from agents import approver
from agents.common import (
    DATA_DIR,
    DRY_RUN,
    get_logger,
    load_json,
    now_sydney,
    require_env,
    save_json,
)

log = get_logger("publisher")

QUEUE_PATH = DATA_DIR / "queue.json"
POSTED_PATH = DATA_DIR / "posted.json"

# Check https://developers.facebook.com/docs/graph-api/changelog for the
# current version before bumping -- pinned here, 14 Dec 2026.
GRAPH_API_VERSION = "v27.0"
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_API_VERSION}"

# Visuals are templated graphics, not AI-generated imagery -- Blake can flip
# this if that ever changes.
IS_AI_GENERATED = False

MAX_RETRIES = 2
VIDEO_POLL_SECONDS = 10
VIDEO_POLL_TIMEOUT_SECONDS = 5 * 60
PUBLISHING_LIMIT_HEADROOM = 5  # abort if fewer than this many posts remain in the rolling quota


def _access_token() -> str:
    return require_env("IG_ACCESS_TOKEN")


def _ig_user_id() -> str:
    return require_env("IG_USER_ID")


def _api(method: str, path: str, **params) -> dict:
    url = f"{GRAPH_BASE}/{path}"
    params = {**params, "access_token": _access_token()}
    last_error = None
    for attempt in range(MAX_RETRIES + 1):
        resp = requests.request(
            method, url, params=params if method == "GET" else None,
            data=None if method == "GET" else params, timeout=30,
        )
        data = resp.json()
        if resp.ok and "error" not in data:
            return data
        last_error = data.get("error", data)
        if attempt < MAX_RETRIES:
            log.warning("Graph API error on %s %s (attempt %d/%d): %s", method, path, attempt + 1, MAX_RETRIES + 1, last_error)
            time.sleep(3)
    raise RuntimeError(f"Graph API error on {method} {path}: {last_error}")


def _notify(text: str) -> None:
    try:
        approver._call("sendMessage", chat_id=approver._chat_id(), text=text)
    except Exception as e:
        log.error("Could not send Telegram notification: %s", e)


def _post_time_has_passed(post_time: str) -> bool:
    """post_time is "HH:MM" Sydney time, set by agents/digest.py per league."""
    hour, minute = (int(p) for p in post_time.split(":"))
    now = now_sydney()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    return now >= target


def _check_publishing_limit() -> bool:
    """Returns True if there's headroom to publish, False if we should abort."""
    try:
        result = _api("GET", f"{_ig_user_id()}/content_publishing_limit")
        data = (result.get("data") or [{}])[0]
        quota_usage = data.get("quota_usage", 0)
        config = data.get("config", {})
        quota_total = config.get("quota_total", 50)
        remaining = quota_total - quota_usage
        if remaining < PUBLISHING_LIMIT_HEADROOM:
            log.warning("Only %d publishes left in the rolling window (of %d) -- aborting", remaining, quota_total)
            return False
        return True
    except Exception as e:
        log.warning("Could not check content_publishing_limit (%s); proceeding anyway", e)
        return True


def _publish_carousel(post: dict) -> str:
    media = post["media"]
    child_ids = []
    for slide_url in media["slides"]:
        child = _api(
            "POST", f"{_ig_user_id()}/media",
            image_url=slide_url, is_carousel_item="true",
            is_ai_generated="true" if IS_AI_GENERATED else "false",
        )
        child_ids.append(child["id"])

    container = _api(
        "POST", f"{_ig_user_id()}/media",
        media_type="CAROUSEL", children=",".join(child_ids), caption=post["caption"],
    )
    result = _api("POST", f"{_ig_user_id()}/media_publish", creation_id=container["id"])
    return result["id"]


def _wait_for_video_ready(container_id: str) -> None:
    deadline = time.time() + VIDEO_POLL_TIMEOUT_SECONDS
    while time.time() < deadline:
        status = _api("GET", container_id, fields="status_code")
        code = status.get("status_code")
        if code == "FINISHED":
            return
        if code in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Reel container {container_id} failed with status {code}")
        time.sleep(VIDEO_POLL_SECONDS)
    raise RuntimeError(f"Reel container {container_id} did not finish within {VIDEO_POLL_TIMEOUT_SECONDS}s")


def _publish_reel(post: dict) -> str:
    media = post["media"]
    container = _api(
        "POST", f"{_ig_user_id()}/media",
        media_type="REELS", video_url=media["video"], cover_url=media["cover"],
        caption=post["caption"], share_to_feed="true",
        is_ai_generated="true" if IS_AI_GENERATED else "false",
    )
    _wait_for_video_ready(container["id"])
    result = _api("POST", f"{_ig_user_id()}/media_publish", creation_id=container["id"])
    return result["id"]


def publish_item(slot: str, post: dict) -> None:
    item_id = post["item_id"]

    if DRY_RUN:
        log.info("[DRY_RUN] Would publish %s (%s, %s)", item_id, slot, post["format"])
        return

    try:
        if post["format"] == "carousel":
            media_id = _publish_carousel(post)
        else:
            media_id = _publish_reel(post)
    except Exception as e:
        log.error("Failed to publish %s: %s", item_id, e)
        _notify(f"❌ Failed to publish {item_id} ({slot}):\n{e}")
        return

    posted = load_json(POSTED_PATH, [])
    posted.append({
        "item_id": item_id,
        "topic": post.get("headline", ""),
        "league": post.get("league", ""),
        "format": post.get("format", "carousel"),
        "ig_media_id": media_id,
        "posted_at": now_sydney().isoformat(),
    })
    save_json(POSTED_PATH, posted)

    permalink_text = ""
    try:
        permalink = _api("GET", media_id, fields="permalink").get("permalink")
        if permalink:
            permalink_text = f"\n{permalink}"
    except Exception as e:
        log.warning("Could not fetch permalink for %s: %s", media_id, e)

    _notify(f"✅ Posted {slot}: {post.get('headline', item_id)}{permalink_text}")
    log.info("Published %s -> ig_media_id=%s", item_id, media_id)


def run() -> None:
    queue_data = load_json(QUEUE_PATH, None)
    if not queue_data:
        log.info("No queue.json found; nothing to publish")
        return

    from agents.common import today_str

    if queue_data.get("date") != today_str():
        # A never-approved item from a previous day shouldn't get published
        # late once daily.yml's next run would have made it stale anyway
        # (e.g. "yesterday's scores" posted a day late).
        log.info("queue.json is from %s, not today -- nothing to publish", queue_data.get("date"))
        return

    posts = queue_data.get("posts", {})
    posted_ids = {p["item_id"] for p in load_json(POSTED_PATH, [])}

    due = [
        (slot, post) for slot, post in posts.items()
        if post.get("status") == "approved"
        and post["item_id"] not in posted_ids
        and _post_time_has_passed(post.get("post_time", "00:00"))
    ]
    if not due:
        log.info("Nothing due for publishing right now")
        return

    if not DRY_RUN and not _check_publishing_limit():
        _notify("⚠️ Instagram publishing limit nearly reached -- skipping this run, check your content_publishing_limit")
        return

    for slot, post in due:
        publish_item(slot, post)


if __name__ == "__main__":
    run()
