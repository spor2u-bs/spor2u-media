"""Nightly Instagram Insights collection (M7 / Phase G): per-post engagement
into data/metrics.csv, daily follower count into data/followers.csv, and a
Monday Telegram report summarising the week's best/worst posts with three
data-derived suggestions.

Needs the `instagram_manage_insights` permission on IG_ACCESS_TOKEN --
confirmed NOT currently granted (25 Dec 2026: both a media-level and an
account-level insights call returned a (#10) "Application does not have
permission for this action" error from the Graph API, while ordinary
publish/media-field calls on the same token worked fine). Every insights
call below is wrapped so a failure is logged once and skipped, not a
crash -- this module is ready to go the moment that permission is added to
the Meta app; until then it writes nothing and the weekly report says so
plainly rather than sending fake numbers.

Usage:
  python -m agents.analyst --nightly         # refresh metrics + followers
  python -m agents.analyst --weekly-report   # send the Telegram report now
"""

from __future__ import annotations

import argparse
import csv
from datetime import date, datetime, timedelta

from agents import publisher
from agents.common import DATA_DIR, get_logger, load_json, now_sydney

log = get_logger("analyst")

METRICS_PATH = DATA_DIR / "metrics.csv"
FOLLOWERS_PATH = DATA_DIR / "followers.csv"
POSTED_PATH = DATA_DIR / "posted.json"

METRICS_FIELDS = ["date", "item_id", "league", "format", "ig_media_id", "reach", "saves", "shares", "comments", "likes", "views"]
FOLLOWERS_FIELDS = ["date", "followers"]

# Only refresh posts from the last N days each night -- insights settle
# down well within this window, and re-querying months-old posts forever
# would just burn API calls for numbers that aren't moving anymore.
METRICS_LOOKBACK_DAYS = 14

# Unified Graph API metric set for feed media (image/carousel), per Meta's
# Graph API changelog as of this app's pinned v27.0 -- "impressions"/
# "engagement" were deprecated mid-2023 and are no longer queryable.
# "views" (video plays) only exists for reels.
FEED_METRICS = "reach,saved,likes,comments,shares"
REEL_METRICS = FEED_METRICS + ",views"


def _insights_api(media_id: str, metrics: str) -> dict | None:
    try:
        result = publisher._api("GET", f"{media_id}/insights", metric=metrics)
    except Exception as e:
        log.warning("Could not fetch insights for %s (%s) -- likely missing the instagram_manage_insights permission", media_id, e)
        return None
    return {row["name"]: (row.get("values") or [{}])[0].get("value", 0) for row in result.get("data", [])}


def fetch_insights_for_post(ig_media_id: str, fmt: str) -> dict | None:
    metrics = REEL_METRICS if fmt == "reel" else FEED_METRICS
    return _insights_api(ig_media_id, metrics)


def fetch_follower_count() -> int | None:
    try:
        result = publisher._api("GET", publisher._ig_user_id(), fields="followers_count")
    except Exception as e:
        log.warning("Could not fetch follower count (%s)", e)
        return None
    return result.get("followers_count")


