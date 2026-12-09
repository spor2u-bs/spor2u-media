# Spor2u Media — Claude Code Handover

**Goal for today:** a working pipeline that, every morning, drafts 3 Instagram posts for @spor2u (NBA, NRL, AFL, EPL), sends them to Blake on Telegram for approval, and publishes the approved ones at set times. Total running cost: $0.

**Read this whole note before writing code.** Work through the phases in order. Stop at each ✅ checkpoint, show Blake the result, and wait for a go-ahead before the next phase.

---

## 0. Context

- **Spor2u** is a free-to-play sports prediction app (live NBA version: https://spor2u.netlify.app). There are **no cash prizes**. The Instagram page is its media arm and main acquisition channel.
- **Page model:** a faceless sports media page, with five jobs run as agents: Scout → Researcher → Writer/Designer → Publisher → Analyst.
- **Audience:** Australian fans. Use Australian spelling and post times in Sydney time (`Australia/Sydney`, which observes daylight saving).
- **Posting slots (Sydney time):** 07:30 Reel ("Overnight in 60" recap), 12:30 Carousel (stat story), 19:30 Reel or Carousel (preview / pick'em / hot take).
- **Voice:** confident, data-first, a little cheeky, never abusive about players. No betting language: no odds, "locks", "bets" or bookmaker mentions.
- **Hard rules:**
  - No match footage, broadcast screenshots, league or club logos, or player/agency photos. All visuals come from our own HTML templates.
  - Never publish a number that isn't in the fact sheet. Nothing publishes without Blake's ✅.
  - Use the official Instagram API only. No scraping Instagram, no follow/like bots.
  - No secrets in the repo. Everything sensitive lives in GitHub Actions secrets.

---

## 1. What Blake does first (manual, ~45 min)

Claude Code: walk Blake through these one at a time, then confirm each secret is set with `gh secret list`. Never ask Blake to paste a secret into chat; have him run `gh secret set NAME` and paste it into the terminal prompt.

1. **GitHub:** create a **public** repo `spor2u-media`. Public repos get unlimited free Actions minutes and free GitHub Pages. The drafts will be public, which is fine; keys won't be.
2. **Instagram:** in the app, switch @spor2u to a **Professional account** (Creator or Business).
3. **Meta developer app** (developers.facebook.com):
   - Create an app and add the **Instagram** product.
   - Choose **API setup with Instagram login**.
   - Add @spor2u as an Instagram tester or role and accept the invite in Instagram (Settings → Website permissions / Apps).
   - Grant permissions `instagram_business_basic`, `instagram_business_content_publish` and `instagram_business_manage_insights`.
   - Generate an access token for @spor2u in the dashboard. Development mode is enough for posting to your own account.
   - Exchange it for a **long-lived token**.
   - Secrets: `IG_ACCESS_TOKEN`, and `IG_USER_ID` (from `GET https://graph.instagram.com/me?fields=user_id,username&access_token=...`).
4. **Gemini:** get a free API key at https://aistudio.google.com. Secret: `GEMINI_API_KEY`.
5. **Telegram:**
   - Message @BotFather, run `/newbot`, and keep the token. Secret: `TELEGRAM_BOT_TOKEN`.
   - Send the bot any message, then open `https://api.telegram.org/bot<TOKEN>/getUpdates` to read the chat id. Secret: `TELEGRAM_CHAT_ID`.
6. **Data keys (free accounts):**
   - balldontlie (https://app.balldontlie.io). Secret: `BALLDONTLIE_API_KEY`.
   - football-data.org (https://www.football-data.org/client/register). Secret: `FOOTBALL_DATA_API_KEY`.
   - Squiggle (AFL) needs no key.
7. **GitHub Pages:** Settings → Pages → deploy from branch `main`, folder `/docs`. Repo variable `MEDIA_BASE_URL` = `https://<github-username>.github.io/spor2u-media`.

✅ **Checkpoint 1:** all 7 secrets exist and the Pages URL serves a test file.

---

## 2. Repo structure

```
spor2u-media/
  agents/
    common.py        # config, Sydney time helpers, Gemini JSON call, state load/save, logging
    scout.py         # gathers feeds -> 8 ranked candidates
    researcher.py    # stats APIs -> fact sheet per candidate
    writer.py        # carousel/reel copy + caption, then editor pass
    designer.py      # renders PNG slides + MP4 reels into docs/media/
    approver.py      # sends previews to Telegram, reads button taps
    publisher.py     # posts approved items when their slot time has passed
    analyst.py       # nightly insights -> data/metrics.csv; Monday weekly report
    pipeline.py      # morning run: scout -> researcher -> writer -> designer -> approver
  prompts/           # scout.md researcher.md carousel.md reel.md caption.md editor.md weekly.md
  templates/
    carousel.html    # 1080x1350, CSS variables per league
    reel_frame.html  # 1080x1920
    fonts/           # Anton + Inter (OFL, bundled so renders never depend on the network)
  data/
    queue.json       # today's items and their status
    posted.json      # history (topic, league, ig_media_id, posted_at)
    nrl_ladder.csv   # optional, Blake updates weekly
    metrics.csv
    tg_offset.json   # Telegram getUpdates offset
  docs/media/        # rendered files served by GitHub Pages
  .github/workflows/ daily.yml  tick.yml  nightly.yml
  requirements.txt   # google-genai, requests, feedparser, playwright, jinja2
  README.md
```

**Env vars:** `DRY_RUN` (default `true`; when true, publisher logs instead of posting) and `GEMINI_MODEL`. Check https://ai.google.dev/gemini-api/docs/models for a current **free-tier Flash** model ID; don't hard-code an old one, because models get retired. Call Gemini with `response_mime_type="application/json"` and retry once on invalid JSON.

---

## 3. Phase A — Scout and Researcher (dry, local)

**scout.py**
- **Sources:**
  - Google News RSS per league: `https://news.google.com/rss/search?q=<term>&hl=en-AU&gl=AU&ceid=AU:en`, with terms `NBA`, `NRL`, `AFL`, `"Premier League"`.
  - Reddit RSS `https://www.reddit.com/r/<sub>/top/.rss?t=day` for nba, nrl, AFL, PremierLeague. Send a descriptive User-Agent. If Reddit returns 403/429 from Actions IPs, skip it silently; the pipeline must still run.
  - Yesterday's results and today's fixtures from the researcher's data functions.
- **In-season leagues:** derive from whether each source has fixtures in the next 7 days. Don't hard-code dates.
- Trim each item to headline, source, url and published time. Max 60 items.
- Pass `posted.json` topics from the last 14 days.
- Use the prompt below and save the 8 candidates to `queue.json`.

**researcher.py** (one function per league, cache every response to `data/cache/YYYY-MM-DD/`):

| League | Source | Notes |
|---|---|---|
| NBA | balldontlie, header `Authorization: <key>` | Free tier ~5 req/min, so sleep 12s between calls. Free tier covers teams/players/games; handle 401 on paid endpoints gracefully |
| EPL | football-data.org, header `X-Auth-Token` | 10 req/min; competition code `PL`; standings, matches, scorers |
| AFL | Squiggle `https://api.squiggle.com.au/?q=games;year=YYYY`, `q=standings`, `q=tips` | Set User-Agent `spor2u-media (contact: <Blake's email>)`. Cache hard |
| NRL | No free official API | Use article text from the candidate's source URLs plus `data/nrl_ladder.csv` if present. Do not scrape NRL.com heavily |

For the top 5 candidates, build the fact sheet with the researcher prompt and attach it to the queue item.

✅ **Checkpoint 2:** `python -m agents.pipeline --until research` prints 8 candidates and 5 fact sheets. Show Blake 2 of them.

---

## 4. Phase B — Writer and Editor

- Choose 3 items for the 3 slots: one reel for 07:30, one carousel for 12:30, and one reel or carousel for 19:30. Spread leagues.
- **Reel:** reel prompt, then caption prompt. **Carousel:** carousel prompt, then caption prompt.
- **Editor pass** on every item. If it fails, use `fixed_copy` once and re-check. If it fails again, drop the item and pull the next candidate.
- Caption ends with "Make your pick → link in bio" when there's an upcoming fixture. Hashtags: 3–5, always including `#spor2u`.

✅ **Checkpoint 3:** show Blake the 3 drafts as text.

---

## 5. Phase C — Designer

**Templates must look like the Spor2u app** (https://spor2u.netlify.app). Every post is a shop window for the app.

- **Copy the exact design tokens from the app's own source code**, not from screenshots: colours, gradient, fonts, border radius and shadows. The app session exports them to `src/styles/brand-tokens.json`; if that file doesn't exist yet, ask Blake for the app repo and read its styles. Put the tokens in `templates/brand.css`. Use the same font files (bundle them if they're open-licence).
- **Crowd data (once the app's Phase 5 is live):** the Scout and Researcher can fetch `https://spor2u.netlify.app/api/consensus/<comp>.json` for "what Spor2u players think" stats. Treat any figure flagged as low-sample as unusable.
- **What the app looks like** (8 Dec 2026): 🏆 Spor2u wordmark with the tagline "Predict. Compete. Win."; a royal-blue gradient header; pale lavender-white background; white rounded cards with soft shadows; near-black navy text; blue pill buttons; tab pills (Predict, Leaderboard, Community, H2H, Entries).
- **Carousel:** app-style white card on the lavender background under a blue header bar. The league appears as a tab pill. The stat sits in a big number block. Last slide is a mini "Predict" screen with "Make your pick → link in bio".
- **Reel:** full-bleed blue gradient with white type. The last frame is the mini "Predict" screen.
- **League colours are only a small tag chip.** Defaults, which Blake can change: NBA `#F26B1D`, NRL `#1FA35C`, AFL `#D7263D`, EPL `#7B3FE4`.
- **Calls to action** only for competitions live in the app: NBA 2026-27, NRL 2027 and AFL 2027 once launched. For EPL, use "coming soon to Spor2u" until it opens. Keep the live list in a config file (`live_comps`) so it's one edit to change.
- **Links:** every link to the app carries UTM tags (`utm_source=instagram&utm_medium=<bio|story>&utm_campaign=<item_id>`) so sign-ups can be traced to posts.

**Output:**
- **Carousel:** 6 PNGs at 1080×1350 (`docs/media/<date>/<item_id>/slide_N.png`). Keep JPEG-safe sizes under 8MB.
- **Reel:** 4 frames at 1080×1920, stitched with ffmpeg into an MP4. Settings: H.264, yuv420p, 30fps, each beat 2.5s, gentle zoompan plus 0.3s crossfades, 8–12s total. Add a silent AAC track (`anullsrc`) so the API always accepts it. Also render a cover JPG.

Commit and push the media so GitHub Pages serves it. Instagram fetches from `MEDIA_BASE_URL/...`.

**Cleanup:** delete media folders older than 7 days once their items are posted.

✅ **Checkpoint 4:** Blake opens the 3 posts' images and video via the Pages URLs and approves the look.

---

## 6. Phase D — Telegram approval

**approver.py**
- **Send:** for each item, `sendMediaGroup` (carousel slides) or `sendVideo` (reel). Then a message with the caption, the slot time, and an inline keyboard: `✅ Approve` · `🔁 Redo` · `❌ Drop`, with `callback_data = "<action>:<item_id>"`.
- **Read:** `getUpdates` with the stored offset (save it in `data/tg_offset.json`).
  - On a callback: update the item status (`approved` / `redo` / `dropped`) and `answerCallbackQuery`.
  - Plain-text replies to an item message are stored as redo notes.
- **Redo:** re-run writer → editor → designer for that item with Blake's note, then resend it.
- **Security:** only accept updates whose `chat.id == TELEGRAM_CHAT_ID`.

✅ **Checkpoint 5:** Blake taps buttons on his phone and `queue.json` statuses change.

---

## 7. Phase E — Publisher (Instagram API with Instagram Login, host `graph.instagram.com`)

Pin a current API version in one constant and check Meta's docs for the latest.

- **Image** (not used in v1): `POST /{IG_USER_ID}/media` with `image_url`, `caption`.
- **Carousel:**
  1. For each slide: `POST /{IG_USER_ID}/media` with `image_url`, `is_carousel_item=true`.
  2. `POST /{IG_USER_ID}/media` with `media_type=CAROUSEL`, `children=<ids comma-separated>`, `caption`.
  3. `POST /{IG_USER_ID}/media_publish` with `creation_id`.
- **Reel:**
  1. `POST /{IG_USER_ID}/media` with `media_type=REELS`, `video_url`, `caption`, `cover_url`, `share_to_feed=true`.
  2. Poll `GET /{container_id}?fields=status_code` every 10s until `FINISHED` (fail after 5 min on `ERROR`/`EXPIRED`).
  3. `media_publish`.
- **AI label:** if the API accepts `is_ai_generated` on the container, expose it as a config flag (default `false`, since visuals are templated graphics, not AI imagery). Blake decides.
- **Limits:** before publishing, check `GET /{IG_USER_ID}/content_publishing_limit` and abort if near the cap.
- **Gating:** publish only items with status `approved` whose slot time (Sydney) has passed and that aren't in `posted.json`.
- **After publishing:** record `ig_media_id` and send Blake a Telegram "Posted ✅" with the permalink.
- **On any API error:** Telegram Blake the error text. Never retry more than twice.

✅ **Checkpoint 6:** with `DRY_RUN=false`, publish **one** carousel to @spor2u while Blake watches. Then a reel.

---

## 8. Phase F — Scheduling (GitHub Actions)

Cron is UTC and Sydney shifts between UTC+10 and UTC+11, so **schedule in UTC and gate in code with `zoneinfo("Australia/Sydney")`**.

| Workflow | Cron (UTC) | Does |
|---|---|---|
| `daily.yml` | `0 19 * * *` and `0 20 * * *` | Runs `pipeline.py` only if the Sydney time is 05:00–06:59 and today hasn't run yet (flag in `queue.json`) |
| `tick.yml` | `*/20 * * * *` | `approver.py --read` then `publisher.py`. Fast exit when nothing is due |
| `nightly.yml` | `0 12 * * *` and `0 13 * * *` | `analyst.py` (gate to ~23:00 Sydney). Mondays also send the weekly report to Telegram |

All workflows:
- `permissions: contents: write`
- `concurrency: group: spor2u-state, cancel-in-progress: false`, so state commits never collide
- Commit `data/` and `docs/media` changes with `[skip ci]`
- Cache pip and Playwright browsers
- Add `workflow_dispatch` to each for manual runs

**Note:** GitHub can delay scheduled runs by several minutes, which is fine for these slots. Scheduled workflows in a public repo pause after 60 days without commits; the nightly commit prevents that.

✅ **Checkpoint 7:** trigger `daily.yml` manually. Blake gets the Telegram previews, approves one, and `tick.yml` posts it within 20 minutes of its slot.

---

## 9. Phase G — Analyst (can be tomorrow)

- **Nightly:** for posts from the last 7 days, `GET /{media_id}/insights` (reach, saves, shares, comments, likes, plus views for reels; check the current metric names in Meta's docs, which have changed before). Append to `data/metrics.csv`.
- **Mondays:** run the weekly prompt over last week vs the 4-week baseline, and send the report to Telegram.
- **Token refresh:** monthly workflow `GET https://graph.instagram.com/refresh_access_token?grant_type=ig_refresh_token&access_token=...`. Updating the secret needs a fine-grained PAT with "Secrets: write" on this repo (secret `GH_PAT`, then `gh secret set IG_ACCESS_TOKEN`). If Blake would rather not create a PAT, send him a Telegram reminder 7 days before the 60-day expiry instead.

---

## 10. Prompts (save each to `prompts/`)

### prompts/scout.md
```
You are the Scout for Spor2u, a faceless sports media page for Australian fans
covering NBA, NRL, AFL and EPL. Spor2u is also a free-to-play prediction app.
Today is {date} (Sydney time). Leagues in season: {in_season}.

Headlines and fan posts from the last 18 hours (JSON):
{items}

Topics we posted in the last 14 days:
{recent_topics}

Pick the 8 best story candidates for today. Score each 1-10 on:
- Heat: how much fans are arguing about or sharing it right now
- Aussie angle: Australian players, Sydney-time timing, local rivalries
- Visual potential: can one stat or a 6-slide breakdown tell it
- Spor2u hook: does it lead naturally to a pick, poll or prediction

Rules:
- No rumours from a single unverified source. No injury or personal-life speculation.
- Skip anything we already posted unless there is a real new development.
- Spread picks across the leagues in season; no league gets more than 4.
- At least one candidate must suit the 07:30 "Overnight in 60" recap reel.
- No betting angles (odds, bookmakers, tips framed as bets).

Return JSON only:
[{"id", "league", "headline", "why_now", "angle",
  "format": "reel|carousel", "slot": "am|midday|pm",
  "score", "source_urls": []}]
```

### prompts/researcher.md
```
You are the Researcher for Spor2u. Build a fact sheet a designer can trust.

Story: {candidate_json}
Data we pulled (stats API JSON and article text): {data}

1. List 3-6 facts that prove or explain the story. For each: the claim,
   the number, and the source URL or API field it came from.
2. Choose one "hero stat" that would stop a scroll and say in one line why it matters.
3. Add the context a casual Australian fan needs: who, when (Sydney time), what's next.
4. Anything you cannot confirm from the data above goes in "unverified".
   Never invent a number, quote, score or date.

Return JSON only:
{"hero_stat": {"value", "label", "why"},
 "facts": [{"claim", "number", "source"}],
 "context": "", "next_fixture": "", "unverified": []}
```

### prompts/carousel.md
```
You are the Writer for Spor2u. Voice: confident, data-first, a little cheeky,
Australian spelling, never abusive about players. No betting language.

Fact sheet: {fact_sheet}
{redo_note}

Write a 6-slide carousel, max 18 words per slide:
1. Hook: a bold claim or curiosity gap built on the hero stat
2-5. One fact per slide, building the argument
6. Payoff plus a question fans will answer in the comments

Use only numbers that appear in the fact sheet.
Return JSON: {"slides": [{"title", "body", "stat"}], "alt_text"}
```

### prompts/reel.md
```
Write an 8-12 second text-on-screen reel for Spor2u from this fact sheet:
{fact_sheet}
{redo_note}

- 4 beats, each on screen 2-3 seconds, max 8 words per beat.
- Beat 1 must stop the scroll within 2 seconds: a number or a surprising claim.
- Beat 4 asks "who wins?" or a yes/no question.
Use only numbers in the fact sheet. No betting language.
Return JSON: {"beats": [], "cover_text" (max 5 words), "story_poll": {"question", "options"}}
```

### prompts/caption.md
```
Write an Instagram caption for this Spor2u post: {slides_or_beats}
Upcoming fixture (may be empty): {next_fixture}
- Line 1: the hook in under 12 words.
- 2-3 short lines of context.
- One comment prompt (a question with a clear either/or).
- If there is an upcoming fixture, end with "Make your pick → link in bio".
- 3-5 hashtags: league, the teams involved, #spor2u.
At most two emojis. Australian spelling. No betting language.
Return JSON: {"caption"}
```

### prompts/editor.md
```
You are Spor2u's fact-check editor. Compare the post copy to the fact sheet.
Post: {post_json}
Fact sheet: {fact_sheet}

Fail the post if it has any number, name, score, date or quote not supported
by the fact sheet, anything from the "unverified" list, insults about a player,
or betting language (odds, "lock", "bet", bookmaker names).
Return JSON: {"pass": true|false, "problems": [], "fixed_copy": {...same shape as post...}}
```

### prompts/weekly.md
```
You are Spor2u's analyst. Here are last week's posts with metrics (CSV):
{posts_csv}
And the prior 4 weeks' averages: {baseline}

1. Top 3 and bottom 3 posts by shares-per-reach and saves-per-reach. Why?
2. Which league, format, series and time slot over- or under-performed?
3. Follower growth and profile link taps vs last week.
4. Three specific changes for next week's mix (e.g. "move Hot Take to 12:30").
Keep it to one page. Plain numbers, no hype.
```

---

## 11. Definition of done (today)

- [ ] Secrets set; Pages serving `docs/media`
- [ ] Morning pipeline produces 3 drafts with fact sheets and passes the editor
- [ ] Slides and reels render in the Spor2u template
- [ ] Telegram previews arrive; ✅/🔁/❌ work
- [ ] One carousel and one reel published to @spor2u via the API
- [ ] `daily.yml` and `tick.yml` scheduled; `DRY_RUN=false` only after Blake says so
- [ ] README explains how to change colours, slots, prompts and the NRL ladder CSV

**If something blocks** (Meta app permissions, a token error, a rejected video), stop and tell Blake exactly what the error says and which setting it points to. Don't work around Meta's checks.
