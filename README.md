# spor2u-media

Automated, faceless Instagram media page for @spor2u_ (NBA, NRL, AFL, EPL),
driving traffic to the [Spor2u app](https://spor2u.app).

See [SPOR2U_MEDIA_HANDOVER.md](./SPOR2U_MEDIA_HANDOVER.md) for the original
plan. The content model has changed twice since: 13 Dec 2026 replaced the
original news-driven story picks with a structured stats digest, and
17 Dec 2026 moved from 3 shared daily slots to one post per sporting code.
Both described below, not in the handover doc.

**Status:** Live. Meta business verification completed, `IG_ACCESS_TOKEN`/
`IG_USER_ID` are set, and the full pipeline (generate -> Telegram approval ->
Instagram publish) was confirmed end-to-end with a real post on 21 Dec 2026
(`IG_ACCESS_TOKEN`/`IG_USER_ID` set up via Unified Login -- see git history
around that date for the exact Meta App Dashboard steps, since the UI moves
around). `DRY_RUN` is now `false` (repo variable) -- every approved post
publishes for real.

**Does `IG_ACCESS_TOKEN` expire?** Confirmed against Meta's own docs (25 Dec
2026, developers.facebook.com/documentation/facebook-login/facebook-login-for-business):
no. Unified Login issues a Business Integration System User access token,
which "defaults to never expire for the common offline server-to-server
communication" -- this setup never passed the optional
`set_token_expires_in_60_days` parameter, so it's on the never-expiring
path. It can still stop working if the Instagram/Facebook account owner
revokes the app's access under Business Manager > Settings > Business
Settings > Integrations > Connected apps, or if the underlying account's
permissions change -- but there's no timer to renew.

That first real publish also surfaced two bugs, both fixed:
- GitHub Pages' default Jekyll processing was silently dropping the entire
  `docs/media/` directory (added `docs/.nojekyll`, but see next point --
  not actually relied on any more).
- `MEDIA_BASE_URL` now points at `raw.githubusercontent.com/.../docs/media`
  instead of the `spor2u-bs.github.io` Pages URL -- serves the exact
  committed file directly, no build step, no propagation delay, and no
  path-prefix ambiguity (the old default omitted the `/media` segment that
  `docs/media/` actually needs).

## What gets posted

One carousel per in-season league per day, each at a fixed time set for
when that day's Sydney-dated slate has actually finished (so "today's
results" is always a real, complete picture, not an empty or half-played
one) -- a day with fewer leagues in season simply has fewer posts, rather
than forcing unrelated leagues into shared slots:

| League | Post time (Sydney) | Why that time |
|---|---|---|
| EPL | 09:00 | Kicks off UK-afternoon/evening, landing Sydney ~2-5am AEDT; wraps by ~7am, posted with extra buffer |
| NBA | 19:00 | Tips off US-evening, landing Sydney-morning through ~2pm AEDT; games run ~2.5h, so the full slate isn't done until ~4:30pm, posted with extra buffer |
| AFL | 21:00 | Placeholder -- off-season as of Dec 2026, no real fixture times to validate against yet |
| NRL | 21:30 | Placeholder, same reason |

Each post combines, from real data only (no LLM-invented numbers, no
editorial "is this interesting" judgment):
- **Today's results** -- deliberately *today's* Sydney-dated completed
  games only, not yesterday's (results/leaders/ladder lists split across
  multiple slides if there are too many rows for one -- confirmed 14 games
  overflows a single slide).
- **Real news**, when available, from reputable sources -- never a
  clickbait tease.
- **Stat leaders**, where the league has a free data source for them -- NBA
  gets one slide per box-score category (points/rebounds/assists/steals/
  blocks/turnovers/3PM); EPL also gets **assist leaders** and **clean
  sheets**. Either league also gets a **win streaks** list slide when any
  team qualifies (3+ wins in a row).
- **A weekly ladder** (Mondays) or **today's biggest upset** (a lower-
  ranked team beating one ranked `UPSET_RANK_GAP`+ places above it --
  position-based, never odds), whichever applies. NBA has no free ladder
  source, so it never gets this slide.
