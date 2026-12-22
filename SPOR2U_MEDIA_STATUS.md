# Spor2u Media — Status Report

Prepared for a reviewing Claude session with no prior context on this project. Written from the `spor2u-media` repo's own git history, current file state, and live GitHub/API checks performed at report time (23 Dec 2026). No access to the separate Spor2u **app** repo was available while writing this — anything about the app itself is noted as unverified rather than guessed.

---

## 1. Summary

Spor2u Media is the automated, faceless Instagram account (`@spor2u_`) that drives traffic to the free Spor2u sports-prediction app, covering NBA, EPL, AFL and NRL. The original handover's "3 fixed daily slots with Scout-picked news stories" model was fully replaced (13–17 Dec 2026) with one structured stats-digest carousel per in-season league per day, generated and sent to the owner on Telegram for approval, then published to Instagram via the official Graph API once approved. The pipeline is live and `DRY_RUN=false` — 4 real posts have published to Instagram so far (2 EPL, 2 NBA), with the most recent fixes landing today (23 Dec 2026). AFL and NRL are both off-season and have not posted or been tested against real fixtures yet; NRL additionally has no free data source of any kind. Phase G (nightly Instagram-insights analyst + weekly report) has not been started.

---

## 2. Progress against the handover note

The handover (`SPOR2U_MEDIA_HANDOVER.md`) specified Phases A–G with checkpoints. The actual build deviated substantially from the handover's news-driven Scout/Researcher model (see Section 6, decision 1) — phases below are mapped to the *handover's* original intent, with a note on how each was actually realized.

| Phase / Checkpoint | Status | Date | Notes |
|---|---|---|---|
| Checkpoint 1 — secrets set, Pages serving a test file | **Done** | 12 Dec 2026 | All 9 secrets present (see Section 10). GitHub Pages later found to silently drop `docs/media/` (Jekyll); media is now served via `raw.githubusercontent.com` instead, not Pages, so Pages' role is now minimal (serves `docs/index.html` only). |
| Phase A — Scout + Researcher (dry run) | **Superseded** | — | Scout (news-ranking) was removed entirely in the stats-digest rewrite (13 Dec). Researcher survives as `agents/researcher.py`, rebuilt around structured stats rather than candidate scoring. |
| Checkpoint 2 — 8 candidates + 5 fact sheets | **N/A** | — | Candidate/fact-sheet model no longer exists; superseded by per-league structured data fetches. |
| Phase B — Writer + Editor | **Done** (rebuilt) | 13 Dec 2026, hardened 22 Dec | `agents/writer.py` + `prompts/league_digest.md`/`editor.md`/`caption.md`. The editor pass originally only checked hook/news/payoff text; a real gap (captions bypassing fact-check entirely) was found and fixed 22 Dec 2026 after a fabricated "ten-man Villa" detail reached a live post. |
| Checkpoint 3 — show 3 drafts as text | **Superseded** | — | No fixed "3 drafts"; one draft per in-season league, reviewed via Telegram, not raw text. |
| Phase C — Designer | **Done**, iterated repeatedly | 13 Dec 2026 onward | Templates built from the app's **approved redesign mockups** (not live production CSS — see `templates/brand.css` header comment, read 13 Dec 2026). Multiple rounds of visual polish since (background texture, stat-value "bubble" width consistency, per-slide date labels, negative/red styling for bad-news stats). Reel rendering code (`render_reel_frames`) exists but is unused by the current pipeline — only carousels are produced. |
| Checkpoint 4 — Blake approves the look | **Done** | 13 Dec 2026 | Approved after at least one "looks tacky" revision round. |
| Phase D — Telegram approval | **Done**, bug-fixed | 14 Dec 2026; fixed 22 Dec | Approve/Redo/Drop buttons work. A real limit was hit and fixed 22 Dec: Telegram's `sendMediaGroup` caps albums at 10 items (separate from Instagram's own 20-item limit) — carousels now chunk into ≤10-item Telegram albums. |
| Checkpoint 5 — buttons change `queue.json` status | **Done** | 14 Dec 2026 | Note: Telegram approval taps have needed a second tap on several observed occasions this week (see Section 7) — not yet root-caused. |
| Phase E — Publisher | **Done**, re-platformed | 14 Dec 2026 (Unified Login); first real publish 21 Dec 2026 | Built against **Unified Login** (`graph.facebook.com`), not the handover's assumed `graph.instagram.com` "Instagram Login" API — Meta deprecated that path for new apps before this project's Meta app was created. |
| Checkpoint 6 — one real carousel + one real reel published, Blake watching | **Partially done** | Carousel: 21 Dec 2026. Reel: **not done** | Only carousels are produced by the current content model; no reel has ever been published. If a reel format is wanted, `render_reel_frames`/`stitch_reel` exist but are untested against the current digest content and the full publish pathway. |
| Phase F — Scheduling | **Done**, one real incident | 14 Dec 2026; incident 22 Dec | `daily.yml` was retired (17 Dec) after its narrow time-gate logic was found to be the root cause of missed Telegram approvals — replaced by `tick.yml` running every 20 min, checking each league's own post time. On 22 Dec, GitHub's scheduled (cron) triggers themselves had two large unexplained gaps (~7.5h, then ~18h) spanning NBA's post time, causing a missed post that had to be manually recovered. |
| Phase G — Analyst (nightly insights, weekly report) | **Not started** | — | `data/metrics.csv` exists with a header row only, no `analyst.py` file, no `nightly.yml` workflow. Explicitly the lowest priority in the handover. |

