"""Renders carousel PNG slides + reel MP4s into docs/media/<date>/<item_id>/."""

from __future__ import annotations

import subprocess
from datetime import timedelta
from pathlib import Path

import imageio_ffmpeg
from jinja2 import Environment, FileSystemLoader

from agents.common import (
    DATA_DIR,
    DOCS_MEDIA_DIR,
    MEDIA_BASE_URL,
    TEMPLATES_DIR,
    get_logger,
    load_json,
    now_sydney,
)

log = get_logger("designer")

LIVE_COMPS_PATH = DATA_DIR / "live_comps.json"
DEFAULT_LIVE_COMPS = {"NBA": True, "NRL": False, "AFL": False, "EPL": False}

CAROUSEL_SIZE = (1080, 1350)
REEL_SIZE = (1080, 1920)
BEAT_SECONDS = 2.5
CROSSFADE_SECONDS = 0.3

LEAGUE_CLASS = {"NBA": "nba", "NRL": "nrl", "AFL": "afl", "EPL": "epl"}

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()
_jinja_env = Environment(loader=FileSystemLoader(str(TEMPLATES_DIR)))


def load_live_comps() -> dict:
    return load_json(LIVE_COMPS_PATH, DEFAULT_LIVE_COMPS)


def build_utm_link(item_id: str, medium: str = "bio", screen: str = "") -> str:
    fragment = f"#/{screen}" if screen else ""
    return f"https://spor2u.app/?utm_source=instagram&utm_medium={medium}&utm_campaign={item_id}{fragment}"


def _cta_button_text(league: str, live_comps: dict, has_real_pick: bool) -> str:
    """Sport-specific, per Blake's request -- the CTA always names the
    league the post is actually about, not a generic "Spor2u" plug."""
    if not live_comps.get(league, False):
        if league == "EPL":
            # The app has a real EPL "remind me when it opens" opt-in
            # (js/eplSoon.js) -- point there instead of a bare "coming
            # soon" claim with nothing for the reader to actually do.
            return "Get notified when EPL opens on Spor2u"
        return f"{league} coming soon to Spor2u"
    if has_real_pick:
        return f"Predict {league} → link in bio"
    # Live league, but nothing here is a real predictable outcome -- don't
    # claim "Make your pick" for something Spor2u doesn't actually support.
    return f"Follow {league} on Spor2u"


def _render_html_to_image(template_name: str, context: dict, out_path: Path, size: tuple, page, image_type: str = "png") -> None:
    html = _jinja_env.get_template(template_name).render(**context)
    # Write the temp HTML inside templates/, not next to the output PNG --
    # brand.css and fonts/ are linked with paths relative to the template's
    # own location, so rendering from anywhere else silently loses all
    # styling (CSS link 404s quietly; the browser just falls back to
    # unstyled HTML rather than erroring).
    tmp_html = TEMPLATES_DIR / f".render_{out_path.stem}.html"
    tmp_html.write_text(html)
    page.set_viewport_size({"width": size[0], "height": size[1]})
    page.goto(tmp_html.resolve().as_uri())
    page.screenshot(path=str(out_path), type=image_type)
    tmp_html.unlink()


def _display_date(date_str: str) -> str:
    """'2026-12-22' -> '22 Dec' -- a subtle per-slide label making clear
    which day's stats a post covers (Blake's call, 22 Dec 2026)."""
    from datetime import datetime

    dt = datetime.strptime(date_str, "%Y-%m-%d")
    return f"{dt.day} {dt.strftime('%b')}"