def _append_csv(path, fieldnames: list[str], row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    is_new = not path.exists()
    with open(path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        if is_new:
            writer.writeheader()
        writer.writerow(row)


def collect_nightly_metrics() -> int:
    """Refreshes insights for every post from the last METRICS_LOOKBACK_DAYS
    days, appending one row per post per night -- metrics.csv is a time
    series per post (not a single snapshot), so the weekly report can
    compare a post's trajectory, not just one point-in-time number.
    Returns how many post rows were written (0 while the permission above
    is missing)."""
    posted = load_json(POSTED_PATH, [])
    cutoff = now_sydney() - timedelta(days=METRICS_LOOKBACK_DAYS)
    today = now_sydney().date().isoformat()

    written = 0
    for p in posted:
        try:
            posted_dt = datetime.fromisoformat(p["posted_at"])
        except (KeyError, ValueError):
            continue
        if posted_dt < cutoff:
            continue

        insights = fetch_insights_for_post(p["ig_media_id"], p.get("format", "carousel"))
        if insights is None:
            continue

        row = {
            "date": today, "item_id": p["item_id"], "league": p.get("league", ""),
            "format": p.get("format", "carousel"), "ig_media_id": p["ig_media_id"],
            "reach": insights.get("reach", 0), "saves": insights.get("saved", 0),
            "shares": insights.get("shares", 0), "comments": insights.get("comments", 0),
            "likes": insights.get("likes", 0), "views": insights.get("views", 0),
        }
        _append_csv(METRICS_PATH, METRICS_FIELDS, row)
        written += 1

    followers = fetch_follower_count()
    if followers is not None:
        _append_csv(FOLLOWERS_PATH, FOLLOWERS_FIELDS, {"date": today, "followers": followers})

    log.info("Nightly metrics: %d post row(s) written, followers=%s", written, followers)
    return written


def _read_csv_rows(path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return list(csv.DictReader(f))


def _engagement_score(row: dict) -> int:
    """A single comparable number for ranking "best/worst" -- total
    interactions (likes+comments+saves+shares), the same rollup Meta's own
    `total_interactions` metric represents, summed manually here since
    rows are per-post snapshots, not that specific metric."""
    return sum(int(row.get(k) or 0) for k in ("likes", "comments", "saves", "shares"))


def _latest_row_per_item(rows: list[dict]) -> list[dict]:
    """rows are append-ordered (oldest first); keep each item_id's most
    recent snapshot as the fairest single number to compare it by."""
    latest: dict[str, dict] = {}
    for r in rows:
        latest[r["item_id"]] = r
    return list(latest.values())


def _suggest_three(latest_rows: list[dict]) -> list[str]:
    suggestions = []

    by_league: dict[str, list[int]] = {}
    for r in latest_rows:
        by_league.setdefault(r["league"], []).append(_engagement_score(r))
    if len(by_league) > 1:
        avg = {league: sum(scores) / len(scores) for league, scores in by_league.items()}
        best_league = max(avg, key=avg.get)
        suggestions.append(f"{best_league} posts averaged the most engagement this week ({avg[best_league]:.1f}/post) -- consider leaning into {best_league} content.")

    by_format: dict[str, list[int]] = {}
    for r in latest_rows:
        by_format.setdefault(r["format"], []).append(_engagement_score(r))
    if len(by_format) > 1:
        avg = {fmt: sum(scores) / len(scores) for fmt, scores in by_format.items()}
        best_format = max(avg, key=avg.get)
        suggestions.append(f"{best_format.title()} posts outperformed other formats this week ({avg[best_format]:.1f} avg interactions) -- worth posting more of that format.")

    followers_rows = _read_csv_rows(FOLLOWERS_PATH)
    week_ago = now_sydney().date() - timedelta(days=7)
    this_week = [r for r in followers_rows if r.get("date") and date.fromisoformat(r["date"]) >= week_ago]
    if len(this_week) >= 2:
        growth = int(this_week[-1]["followers"]) - int(this_week[0]["followers"])
        start, end = this_week[0]["followers"], this_week[-1]["followers"]
        if growth > 0:
            suggestions.append(f"Followers grew by {growth} this week ({start} → {end}).")
        elif growth < 0:
            suggestions.append(f"Followers dropped by {abs(growth)} this week ({start} → {end}) -- worth a look at what changed.")
        else:
            suggestions.append(f"Followers were flat this week at {end}.")

    while len(suggestions) < 3:
        suggestions.append("Not enough data yet to compare further -- check back once more posts have accumulated insights.")
    return suggestions[:3]


def build_weekly_report() -> str:
    rows = _read_csv_rows(METRICS_PATH)
    week_ago = now_sydney().date() - timedelta(days=7)
    recent = [r for r in rows if r.get("date") and date.fromisoformat(r["date"]) >= week_ago]

    if not recent:
        reason = (
            "Instagram Insights permission still isn't granted on IG_ACCESS_TOKEN "
            "(add instagram_manage_insights in the Meta app) -- nothing to report yet."
            if not rows else "No posts with insights in the last 7 days."
        )
        return f"\U0001F4CA Weekly Spor2u report\n{reason}"

    latest = _latest_row_per_item(recent)
    ranked = sorted(latest, key=_engagement_score, reverse=True)
    best = ranked[0]

    def describe(r: dict) -> str:
        return f"{r['item_id']} ({r['league']}, {r['format']}): {_engagement_score(r)} interactions, {r.get('reach', 0)} reach"

    lines = [
        "\U0001F4CA Weekly Spor2u report",
        f"Best post: {describe(best)}",
    ]
    if len(ranked) > 1:
        lines.append(f"Worst post: {describe(ranked[-1])}")
    lines.append("")
    lines.append("Suggestions:")
    lines.extend(f"- {s}" for s in _suggest_three(latest))
    return "\n".join(lines)


def send_weekly_report() -> None:
    publisher._notify(build_weekly_report())


def run_nightly() -> None:
    collect_nightly_metrics()
    if now_sydney().weekday() == 0:  # Monday
        send_weekly_report()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--nightly", action="store_true")
    parser.add_argument("--weekly-report", action="store_true")
    args = parser.parse_args()
    if args.weekly_report:
        send_weekly_report()
    else:
        run_nightly()