---

## 3. What's live right now

- **Instagram account:** `@spor2u_` (note: this is the real, confirmed-live handle — the README and handover both refer to the account as "@spor2u" without the trailing underscore; the actual Instagram username has one). Public.
- **Posts published to date:** 4 real posts (see Section 5 for the full list), first one 21 Dec 2026, most recent 23 Dec 2026 08:13 Sydney time.
- **GitHub Pages:** `https://spor2u-bs.github.io/spor2u-media/` — serves only a static placeholder (`docs/index.html`, "spor2u-media Pages test OK"). Not used for serving post media any more.
- **Media CDN in actual use:** `https://raw.githubusercontent.com/spor2u-bs/spor2u-media/main/docs/media/...` — GitHub Pages was found to silently drop the entire `docs/media/` directory (a Jekyll-processing issue), so media URLs were switched to raw.githubusercontent.com, which needs no build step.
- **Repo:** `github.com/spor2u-bs/spor2u-media`, public, created 9 Dec 2026, last push 23 Dec 2026.
- **`DRY_RUN`:** `false` since 21 Dec 2026 — the pipeline publishes for real on its normal schedule, not just in dry-run/log-only mode.
- **Automation:** `tick.yml` runs every 20 minutes via GitHub Actions cron, generating due leagues' posts, processing Telegram approvals, and publishing anything approved and past its post time.

---

## 4. Architecture

**Stack:** Python 3.12, `google-genai` (Gemini), `requests`, `feedparser`, Playwright (Chromium, for HTML→PNG rendering), Jinja2, `imageio-ffmpeg`.

**Hosting / infra:**
- Code + state: this GitHub repo (`spor2u-bs/spor2u-media`), public.
- Compute: GitHub Actions (`ubuntu-latest` runners), no other server/host.
- Static media: served from the repo itself via `raw.githubusercontent.com` (see Section 3).
- No database — all state lives in JSON/CSV files committed back to the repo by the workflow itself.

**Scheduled jobs / workflows:**
- `.github/workflows/tick.yml` — the only standing workflow. Cron `*/20 * * * *` (every 20 min, UTC) plus `workflow_dispatch` for manual runs. Steps: checkout → setup Python → install deps → cache/install Playwright Chromium → run `python -m agents.pipeline --tick` → commit `data/` and `docs/media/` changes with `[skip ci]`.
- One-off diagnostic/recovery workflows have been created and deleted repeatedly during this build (e.g. to verify a new API key, or to manually push through a post after a failure) — none of these persist; they're created, used once, and removed in the same session. This is a real, recurring pattern, not a one-time thing (see Section 7).
- `daily.yml` and `nightly.yml` from the original handover do not exist — `daily.yml` was deleted 17 Dec 2026; `nightly.yml` was never built (Phase G not started).

