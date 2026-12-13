# spor2u-media

Automated, faceless Instagram media page for @spor2u (NBA, NRL, AFL, EPL),
driving traffic to the [Spor2u app](https://spor2u.app).

See [SPOR2U_MEDIA_HANDOVER.md](./SPOR2U_MEDIA_HANDOVER.md) for the original
plan; the content model described there (news-driven story picks) was
replaced on 13 Dec 2026 with a structured stats digest -- see below.

**Status:** Digest (data + writer), Designer and Approver are built and
tested against live data/Telegram. Publisher (Phase E) is not yet built --
posting stays `DRY_RUN=true` until it exists and Blake has watched a manual
publish succeed.

## What gets posted

Three posts a day, each pulling real numbers from free-tier APIs -- no
"which story is interesting" editorial judgment, so no risk of hallucinated
facts or a misleading "pick" for something the app doesn't support:

- **07:30 reel** -- yesterday's scores across every in-season league,
  highlight-style (a 4-beat reel can't list everything, so this picks the
  most notable few).
- **12:30 carousel** -- the full scoreboard (one slide per league) plus
  stat leaders where available.
- **19:30 carousel** -- rotates weekly: ladder/standings on Mondays,
  otherwise the day's biggest upset (a lower-ranked team beating a team
  ranked `UPSET_RANK_GAP`+ places above it -- position-based, never odds),
  falling back to the scoreboard+leaders carousel if neither applies.

Data coverage is uneven across leagues (confirmed 13 Dec 2026, re-check if
providers change their free tiers):

| League | Scores | Stat leaders | Ladder |
|---|---|---|---|
| EPL | yes | yes (`/scorers`) | yes |
| NBA | yes | no (balldontlie's `/stats` and `/season_averages` are paid-tier only) | no (no free standings endpoint) |
| AFL | yes | no (Squiggle's `pav` endpoint returned empty in every test) | yes |
| NRL | no (no free API at all) | no | only via `data/nrl_ladder.csv`, if Blake keeps it updated |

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
python -m agents.pipeline --until write    # just the 3 posts' copy, no images
python -m agents.pipeline --until design   # + renders PNGs/MP4s into docs/media
python -m agents.pipeline                  # + sends to Telegram for approval
python -m agents.approver --read           # process button taps + redo notes
```

`DRY_RUN=true` (the default) will make the eventual Publisher log instead of
posting to Instagram.

## Changing things

- **League tag colours:** `templates/brand.css` (`--league-nba`, `--league-nrl`, etc.)
- **Posting slot times:** `agents/common.py` and the cron schedules in
  `.github/workflows/daily.yml` (not yet built)
- **Which content type runs in the 19:30 slot:** `agents/digest.py`
  (`is_ladder_day()` sets the weekly cadence; `UPSET_RANK_GAP` in
  `agents/researcher.py` sets how big a ladder gap counts as an upset)
- **Prompts:** edit the relevant file in `prompts/` directly -- no code changes needed
- **NRL ladder:** `data/nrl_ladder.csv` (optional; update weekly by hand, columns
  are whatever `agents/researcher.py`'s `read_nrl_ladder()` expects)
- **Which competitions get a call-to-action:** `data/live_comps.json`,
  read by `agents/designer.py`
