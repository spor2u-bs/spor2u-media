# spor2u-media

Automated, faceless Instagram media page for @spor2u (NBA, NRL, AFL, EPL),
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
  source, so its Monday slot is a **weekly awards-race media roundup**
  instead (MVP/DPOY/ROY/MIP) -- see below.
- A closing CTA that names the specific sport ("Predict NBA → link in
  bio"), not a generic Spor2u plug.

Data coverage is uneven across leagues (confirmed 21 Dec 2026, re-check if
providers change their free tiers):

| League | Scores | Stat leaders | Ladder | News |
|---|---|---|---|---|
| EPL | yes | yes, goals + assists (`/scorers`) | yes | yes, real summaries (BBC Sport + ESPN Soccer RSS) |
| NBA | yes | yes, box-score leaders (SportAPI.ai -- see below) | no (no free standings endpoint) | yes, real summaries (ESPN NBA RSS) |
| AFL | yes | no (Squiggle's `pav` endpoint returned empty in every test) | yes | headline + source only (no outlet has a good direct AFL feed; falls back to reputable-domain-filtered Google News) |
| NRL | no (no free API at all) | no | only via `data/nrl_ladder.csv`, if Blake keeps it updated | headline + source only, same fallback as AFL |

**NBA box-score leaders** (`agents/researcher.get_nba_league_leaders`): top 5
players in each of points/rebounds/assists/steals/blocks/turnovers/
3-pointers-made -- **one slide per category** (Blake's call, 21 Dec 2026),
not a single condensed slide. balldontlie's `/stats` and `/season_averages`
are still 401 on the free key (re-confirmed live, 21 Dec 2026, despite
their marketing copy suggesting the free tier covers player stats) --
[SportAPI.ai](https://sportapi.ai) has a purpose-built leaders endpoint on
its free tier (1000 req/day, no card) instead. Needs `SPORTAPI_KEY` (same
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

**NBA weekly awards-race roundup** (`agents/researcher.get_award_tracker`,
runs each Monday via `agents/digest._build_extra`): originally planned to
use betting-odds "outrights" data from [The Odds API](https://the-odds-api.com/)
as a backend signal. Directly querying every one of its 188 live markets
confirmed it only carries team championship outrights, not individual
player awards, so that approach was dropped -- `ODDS_API_KEY` is unused.
Instead, this pulls one reputable-source headline per award (MVP, DPOY,
ROY, MIP) via the same Google News reputable-domain fallback used for
AFL/NRL news. Because it's headline-only (no article bodies), the written
summary is deliberately general ("ESPN's latest MVP watch covers...")
rather than naming a specific frontrunner -- the prompt (`prompts/league_digest.md`)
explicitly forbids naming a "leading" player unless the headline itself
says so.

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
- **NRL ladder:** `data/nrl_ladder.csv` (optional; update weekly by hand, columns
  are whatever `agents/researcher.py`'s `read_nrl_ladder()` expects)
- **Which competitions get a call-to-action:** `data/live_comps.json`,
  read by `agents/designer.py`