**External APIs:**
| API | Used for | Free tier | Notes |
|---|---|---|---|
| balldontlie | NBA scores, season game history | ~5 req/min | `/stats`/`/season_averages` confirmed 401 (paid-tier only) on multiple occasions, including as late as 21 Dec 2026 |
| football-data.org | EPL scores, standings, scorers (goals+assists) | 10 req/min | Full coverage for EPL; `/matches/{id}` confirmed to carry **no** card/booking/event data on this tier |
| Squiggle | AFL scores, ladder | no key needed | Stat-leaders endpoint (`pav`) returned empty in every test; AFL is currently off-season so untested live |
| SportAPI.ai | NBA per-game box-score stat leaders (points/rebounds/assists/steals/blocks/turnovers/3PM) | 1000 req/day, no card | Added 21 Dec 2026; the `/leagues/nba/leaders` endpoint is season-average-only, so the pipeline instead calls `/games/date/{date}` (with `tz=Australia/Sydney`) then `/games/{id}/players` per game |
| Gemini (`google-genai`) | All generated copy (hook, news summary, payoff, caption), plus the fact-check editor pass | 20 requests/day free tier per model | Hit full exhaustion once (21–22 Dec 2026); `GEMINI_MODEL` is now a configurable repo variable precisely so a quota exhaustion can be worked around by switching models without a code change |
| Telegram Bot API | Approval workflow (send previews, read button taps) | n/a | `sendMediaGroup` confirmed capped at 10 items/album (fixed 22 Dec by chunking) |
| Instagram Graph API (Unified Login, `graph.facebook.com`, API v27.0) | Publishing | n/a | Not the handover's assumed `graph.instagram.com` — Meta had deprecated that path for new apps before this project's app was created |
| Google News RSS | Fallback news source for AFL/NRL (headline+source only, filtered to a reputable-domain allowlist) | n/a | ESPN's own `/nba/dailyleaders` page was deliberately **not** scraped: its `robots.txt` explicitly disallows the `anthropic-ai` user-agent site-wide |
| The Odds API | — | — | Integrated then fully removed; confirmed via direct querying of all 188 live markets that it carries no individual player-award futures, only team championship outrights. The `ODDS_API_KEY` secret still exists but is unused by any current code path. |

**Deploys:** there is no separate "deploy" step — every `tick.yml` run checks out the current `main`, so a code change merged to `main` takes effect on the very next scheduled or manual run. State changes (queue, posted history, rendered media) are committed back to `main` by the workflow itself using a bot identity, tagged `[skip ci]` to avoid re-triggering on push.

**Folder structure (top two levels):**
```
spor2u-media/
  agents/              # all pipeline code
    common.py          # config, Sydney time helpers, Gemini JSON calls, cache/state I/O
    researcher.py       # per-league data fetchers (scores, leaders, ladders, streaks, news)
    digest.py           # assembles which leagues are due and their "extra" content
    writer.py           # Gemini copy generation + editor fact-check pass
    designer.py         # Jinja2 + Playwright rendering to PNG/MP4
    approver.py         # Telegram send/read/redo
    publisher.py        # Instagram Graph API publishing
    pipeline.py         # orchestration entrypoint (run_tick)
  prompts/              # league_digest.md, caption.md, editor.md, weekly.md (unused)
  templates/            # carousel.html, reel_frame.html, brand.css, fonts/, _bg_decor.html
  data/                 # queue.json, posted.json, live_comps.json, metrics.csv, tg_offset.json, cache/
  docs/                 # index.html (Pages placeholder), media/ (rendered post images), .nojekyll
  .github/workflows/    # tick.yml (the only standing workflow)
  requirements.txt
  README.md
  SPOR2U_MEDIA_HANDOVER.md
  .env / .env.example   # local-only config (gitignored; .env.example is stale, see Section 7)
```

---

## 5. Data

No database — everything is flat files in `data/`, committed to git by the workflow.

