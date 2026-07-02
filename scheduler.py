"""APScheduler jobs: platform refresh, dork sweeps and the daily digest.

The scheduler owns the orchestration: fetch every source concurrently, dedupe
across sources by normalized URL, diff against the store, then fan out filtered
alerts to each subscriber honoring their prefs, mute state and watchlist.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import aiohttp
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.interval import IntervalTrigger
from telegram.constants import ParseMode
from telegram.error import RetryAfter, TelegramError

import ai
import config
import formatter
from db import db
from diff_engine import normalize_url
from sources import bounty_targets, cantina, chaos, diodb, dorks, firebounty

log = logging.getLogger("scheduler")

# Source modules that expose ``async def fetch(session) -> list[dict]``.
FEED_SOURCES = (bounty_targets, cantina, chaos, diodb, firebounty)


def _priority(prog: dict) -> int:
    return config.PLATFORM_PRIORITY.get(prog.get("platform", ""), 99)


class BountyScheduler:
    """Wraps AsyncIOScheduler and holds a reference to the Telegram app."""

    def __init__(self, application) -> None:
        self.app = application
        self.scheduler = AsyncIOScheduler(timezone="UTC")

    # ── lifecycle ────────────────────────────────────────────────────
    def start(self) -> None:
        """Register jobs and start the scheduler."""
        self.scheduler.add_job(
            self.refresh_platforms,
            IntervalTrigger(minutes=config.POLL_INTERVAL_MINUTES),
            id="refresh_platforms",
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self.run_dork_sweep,
            IntervalTrigger(hours=config.DORK_INTERVAL_HOURS),
            id="dork_sweep",
            max_instances=1,
            coalesce=True,
        )
        self.scheduler.add_job(
            self.daily_digest,
            CronTrigger(hour=config.DIGEST_HOUR_UTC, minute=0),
            id="daily_digest",
        )
        self.scheduler.start()
        log.info(
            "scheduler started: refresh=%dm dork=%dh digest=%02d:00 UTC",
            config.POLL_INTERVAL_MINUTES, config.DORK_INTERVAL_HOURS, config.DIGEST_HOUR_UTC,
        )

    def shutdown(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)

    # ── aggregation ──────────────────────────────────────────────────
    async def _gather_programs(self, session: aiohttp.ClientSession) -> list[dict]:
        """Fetch every feed source concurrently and dedupe by normalized URL."""
        results = await asyncio.gather(
            *(src.fetch(session) for src in FEED_SOURCES),
            return_exceptions=True,
        )
        combined: dict[str, dict] = {}
        for res in results:
            if isinstance(res, Exception):
                log.warning("source failed: %s", res)
                continue
            for prog in res:
                key = normalize_url(prog.get("url", ""))
                if not key:
                    continue
                # Upgrade the platform label based on the URL host (e.g. a
                # chaos-listed hackenproof.com URL becomes platform "hackenproof").
                prog["platform"] = config.classify_platform(prog.get("url", ""), prog.get("platform", ""))
                existing = combined.get(key)
                if existing is None or _priority(prog) < _priority(existing):
                    combined[key] = prog
        log.info("aggregated %d unique programs", len(combined))
        return list(combined.values())

    # ── jobs ─────────────────────────────────────────────────────────
    async def refresh_platforms(self, manual: bool = False) -> tuple[int, int]:
        """Refresh all feeds, diff, and broadcast alerts. Returns (added, changed)."""
        log.info("refresh_platforms start (manual=%s)", manual)
        was_empty = (await db.count_programs()) == 0

        async with aiohttp.ClientSession() as session:
            programs = await self._gather_programs(session)
            if not programs:
                log.warning("no programs fetched; skipping diff")
                return (0, 0)

            added, changed = await db.diff_snapshot(programs)

            if was_empty:
                log.info("first run: seeded %d programs silently", len(programs))
                return (0, 0)

            # Cap the flood.
            added = added[: config.MAX_ALERTS_PER_CYCLE]
            changed = changed[: config.MAX_ALERTS_PER_CYCLE]

            enrichments = await self._build_enrichments(session, added)

        await self._broadcast_program_alerts(added, changed, enrichments)
        self.app.bot_data["last_refresh"] = datetime.now(timezone.utc)
        log.info("refresh_platforms done: +%d new, ~%d changed", len(added), len(changed))
        return (len(added), len(changed))

    async def _build_enrichments(self, session: aiohttp.ClientSession, added: list[dict]) -> dict:
        """Precompute AI notes for a bounded number of new programs."""
        if not ai.enabled():
            return {}
        enrichments: dict[str, str] = {}
        for prog in added[:10]:  # cap cost per cycle
            note = await ai.enrich_program(session, prog)
            if note:
                enrichments[prog.get("id", "")] = note
        return enrichments

    async def run_dork_sweep(self, manual: bool = False) -> list[dict]:
        """Run an external-program dork sweep and broadcast new finds."""
        log.info("dork_sweep start (manual=%s)", manual)
        async with aiohttp.ClientSession() as session:
            finds = await dorks.run(session, db)
        finds = finds[: config.MAX_ALERTS_PER_CYCLE]
        await self._broadcast_external(finds)
        return finds

    async def daily_digest(self) -> None:
        """Send a per-platform count summary + today's newest programs."""
        counts = await db.platform_counts()
        total = sum(counts.values())
        latest = await db.latest_programs(limit=5)
        lines = ["📊 <b>Daily Bounty Digest</b>", f"Tracking <b>{total}</b> programs.", ""]
        for platform, count in counts.items():
            icon = config.PLATFORM_ICONS.get(platform, "🔗")
            lines.append(f"{icon} {platform}: {count}")
        if latest:
            lines += ["", "🆕 <b>Recently added</b>"]
            lines += [formatter.format_program_line(p, i + 1) for i, p in enumerate(latest)]
        text = "\n".join(lines)

        for chat_id in await db.all_chat_ids():
            prefs = await db.get_prefs(chat_id)
            if prefs.get("muted"):
                continue
            await self._send(chat_id, text, None)

    # ── broadcasting ─────────────────────────────────────────────────
    async def _broadcast_program_alerts(self, added: list[dict], changed: list[dict], enrichments: dict) -> None:
        chat_ids = await db.all_chat_ids()
        if not chat_ids:
            return
        for chat_id in chat_ids:
            prefs = await db.get_prefs(chat_id)
            sent = 0
            for prog in added:
                if sent >= config.MAX_ALERTS_PER_CYCLE:
                    break
                hit = formatter.watchlist_hit(prog, prefs)
                # Muted users still get watchlist (priority) alerts.
                if prefs.get("muted") and not hit:
                    continue
                if not hit and not formatter.passes_filters(prog, prefs):
                    continue
                note = enrichments.get(prog.get("id", ""))
                text, markup = formatter.format_new(prog, priority_kw=hit, enrichment=note)
                if await self._send(chat_id, text, markup):
                    sent += 1
            for entry in changed:
                if sent >= config.MAX_ALERTS_PER_CYCLE:
                    break
                prog = entry["program"]
                hit = formatter.watchlist_hit(prog, prefs)
                if prefs.get("muted") and not hit:
                    continue
                if not hit and not formatter.passes_filters(prog, prefs):
                    continue
                text, markup = formatter.format_changed(entry, priority_kw=hit)
                if await self._send(chat_id, text, markup):
                    sent += 1

    async def _broadcast_external(self, finds: list[dict]) -> None:
        chat_ids = await db.all_chat_ids()
        for chat_id in chat_ids:
            prefs = await db.get_prefs(chat_id)
            if prefs.get("muted"):
                continue
            sent = 0
            for entry in finds:
                if sent >= config.MAX_ALERTS_PER_CYCLE:
                    break
                text, markup = formatter.format_external(entry)
                if await self._send(chat_id, text, markup):
                    sent += 1

    async def _send(self, chat_id: str, text: str, markup) -> bool:
        """Send one message, honoring Telegram 429 retry_after. Returns success."""
        for attempt in range(3):
            try:
                await self.app.bot.send_message(
                    chat_id=chat_id,
                    text=text,
                    parse_mode=ParseMode.HTML,
                    reply_markup=markup,
                    disable_web_page_preview=True,
                )
                await asyncio.sleep(config.SEND_DELAY_SECONDS)
                return True
            except RetryAfter as exc:
                log.warning("429 for %s, sleeping %.1fs", chat_id, exc.retry_after)
                await asyncio.sleep(exc.retry_after + 0.5)
            except TelegramError as exc:
                log.warning("send to %s failed: %s", chat_id, exc)
                return False
        return False