- A closing CTA that names the specific sport ("Predict NBA → link in
  bio"), not a generic Spor2u plug.

**Engagement pass (28 Dec 2026, Blake's call after a marketing review):**
- The hook slide now leads with a single oversized number/score
  (`hook_stat` in `prompts/league_digest.md`) pulled verbatim from the
  data, not computed -- shock-value-first, context second.
- The closing comment prompt states a real, specific stance and invites
  agreement/pushback ("Arsenal still win the title from here -- agree?")
  instead of a generic "thoughts?" -- still never a literal two-option
  poll framing of a personal opinion (`prompts/caption.md`,
  `prompts/league_digest.md`).
- NBA and EPL now also get a companion **"Overnight in 60"** reel each day
  (`agents.pipeline.OVERNIGHT_REEL_LEAGUES`), built from the same
  already-fact-checked digest post -- no extra Gemini call. NRL/AFL's
  pre-season countdown rotation slot (M5) now posts as a reel instead of a
  carousel for the same reason -- reels get materially more algorithmic
  reach than static posts for a small/new account.

Data coverage is uneven across leagues (confirmed 21 Dec 2026, re-check if
providers change their free tiers):

| League | Scores | Stat leaders | Ladder | News |
|---|---|---|---|---|
| EPL | yes | yes, goals + assists (`/scorers`) | yes | yes, real summaries (BBC Sport + ESPN Soccer RSS) |
| NBA | yes | yes, box-score leaders (SportAPI.ai -- see below) | no (no free standings endpoint) | yes, real summaries (ESPN NBA RSS) |
| AFL | yes | no (Squiggle's `pav` endpoint returned empty in every test) | yes | headline + source only (no outlet has a good direct AFL feed; falls back to reputable-domain-filtered Google News) |
| NRL | yes (fixturedownload.com, confirmed 25 Dec 2026) | no (feed has scores only, no player stats) | yes, computed from results (no standings endpoint) | headline + source only, same fallback as AFL |

**NBA box-score leaders** (`agents/researcher.get_nba_league_leaders`): top 5
players in each of points/rebounds/assists/steals/blocks/turnovers/
3-pointers-made, from **that day's games only** (Blake's call, 22 Dec
2026) -- **one slide per category** (Blake's call, 21 Dec 2026), not a
single condensed slide. This is per-game box scores, not season-to-date
stats: SportAPI.ai's `/leagues/nba/leaders` endpoint is season-average-only
with no date filter, so instead this fetches that day's games
(`/basketball/games/date/{date}`, with `tz=Australia/Sydney` -- confirmed
live to bucket by Sydney's calendar day correctly, unlike balldontlie/
football-data's US/UK-date-anchored filters) and each one's box score
(`/basketball/games/{id}/players`, ~10 calls/day), then ranks every
non-DNP player across all of that day's games per category. balldontlie's
`/stats` and `/season_averages` are still 401 on the free key (re-confirmed
live, 21 Dec 2026, despite their marketing copy suggesting the free tier
covers player stats) -- [SportAPI.ai](https://sportapi.ai)'s free tier
(1000 req/day, no card) is used instead. Needs `SPORTAPI_KEY` (same
`gh secret set` flow as the other keys).

Scraping ESPN's own `/nba/dailyleaders` page for this (Blake's original
suggestion) was ruled out: ESPN's `robots.txt` explicitly disallows the
`anthropic-ai` user-agent site-wide, a clear signal not to pull content from
there programmatically, regardless of whether the general `User-agent: *`
rules would technically allow that specific path.

Carousel slide count isn't a concern here: Meta's own Content Publishing
docs (confirmed 21 Dec 2026, two separate doc pages) put the API limit at
20 items, not the 10 widely repeated in third-party blog summaries -- 7
NBA category slides plus the rest of a daily post comfortably fits.

**EPL assist leaders / clean sheets** (`agents/researcher.get_assist_leaders`
/ `get_clean_sheets`): computed from data already being fetched for the
existing goals/scores -- `/scorers` already returns `assists` (just
re-sorted; a player with assists but no goals wouldn't appear, since
there's no separate assists-only endpoint), and clean sheets come from
today's match scores (opponent scored 0).

**Win streaks** (`agents/researcher.get_win_streaks`, both EPL and NBA): a
daily list slide of every team currently on a win streak of
`MIN_WIN_STREAK_LENGTH`+ (3), computed from a full season of finished
matches -- one extra daily call each (EPL: 159 matches so far this season;
NBA: paginated via balldontlie, since `fetch_nba()` only keeps a rolling
window). **Not feasible**: player-level scoring/assist streaks (a player
having scored in each of their last N matches) -- confirmed by directly
checking football-data.org's `/matches/{id}` endpoint, which on this tier
returns no `goals`/`bookings` event data at all, only the final score. Only
season-aggregate stats are available, not a per-match breakdown, so there's
no way to compute this without a higher-tier plan or a different provider.

**Pre-season series** (`agents/digest.py`'s `assemble_preseason_for_league`,
M5, added 25 Dec 2026): NRL and AFL are both off-season, so the daily
digest above never runs for them until their real Round 1. This is a
separate path that posts 3x/week (Mon/Wed/Fri, each league's own otherwise-
idle `LEAGUE_POST_TIME` slot) right up to Round 1, cycling through three
kinds built only from what's already real -- last season's final ladder and
the new season's already-published Round 1 fixture, no 2027 team news or
form:
- **Team preview** (2 out of every 3 posts, cycling the full last-season
  ladder in finishing order): that team's final record last season.
- **"Lock in your top 8"**: last season's actual top 8, as a prompt to
  predict 2027's.
- **Countdown to Round 1**: days remaining + the real Round 1 fixture list.

No Gemini call for any of these -- every fact is a single ladder row or
fixture list, so there's nothing for a model to add besides hallucination
risk and a draw on the tight 20-req/day free-tier quota. Rotation state
(which team/kind is next) persists in `data/preseason_state.json`. Once a
league's real season starts, `due_leagues_to_generate` takes over and this
path goes quiet on its own.

## Local setup

If this repo lives in an iCloud-synced folder (e.g. `~/Desktop`), create the
venv **outside** that synced tree -- iCloud's "Optimize Mac Storage" can
silently evict/corrupt a venv's compiled binary files (not your source code,
just things like `pydantic_core`'s native extension), causing confusing
import errors. A symlinked `.venv` keeps `source .venv/bin/activate` working
as normal:

```bash
mkdir -p ~/.venvs
uv venv --python 3.12 ~/.venvs/spor2u-media   # or: python3 -m venv ~/.venvs/spor2u-media
ln -s ~/.venvs/spor2u-media .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
cp .env.example .env   # then fill in your own API keys
```

GitHub Actions secrets are write-only, so `.env` is a local-only copy of the
same keys you set with `gh secret set` -- never commit it (already in
`.gitignore`).

## Running

```bash
python -m agents.pipeline --until write    # just the day's posts' copy, no images
python -m agents.pipeline --until design   # + renders PNGs into docs/media
python -m agents.pipeline                  # + sends to Telegram for approval
python -m agents.approver --read           # process button taps + redo notes
python -m agents.publisher                 # publish anything approved and due
```

`DRY_RUN=true` (the default for local runs, via `.env`) makes the Publisher
log instead of posting to Instagram -- useful for local testing. The GitHub
Actions repo variable `DRY_RUN` is `false`, so scheduled `tick.yml` runs
publish approved posts for real.

## Analytics (M7 / Phase G)

`.github/workflows/nightly.yml` runs `python -m agents.analyst --nightly`
once a day (23:00 Sydney): refreshes `data/metrics.csv` (per-post reach/
saves/shares/comments/likes/views, one row per post per night for posts
from the last 14 days) and `data/followers.csv` (daily follower count),
then on Mondays sends a Telegram report of the week's best/worst post plus
three data-derived suggestions (`agents.analyst.build_weekly_report`).

**Blocked as of 25 Dec 2026:** both a media-level and an account-level
Insights call return `(#10) Application does not have permission for this
action` from the Graph API, while ordinary publish/media-field calls on
the same token work fine -- this is a missing `instagram_manage_insights`
permission on the Meta app, not a bug in this code. Every insights call is
wrapped to log + skip rather than crash, so the nightly job runs harmlessly
(0 rows written) and the Monday report says plainly that insights aren't
available yet, instead of sending empty or fake numbers. **To fix:** in the
Meta app's dashboard, add `instagram_manage_insights` to the app's
Permissions and Features (and re-request/regenerate `IG_ACCESS_TOKEN` if
it was issued before that permission was added) -- the same process
originally used for `instagram_content_publish`. Nothing else needs to
change in this repo once that's granted; the next nightly run will start
populating both CSVs.

## Changing things

- **League tag colours:** `templates/brand.css` (`--league-nba`, `--league-nrl`, etc.)
- **Posting times per league:** `LEAGUE_POST_TIME` in `agents/digest.py`
  (also update `.github/workflows/daily.yml`'s cron window if you move a
  league outside the current 05:00-06:59 Sydney gate in `agents/run_daily.py`)
- **Which addition (ladder/upset) a post gets:** `agents/digest.py`
  (`is_ladder_day()` sets the weekly cadence; `UPSET_RANK_GAP` in
  `agents/researcher.py` sets how big a ladder gap counts as an upset)
- **Reputable news sources:** `REPUTABLE_FEEDS` (direct RSS, preferred) and
  `REPUTABLE_DOMAINS` (Google News fallback filter) in `agents/researcher.py`
- **Prompts:** edit the relevant file in `prompts/` directly -- no code changes needed
- **NRL data:** fixturedownload.com's free `nrl-2027` JSON feed (no key) --
  scores and a ladder computed from results (`agents/researcher.py`'s
  `fetch_nrl`/`_compute_nrl_ladder`). `NRL_CURRENT_SEASON` is the year to
  track; bump it once the 2027 season finishes.
- **Which competitions get a call-to-action:** `data/live_comps.json`,
  read by `agents/designer.py`
- **Pre-season posting days/cadence:** `PRESEASON_POST_WEEKDAYS` in
  `agents/digest.py`; rotation state lives in `data/preseason_state.json`
  (delete it to restart the team-preview cycle from the top of the ladder)