def render_carousel(post: dict, out_dir: Path, page, live_comps: dict, date: str | None = None) -> list[Path]:
    slides = post["slides"]
    league = post.get("league")
    display_date = _display_date(date) if date else ""
    paths = []
    for i, slide in enumerate(slides):
        is_last = i == len(slides) - 1
        out_path = out_dir / f"slide_{i + 1}.png"
        if is_last:
            context = {
                "is_cta": True,
                "bg_variant": "on-lavender",
                "cta_headline": slide.get("title", ""),
                "cta_subtext": slide.get("body", ""),
                "cta_button_text": _cta_button_text(
                    league, live_comps, post.get("has_real_pick", False)
                ),
            }
        else:
            league = slide.get("league", post.get("league"))
            kind = slide.get("kind", "stat")
            context = {
                "is_cta": False,
                "bg_variant": "on-lavender",
                "kind": kind,
                "league": league,
                "league_class": LEAGUE_CLASS.get(league, ""),
                "slide_num": i + 1,
                "slide_total": len(slides),
                "display_date": display_date,
            }
            if kind == "list":
                context.update(
                    title=slide.get("title", ""),
                    subtitle=slide.get("subtitle", ""),
                    rows=slide.get("rows", []),
                    variant=slide.get("variant", ""),
                )
            elif kind == "upset":
                context.update(
                    winner=slide.get("winner", ""),
                    winner_rank=slide.get("winner_rank", ""),
                    loser=slide.get("loser", ""),
                    loser_rank=slide.get("loser_rank", ""),
                    score=slide.get("score", ""),
                )
            else:
                context.update(
                    title=slide.get("title", ""),
                    body=slide.get("body", ""),
                    stat=slide.get("stat", ""),
                )
        _render_html_to_image("carousel.html", context, out_path, CAROUSEL_SIZE, page)
        paths.append(out_path)
    return paths


def render_reel_frames(post: dict, out_dir: Path, page, live_comps: dict) -> tuple[list[Path], Path]:
    beats = post["beats"]
    league = post.get("league")
    frame_paths = []
    for i, beat_text in enumerate(beats):
        is_last = i == len(beats) - 1
        out_path = out_dir / f"frame_{i + 1}.png"
        if is_last:
            context = {
                "is_cta": True,
                "bg_variant": "on-gradient",
                "cta_headline": beat_text,
                "cta_subtext": post.get("story_poll", {}).get("question", ""),
                "cta_button_text": _cta_button_text(
                    league, live_comps, post.get("has_real_pick", False)
                ),
            }
        else:
            context = {"is_cta": False, "bg_variant": "on-gradient", "beat_text": beat_text}
        _render_html_to_image("reel_frame.html", context, out_path, REEL_SIZE, page)
        frame_paths.append(out_path)

    cover_path = out_dir / "cover.jpg"
    _render_html_to_image(
        "reel_frame.html",
        {"is_cta": False, "bg_variant": "on-gradient", "beat_text": post.get("cover_text", beats[0])},
        cover_path,
        REEL_SIZE,
        page,
        image_type="jpeg",
    )
    return frame_paths, cover_path


# The old 1.00->1.08 crawl was barely perceptible (confirmed 28 Dec 2026,
# "not very eye catching") -- a faster, larger range reads as real motion
# at 2.5s/beat. Alternates zoom-in/zoom-out by frame index so a multi-beat
# reel doesn't look like one repetitive crawl.
ZOOM_END = 1.18
ZOOM_RATE = 0.0030


def _zoompan_filter(input_index: int, label: str) -> str:
    d = int(BEAT_SECONDS * 30)
    w, h = REEL_SIZE
    # zoompan's x/y default to 0,0 (anchors the crop at the top-left corner)
    # unless given explicit centering expressions -- the old filter omitted
    # these, so even its subtle zoom was drifting off-center rather than
    # holding the card in frame; both are fixed here.
    center_x, center_y = "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
    if input_index % 2 == 0:
        z = f"min(zoom+{ZOOM_RATE},{ZOOM_END})"
    else:
        z = f"if(eq(on,1),{ZOOM_END},max(zoom-{ZOOM_RATE},1.0))"
    return (
        f"[{input_index}:v]zoompan=z='{z}':x='{center_x}':y='{center_y}':"
        f"d={d}:s={w}x{h}:fps=30[{label}]"
    )


