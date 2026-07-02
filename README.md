# 🐛 Bug Bounty Program Hunter — Telegram Bot

An async Python Telegram bot that discovers the **newest** bug bounty & VDP
programs across every major platform worldwide, detects when a program is newly
added or updated (new scope / raised bounty), and finds **external / self-hosted**
programs via search-engine dorks — then pushes clean, filterable alerts to Telegram.

## Why feeds, not scraping

HackerOne / Bugcrowd / Intigriti / YesWeHack directories are JS-rendered and
anti-bot protected, so direct scrapers break constantly. This bot instead
consumes the community-maintained aggregated data feeds that already pull from
those platforms and refresh hourly. It's the single biggest reliability win.

## Features

- **All major platforms** via [arkadiyt/bounty-targets-data](https://github.com/arkadiyt/bounty-targets-data)
  (HackerOne, Bugcrowd, Intigriti, YesWeHack, Federacy), the [Cantina](https://cantina.xyz)
  public API (web3 competitions & bounties), the ProjectDiscovery chaos list,
  disclose.io VDP directory and FireBounty.
- **URL-based platform reclassification** — programs surfacing inside the aggregated
  feeds get their *real* platform label (HackenProof, Immunefi, CertiK, Code4rena,
  Inspectiv, Standoff365, Open Bug Bounty, …) based on their host, with matching icons.
- **One program per message**, each with the in-scope assets listed and a
  `📝 Details` block (platform · reward · added/updated date).
- **Fingerprint diffing** — only alerts on genuine changes, never every refresh.
- **New-scope & bounty-raise alerts** — flags the most lucrative moments to jump in.
- **"First 24h" tag** on brand-new programs (low competition).
- **Watchlist priority alerts** — keywords like `crypto`, `api`, `vpn` are tagged
  🚨 urgent and bypass mute.
- **Country / region filters** and a **min-bounty threshold** per user.
- **External program discovery** via dorks + a real search API, with an optional
  `security.txt` auto-verifier.
- **AI enrichment** (Anthropic Claude, optional) — auto scope summary + attack-surface angle.
- **Recon handoff** — one-tap export of a program's in-scope domains as a `.txt`
  file, ready for `subfinder`/`httpx`.
- **Silent first-run seeding** — no day-one message flood.

## Setup

1. **Create a bot**: talk to [@BotFather](https://t.me/BotFather) → `/newbot` → copy the token.
2. **Get your chat id**: talk to [@userinfobot](https://t.me/userinfobot).
3. **Pick a search backend** for the dork engine (optional but recommended) — set
   exactly one of: `SERPER_API_KEY` (easiest, [serper.dev](https://serper.dev)),
   `GOOGLE_CSE_KEY` + `GOOGLE_CSE_CX`, or `BING_API_KEY`.
4. **Configure**:
   ```bash
   cp .env.example .env
   # edit .env — set TELEGRAM_TOKEN, CHAT_ID, and (optionally) a search key + ANTHROPIC_API_KEY
   ```
5. **Install & run**:
   ```bash
   python -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   python bot.py
   ```

> On the first run the bot **silently seeds** its database from the feeds (no alert
> flood). Subsequent refreshes alert only on new/changed programs.

## Docker

```bash
docker build -t bounty-hunter-bot .
docker run -d --name bounty-hunter-bot \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  bounty-hunter-bot
```

The SQLite database persists in the mounted `data/` volume.

## Commands

| Command | Description |
|---------|-------------|
| `/start` | Welcome + what the bot tracks |
| `/latest [platform]` | 10 most recently added programs (optionally one platform) |
| `/new` | Force an immediate platform refresh + diff |
| `/dorks` | Force an external dork sweep, report new finds |
| `/platforms` | List tracked platforms + program counts |
| `/filter` | Inline keyboard to toggle platforms & bounty-only |
| `/country us,de,tr` | Only alert for given country TLDs (`/country all` to reset) |
| `/minbounty 500` | Only alert if max bounty ≥ n |
| `/watch crypto,api,vpn` | Watchlist → 🚨 priority alert on match (bypasses mute) |
| `/search <query>` | Search stored programs by name/url |
| `/bookmarks` | List saved programs |
| `/unbookmark <id>` | Remove a bookmark |
| `/mute` / `/unmute` | Pause / resume alerts |
| `/status` | Uptime, totals per platform, last refresh time |
| `/help` | All commands |

Every alert carries a `⭐ Bookmark` button; programs with known scope also get a
`🛰 Recon` button that exports the in-scope targets as a file.

## Data sources & refresh cadence

| Source | What it provides | Cadence |
|--------|------------------|---------|
| arkadiyt/bounty-targets-data | H1, Bugcrowd, Intigriti, YesWeHack, Federacy | every 60 min |
| cantina.xyz public API | web3 competitions & bounties | every 60 min |
| projectdiscovery/public-bugbounty-programs | curated public list (also feeds HackenProof/Immunefi/… via host reclassification) | every 60 min |
| disclose/diodb | self-hosted VDP directory | every 60 min |
| firebounty.com | aggregator (JSON export → HTML fallback) | every 60 min |
| Dork engine (Serper / Google CSE / Bing) | external / self-hosted programs | every 12 h |
| Daily digest | per-platform totals + recent programs | 08:00 UTC |

Programs appearing in multiple sources are deduplicated by normalized URL, keeping
the highest-priority platform. Intervals are configurable via `.env`.

## Ethics & legal

The dork discovery feature only **discovers and links** publicly listed programs.
It never tests, scans, logs into, or otherwise interacts with target systems — the
only request it makes to a discovered host is a single GET of the public
`/.well-known/security.txt` file to confirm a program exists. Always read and
follow each program's scope and rules of engagement before doing any testing.
# BBP_BOT
