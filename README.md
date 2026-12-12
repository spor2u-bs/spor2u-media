# spor2u-media

Automated, faceless Instagram media page for @spor2u (NBA, NRL, AFL, EPL),
driving traffic to the [Spor2u app](https://spor2u.app).

See [SPOR2U_MEDIA_HANDOVER.md](./SPOR2U_MEDIA_HANDOVER.md) for the full plan.

**Status:** Phase A (Scout + Researcher) is built. Writer, Designer, Approver
and Publisher land in later checkpoints -- some paths/configs below describe
where they'll live once built, not what exists today.

## Local setup

```bash
python3 -m venv .venv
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
python -m agents.pipeline --until scout      # just the 8 candidates
python -m agents.pipeline --until research   # candidates + fact sheets
```

`DRY_RUN=true` (the default) makes the Publisher log instead of posting to
Instagram. Only flip it to `false` once you've watched a manual publish
succeed.

## Changing things

- **League tag colours:** `templates/brand.css` (`--league-nba`, `--league-nrl`, etc.)
- **Posting slot times:** `agents/common.py` and the cron schedules in
  `.github/workflows/daily.yml`
- **Prompts:** edit the relevant file in `prompts/` directly -- no code changes needed
- **NRL ladder:** `data/nrl_ladder.csv` (optional; update weekly by hand, columns
  are whatever `agents/researcher.py`'s `_read_nrl_ladder()` expects)
- **Which competitions get a call-to-action:** the `live_comps` config used by
  `agents/designer.py`