| File | Holds | Current size/count |
|---|---|---|
| `data/queue.json` | Today's per-league post objects (content, media paths, caption, Telegram message IDs, status) plus which leagues have been generated today | 1 date's worth at a time (overwritten daily); currently holds EPL's 22 Dec post (already published) |
| `data/posted.json` | Permanent history of published posts: `item_id`, `league`, `ig_media_id`, `posted_at` | **4 entries** (confirmed by direct read): 2 EPL (21, 22 Dec), 2 NBA (21 Dec recap, 22 Dec recap) |
| `data/metrics.csv` | Intended for nightly Instagram insights (Phase G) | Header row only, **0 data rows** — Analyst was never built |
| `data/live_comps.json` | Which leagues the app currently lets users predict (drives each post's CTA wording) | `{"NBA": true, "NRL": false, "AFL": false, "EPL": false}` — confirmed live read. Note: EPL is in-season for content purposes but the app itself doesn't yet list it as predictable, so EPL posts currently end with "EPL coming soon to Spor2u" rather than a real "Predict" CTA. Worth double-checking with the app side whether this is still accurate. |
| `data/nrl_ladder.csv` | Manually-maintained NRL ladder (optional, per handover) | **Does not exist.** NRL has no content source of any kind right now. |
| `data/tg_offset.json` | Telegram `getUpdates` polling offset | Single integer, working as intended |
| `data/cache/YYYY-MM-DD/*.json` | Per-day cache of raw API responses, to avoid re-fetching within the same day | 19 cache files across 7 date folders currently present; purely ephemeral/regenerable, not a system of record |

**Migrations:** none — there is no schema to migrate; file shapes have changed several times as the content model evolved (e.g. `queue.json` once had an `items` key from the Scout-era model, explicitly cleaned up 14 Dec 2026), but each was a direct rewrite, not a scripted migration.

---

## 6. Decisions made

In roughly chronological order, each with the stated reason:

1. **Full replacement of the news/Scout content model with a structured stats digest** (13 Dec 2026) — Blake's explicit call; confirmed via a direct "full replacement" instruction.
2. **Visual redesign using the app's own approved-but-not-yet-shipped redesign mockups**, not current production styling — read directly from the app repo's `design/mockups/*.dc.html` on 13 Dec 2026 (per `templates/brand.css`'s header comment). Iterated multiple times after Blake called an early version "tacky."
3. **No fake "would you win a ring" style picks** — the app only supports predicting real results/ladders/awards, so copy must never imply a prediction feature that doesn't exist. This rule is enforced in both `prompts/editor.md` and `prompts/caption.md`.
4. **Captions need real substance (a "substory")**, not just a teaser, since Instagram has no clickable in-post link.
5. **Pivot to one post per in-season league per day**, variable cadence (not 3 fixed slots) (17 Dec 2026) — confirmed via AskUserQuestion.
6. **News sourced from reputable sports journalism (BBC/ESPN RSS), not Reddit/forums** — confirmed via AskUserQuestion, overriding the handover's original Reddit-RSS sourcing plan.
7. **NBA/EPL "yesterday vs today" date-boundary bug fixed** by bucketing games/matches on their own Sydney-local date rather than trusting the provider's own date-filter params (both balldontlie and football-data.org anchor date filters to their home country, not Sydney).
8. **NBA posts show only that day's completed games**, never yesterday's — required moving NBA's post time later (first to 18:00, later to 19:00) since the full day's NBA slate doesn't finish until mid-afternoon Sydney time.
9. **`daily.yml` retired entirely**, replaced by `tick.yml`'s every-20-minute, per-league-post-time check — root cause fix after discovering `daily.yml`'s narrow time-gate logic almost never actually matched GitHub's real (irregular) scheduled trigger times.
10. **Weekly NBA awards-race content, using The Odds API as a betting-odds signal, was dropped** after directly querying all 188 of its live markets and confirming zero individual-award futures exist (only team championship outrights) — this was a feasibility claim I had made and then had to retract. Replaced with a media-headline tracker, which was itself **fully removed on Blake's request on 22 Dec 2026** (no longer part of the pipeline at all).
11. **Declined to scrape ESPN's own daily-leaders page** even though Blake suggested it — ESPN's `robots.txt` explicitly disallows the `anthropic-ai` user-agent across the entire site.
12. **NBA box-score stat leaders added via SportAPI.ai**, one slide per category (points/rebounds/assists/steals/blocks/turnovers/3PM) rather than one condensed slide — Blake's explicit call, after confirming via Meta's own docs that the Instagram Content Publishing API allows up to 20 carousel items (not the 10 some third-party sources claim), so there's headroom for 7 extra slides.
13. **NBA leaders corrected to be day-specific** (that day's games only), not season-to-date averages — Blake's call on 22 Dec 2026, requiring a rebuild from SportAPI's season-leaders endpoint to its per-game box-score endpoint.
14. **EPL assist leaders, clean sheets, and team win-streaks added** (22 Dec 2026) — all computed from data already being fetched, no new API needed. Player-level scoring/assist streaks were ruled out as infeasible: football-data.org's match-detail endpoint carries no goal/booking event data on this tier.
15. **Stat-value "bubbles" given a fixed minimum width** so they look visually consistent regardless of digit count (Blake's request).
16. **A subtle per-slide date label added** so it's clear which day's stats a post is showing (Blake's request).
17. **NBA's Turnovers slide reframed** as "Ball Security Watch" with red/negative styling rather than the same positive blue treatment as the other categories, since leading the league in turnovers isn't an achievement (Blake's request). Implemented as a reusable `variant="warning"` option on the list-slide template, not a one-off special case.
18. **Caption fact-check gap fixed** (22 Dec 2026) — captions were generated by a separate prompt that completely bypassed the editor's fact-check pass; this is how a fabricated "ten-man Villa" detail reached a live post (no data source used anywhere in this pipeline includes red cards/sendings-off, so any such detail is always invented). Captions are now run through the same editor check as everything else, and all three prompts explicitly forbid inventing disciplinary details.
19. **`GEMINI_MODEL` made a configurable repo variable** (22 Dec 2026) specifically to work around a Gemini daily free-tier quota exhaustion (20 requests/day) without needing a code change — temporarily switched to a fallback model, then switched back once the quota reset.
20. **`run_tick()` hardened for per-league failure isolation** (23 Dec 2026) — a single Gemini failure while generating one league used to crash the entire tick run before any approvals were processed or any already-approved post was published; this was the direct cause of a missed NBA post. Now each league's generation is independently try/excepted, with a Telegram notification on failure, and approval-processing/publishing run independently of generation outcome.
21. **`DRY_RUN` left at `false` permanently** after the first successful real publish (21 Dec 2026) — Blake's explicit choice when asked, rather than reverting to dry-run after the one checkpoint-6 test post.

---

## 7. Open items

**Bugs / known issues (fixed but worth monitoring for recurrence):**
- Telegram approval button taps have needed a second tap to register on multiple separate occasions this week. Not root-caused — each time, Telegram's own `getUpdates` showed zero pending updates until a subsequent tap, suggesting the first tap isn't reaching Telegram's servers at all (client-side or connectivity), not a bug in this pipeline's code. Worth a second look if it keeps happening.
- One Telegram "redo" reply came back with an empty `redo_note` despite the user having typed a correction — not root-caused; possibly the reply wasn't attached as a native Telegram "reply" to the right message.
- GitHub's *scheduled* (cron) workflow triggers had two large gaps on 22 Dec 2026 (~7.5h, then ~18h) that directly caused a missed post. Likely caused by the very high volume of manual `workflow_dispatch` runs during this build phase deprioritizing scheduled runs on GitHub's side — not fixable from within the repo, should improve once manual-trigger volume drops, but not independently confirmed.

**Technical debt / cleanup candidates:**
- `MEDIA_BASE_URL` repo variable is stale and unused — it's still set to the old (now-bypassed) GitHub Pages URL, and `tick.yml` doesn't even pass it into the job environment; the code's real default (hardcoded in `agents/common.py`) is `raw.githubusercontent.com`. Harmless but confusing; worth deleting or updating.
- `ODDS_API_KEY` secret is unused by any current code path (the feature it backed was removed). Candidate for removal if there's no future plan to revisit betting-odds-adjacent data.
- `.env.example` is stale: missing `SPORTAPI_KEY`, `ODDS_API_KEY`, `IG_ACCESS_TOKEN`, `IG_USER_ID`; still shows the old `MEDIA_BASE_URL` default.
- No automated cleanup of `docs/media/` folders older than 7 days, despite this being specified in the original handover's Phase C. Currently small (13MB across 9 date-folders) but will grow unbounded over a full season across 4 leagues.
- No monthly `IG_ACCESS_TOKEN` refresh job (handover's Phase G). Unified Login system-user tokens are understood to be non-expiring, but this has not been independently verified against Meta's current documentation for this specific login path.
- Reel rendering code (`render_reel_frames`, `stitch_reel`) exists in `designer.py` but is dead code from the pipeline's perspective — the current content model only ever produces carousels. Either remove it or build a real reel use case.

**Half-finished / not started:**
- Phase G (Analyst: nightly Instagram insights + Monday weekly report) — not started at all. Lowest priority per the original handover.
- NRL — no free data source of any kind. The only possible content (a manually-maintained ladder CSV) has never actually been created by Blake, so NRL currently cannot post anything at all, even once in-season.
- AFL stat leaders (points/goals/etc. equivalent) — Squiggle's `pav` endpoint has returned empty in every test; AFL will currently launch with results + ladder only, no stat-leader content.
- AFL/NRL post times (21:00/21:30 Sydney) are untested placeholders, never validated against a real live fixture slate.

**Waiting on Blake:** nothing is currently blocking on an approval, key, or decision as of this report — the most recent approved posts have all published successfully. The open decisions above (NRL data strategy, whether to build reels, whether to invest in a paid Gemini tier) are things Blake should weigh in on when convenient, not urgent blockers.

---

## 8. Risks (ranked, for the NRL/AFL launch specifically)

1. **NRL has no data source at all.** Highest risk — without Blake committing to either a paid data provider or a weekly-maintained ladder CSV, NRL literally cannot produce a post, in-season or not.
2. **AFL will launch with a materially thinner post** than NBA/EPL — no stat leaders, no assists/clean-sheets/streaks-equivalent content, since Squiggle's only stat-leader endpoint has never returned data. Risk is a weaker/less engaging AFL post relative to the other leagues, not a technical failure.
3. **AFL/NRL post times are unvalidated guesses.** The same "posting before the day's slate is actually finished" bug class that was found and fixed for NBA (see decision 8) could recur for either league once real fixtures exist, since 21:00/21:30 was never checked against a real schedule.
4. **Gemini's 20-request/day free-tier quota is fragile at scale.** It was fully exhausted once already with 2 leagues active; adding AFL and NRL (more daily generations, plus redo regenerations) increases the odds of hitting it again, especially on a day with multiple redos. The current fix is a manual model-switch workaround, not an automatic one.
5. **GitHub Actions scheduled-run reliability** — the unexplained multi-hour gaps seen on 22 Dec need a quiet period (fewer manual triggers) to confirm they were a transient side effect of this build phase and not a standing issue.
6. **No automated media cleanup** compounds faster with 4 active leagues instead of 2 — low urgency, but worth addressing before a full 4-league season is running continuously.

---

## 9. Next steps (next 3–5 things, in order)

1. **Decide NRL's data strategy with Blake** — paid API vs. committing to a manually-updated ladder CSV vs. leaving NRL dark until a free source appears. Nothing else for NRL can proceed until this is decided. *Effort: a conversation + 0.5–1 day of integration work if a paid API is chosen.*
2. **Validate AFL against real fixtures once preseason/Round 1 appears in Squiggle** — confirm the post time actually lands after the day's slate finishes, and re-test the `pav` stat-leaders endpoint in case it behaves differently once games are actually being played. *Effort: a few hours, but blocked on the season actually starting — can't be done early.*
3. **Build Phase G (Analyst)** — now that 4 real posts exist with real `ig_media_id`s, there's finally live data to pull insights for. Lowest original priority, but the foundation (posted.json) is ready. *Effort: ~0.5–1 day.*
4. **Add the docs/media 7-day cleanup job** specified in the original handover but never built. *Effort: 1–2 hours.*
5. **Repo hygiene pass**: delete the stale `MEDIA_BASE_URL` variable (or update it), remove the unused `ODDS_API_KEY` secret if there's no future plan for it, refresh `.env.example`, and decide whether to delete the unused reel-rendering code or plan a real reel use case for it. *Effort: ~1 hour, no urgency.*

---

## 10. Environment and config checklist

**GitHub Actions secrets** (names only — values never read or displayed):
- `BALLDONTLIE_API_KEY`
- `FOOTBALL_DATA_API_KEY`
- `GEMINI_API_KEY`
- `IG_ACCESS_TOKEN`
- `IG_USER_ID`
- `ODDS_API_KEY` — **unused** by current code (see Section 7)
- `SPORTAPI_KEY`
- `TELEGRAM_BOT_TOKEN`
- `TELEGRAM_CHAT_ID`

**GitHub Actions repo variables** (current state shown — these are config flags, not secrets):
- `DRY_RUN` = `false` — live posting is **on**
- `GEMINI_MODEL` = `gemini-3.8-flash` — the primary model; was temporarily switched to a fallback model (`gemini-3.6-flash`) during a quota exhaustion on 21–22 Dec 2026, then switched back once the quota reset
- `MEDIA_BASE_URL` = (set, but **unused** — see Section 7; the real value is hardcoded in `agents/common.py`)

**Local-only config** (`.env`, gitignored, used for local testing only): mirrors the secrets above, plus `DRY_RUN` defaults to `true` locally (separate from the GitHub Actions repo variable, which is `false`) so local runs never publish for real by accident. `SPORTAPI_KEY` has repeatedly failed to get saved locally due to terminal paste issues; local testing of NBA-leaders code has instead relied on temporary GitHub Actions workflows.

**Feature-flag-equivalent config files:**
- `data/live_comps.json` — per-league boolean, drives each post's closing CTA wording (see Section 5 for current values).

---

## Media-specific details

**Posting schedule (Sydney time, `agents/digest.py`'s `LEAGUE_POST_TIME`):**
| League | Post time | Status |
|---|---|---|
| EPL | 09:00 | Live, posting daily |
| NBA | 19:00 | Live, posting daily |
| AFL | 21:00 | Placeholder, off-season, untested |
| NRL | 21:30 | Placeholder, off-season, untested, no data source |

A league only posts once per day, and only if `researcher.in_season_leagues()` currently reports it in-season (checked live at report time: NBA and EPL both True; AFL and NRL both False).

**Posts published so far (4 total, from `data/posted.json`):**
| Date posted | League | item_id | ig_media_id |
|---|---|---|---|
| 21 Dec 2026 15:33 | EPL | `2026-12-21-epl` | `17886543984630944` |
| 22 Dec 2026 08:27 | NBA | `2026-12-21-nba-v2` | `18144584134627983` |
| 22 Dec 2026 10:47 | EPL | `2026-12-22-epl` | `17919111222507180` |
| 23 Dec 2026 08:13 | NBA | `2026-12-22-nba-recap` | `18112079969629886` |

Two of the four (the `-v2` and `-recap` NBA posts) were manual same-day recoveries after a missed automated post, not organic on-schedule publishes — see Sections 2 and 7 for why.

**Engagement numbers:** none available. Phase G (Analyst, which would pull Instagram Insights per post) was never built, and `data/metrics.csv` has no rows. The only numbers available are what's in `posted.json` above (that a post exists and its media ID) — no reach/likes/saves/shares/comments data has ever been pulled from Instagram's API by this pipeline.

**Template and brand tokens:** `templates/carousel.html` + `templates/brand.css`. Tokens were read directly from the Spor2u app's **approved-but-not-yet-shipped redesign mockups** (`design/mockups/*.dc.html` in the app's own repo, read 13 Dec 2026) — explicitly not the app's current live production styling, per the header comment in `brand.css`. Key tokens: primary blue `#1D5BF4` / `#0A3BCF`, lavender-white background `#F2F4FF`, white cards with soft shadow, `Inter` (body) + `Plus Jakarta Sans` (display) fonts bundled locally as `.woff2`. League tag-chip colours are this project's own choice (not the app's), documented as changeable: NBA `#F26B1D`, NRL `#1FA35C`, AFL `#D7263D`, EPL `#7B3FE4`. A `variant="warning"` option (red/`--danger` tokens) was added 22 Dec 2026 for stats that shouldn't read as positive (e.g. NBA turnovers).

**`DRY_RUN` status:** **off** (`false`) on the GitHub Actions side since 21 Dec 2026 — the pipeline publishes for real. Local `.env` keeps its own separate `DRY_RUN=true` default so local testing never accidentally posts live.