def stitch_reel(frame_paths: list[Path], out_mp4_path: Path) -> None:
    n = len(frame_paths)
    cmd = [FFMPEG_EXE, "-y"]
    for p in frame_paths:
        # Deliberately no -loop/-framerate/-t here: zoompan only applies its
        # single-image zoom idiom (one input frame -> `d` output frames) when
        # it sees a genuine single-frame input. Looping the image first turns
        # it into a continuous frame stream, and zoompan then holds `d`
        # frames *per incoming frame*, compounding forever (a 4-beat reel
        # came out as 3m14s instead of ~9s before this fix).
        cmd += ["-i", str(p)]
    cmd += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=44100"]

    zoompan_parts = [_zoompan_filter(i, f"v{i}") for i in range(n)]
    xfade_parts = []
    prev_label = "v0"
    for i in range(1, n):
        offset = i * (BEAT_SECONDS - CROSSFADE_SECONDS)
        out_label = f"vx{i}" if i < n - 1 else "vout"
        xfade_parts.append(
            f"[{prev_label}][v{i}]xfade=transition=fade:duration={CROSSFADE_SECONDS}:offset={offset}[{out_label}]"
        )
        prev_label = out_label

    filter_complex = ";".join(zoompan_parts + xfade_parts)
    cmd += [
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", f"{n}:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
        str(out_mp4_path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"ffmpeg failed: {result.stderr[-4000:]}")


def render_item(post: dict, date: str, page, live_comps: dict) -> dict:
    item_id = post["item_id"]
    out_dir = DOCS_MEDIA_DIR / date / item_id
    out_dir.mkdir(parents=True, exist_ok=True)

    # Local paths let the Approver upload straight to Telegram without
    # depending on GitHub Pages' CDN having propagated yet (it's lagged by
    # several minutes before); public URLs are still what Instagram itself
    # will fetch from at publish time.
    media_urls = {}
    if post["format"] == "carousel":
        slide_paths = render_carousel(post, out_dir, page, live_comps, date=date)
        media_urls["slide_paths"] = [str(p) for p in slide_paths]
        media_urls["slides"] = [
            f"{MEDIA_BASE_URL}/{date}/{item_id}/{p.name}" for p in slide_paths
        ]
    else:
        frame_paths, cover_path = render_reel_frames(post, out_dir, page, live_comps)
        mp4_path = out_dir / "reel.mp4"
        stitch_reel(frame_paths, mp4_path)
        media_urls["video_path"] = str(mp4_path)
        media_urls["cover_path"] = str(cover_path)
        media_urls["video"] = f"{MEDIA_BASE_URL}/{date}/{item_id}/reel.mp4"
        media_urls["cover"] = f"{MEDIA_BASE_URL}/{date}/{item_id}/{cover_path.name}"

    league = post.get("league")
    screen = "epl-soon" if league == "EPL" and not live_comps.get("EPL", False) else ""
    media_urls["bio_link_url"] = build_utm_link(item_id, screen=screen)
    log.info("Rendered %s (%s) -> %s", item_id, post["format"], out_dir)
    return media_urls


def cleanup_old_media(posted_ids: set, max_age_days: int = 7, hard_cap_days: int = 30) -> None:
    if not DOCS_MEDIA_DIR.exists():
        return
    cutoff_soft = now_sydney().date() - timedelta(days=max_age_days)
    cutoff_hard = now_sydney().date() - timedelta(days=hard_cap_days)
    for date_dir in DOCS_MEDIA_DIR.iterdir():
        if not date_dir.is_dir():
            continue
        try:
            from datetime import date as _date

            folder_date = _date.fromisoformat(date_dir.name)
        except ValueError:
            continue
        for item_dir in date_dir.iterdir():
            if not item_dir.is_dir():
                continue
            was_posted = item_dir.name in posted_ids
            if (folder_date < cutoff_soft and was_posted) or folder_date < cutoff_hard:
                log.info("Cleaning up old media: %s", item_dir)
                for f in item_dir.iterdir():
                    f.unlink()
                item_dir.rmdir()
        if not any(date_dir.iterdir()):
            date_dir.rmdir()


if __name__ == "__main__":
    # M9 housekeeping: this function existed but was never wired up to run
    # anywhere (confirmed 25 Dec 2026 -- docs/media/ had no cleanup at all).
    # Called nightly from nightly.yml, after that night's publishing is done.
    posted_ids = {p["item_id"] for p in load_json(DATA_DIR / "posted.json", [])}
    cleanup_old_media(posted_ids)
