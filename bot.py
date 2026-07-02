"""Entry point + Telegram command/callback handlers for bounty-hunter-bot."""

from __future__ import annotations

import asyncio
import io
import logging
import time

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

import config
import formatter
from db import START_TIME, db
from diff_engine import make_id
from scheduler import BountyScheduler

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("bot")

# Platforms offered as toggles in the /filter keyboard.
FILTER_PLATFORMS = [
    "hackerone", "bugcrowd", "intigriti", "yeswehack",
    "hackenproof", "chaos", "diodb", "firebounty",
]


# ── helpers ──────────────────────────────────────────────────────────
async def _register(update: Update) -> str:
    """Ensure the chat has a prefs row (registers it as a subscriber)."""
    chat_id = str(update.effective_chat.id)
    await db.set_prefs(chat_id)  # INSERT OR IGNORE inside
    return chat_id


async def _reply(update: Update, text: str, markup=None) -> None:
    await update.effective_message.reply_text(
        text,
        parse_mode=ParseMode.HTML,
        reply_markup=markup,
        disable_web_page_preview=True,
    )


def _scheduler(context: ContextTypes.DEFAULT_TYPE) -> BountyScheduler:
    return context.application.bot_data["scheduler"]


# ── commands ─────────────────────────────────────────────────────────
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    text = (
        "👋 <b>Bug Bounty Program Hunter</b>\n\n"
        "I track the <b>newest</b> bug bounty &amp; VDP programs worldwide across "
        "HackerOne, Bugcrowd, Intigriti, YesWeHack, HackenProof and more — plus "
        "self-hosted programs found via search dorks.\n\n"
        "I alert you on:\n"
        "🆕 brand-new programs (first-24h tag)\n"
        "🎯 new scope added to existing programs\n"
        "📈 raised bounties\n"
        "🚨 watchlist keyword matches (bypass mute)\n\n"
        "Use /help for all commands, /filter to tune what you see."
    )
    await _reply(update, text)


async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    text = (
        "<b>Commands</b>\n"
        "/latest [platform] — 10 most recent programs\n"
        "/new — force a platform refresh + diff now\n"
        "/dorks — force an external dork sweep\n"
        "/platforms — tracked platforms + counts\n"
        "/filter — toggle platforms &amp; bounty-only\n"
        "/country us,de,tr — filter by country TLDs\n"
        "/minbounty 500 — only alert if max ≥ n\n"
        "/watch crypto,api,vpn — priority watchlist\n"
        "/search &lt;query&gt; — search stored programs\n"
        "/bookmarks — list saved programs\n"
        "/unbookmark &lt;id&gt; — remove a bookmark\n"
        "/mute /unmute — pause / resume alerts\n"
        "/status — uptime, totals, last refresh\n"
        "/help — this message"
    )
    await _reply(update, text)


async def cmd_latest(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    platform = context.args[0].lower() if context.args else None
    progs = await db.latest_programs(limit=10, platform=platform)
    if not progs:
        await _reply(update, "No programs stored yet. Try /new to refresh.")
        return
    header = f"🆕 <b>Latest{' · ' + platform if platform else ''}</b>\n"
    lines = [formatter.format_program_line(p, i + 1) for i, p in enumerate(progs)]
    await _reply(update, header + "\n".join(lines))


async def cmd_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    await _reply(update, "🔄 Refreshing platform feeds… (alerts will follow)")
    added, changed = await _scheduler(context).refresh_platforms(manual=True)
    await _reply(update, f"✅ Done — {added} new, {changed} updated.")


async def cmd_dorks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    if not config.search_backend():
        await _reply(update, "⚠️ No search API key configured (SERPER/GOOGLE_CSE/BING). Dork engine disabled.")
        return
    await _reply(update, "🌐 Running external dork sweep… this can take a while.")
    finds = await _scheduler(context).run_dork_sweep(manual=True)
    await _reply(update, f"✅ Sweep done — {len(finds)} new external finds.")


async def cmd_platforms(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    counts = await db.platform_counts()
    if not counts:
        await _reply(update, "No data yet. Try /new.")
        return
    lines = ["📡 <b>Tracked platforms</b>"]
    for platform, count in counts.items():
        icon = config.PLATFORM_ICONS.get(platform, "🔗")
        lines.append(f"{icon} {platform}: <b>{count}</b>")
    lines.append(f"\nTotal: <b>{sum(counts.values())}</b>")
    await _reply(update, "\n".join(lines))


def _build_filter_keyboard(prefs: dict) -> InlineKeyboardMarkup:
    selected = set(prefs.get("platforms") or [])
    rows = []
    row = []
    for platform in FILTER_PLATFORMS:
        mark = "✅" if (not selected or platform in selected) else "⬜"
        row.append(InlineKeyboardButton(f"{mark} {platform}", callback_data=f"filter_toggle:platform:{platform}"))
        if len(row) == 2:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    bounty_mark = "✅" if prefs.get("bounty_only") else "⬜"
    rows.append([InlineKeyboardButton(f"{bounty_mark} bounty-only (hide VDPs)", callback_data="filter_toggle:bounty_only:_")])
    return InlineKeyboardMarkup(rows)


async def cmd_filter(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    prefs = await db.get_prefs(chat_id)
    text = "🎛 <b>Filter</b>\nTap to toggle. All-selected == no filter (everything).\n"
    await _reply(update, text, _build_filter_keyboard(prefs))


async def cmd_country(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    if not context.args:
        prefs = await db.get_prefs(chat_id)
        current = ", ".join(prefs.get("countries") or []) or "global (all)"
        await _reply(update, f"🌍 Current country filter: <b>{current}</b>\nUse <code>/country us,de,tr</code> or <code>/country all</code> to reset.")
        return
    raw = " ".join(context.args).replace(" ", "")
    if raw.lower() in ("all", "clear", "global", "none"):
        await db.set_prefs(chat_id, countries=[])
        await _reply(update, "🌍 Country filter cleared — hunting globally.")
        return
    codes = [c for c in raw.split(",") if c]
    await db.set_prefs(chat_id, countries=codes)
    await _reply(update, f"🌍 Country filter set: <b>{', '.join(codes)}</b>")


async def cmd_minbounty(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    if not context.args:
        prefs = await db.get_prefs(chat_id)
        await _reply(update, f"💰 Current min bounty: <b>{prefs.get('min_bounty', 0)}</b>\nUse <code>/minbounty 500</code>.")
        return
    try:
        value = max(0, int(context.args[0].replace(",", "").replace("$", "")))
    except ValueError:
        await _reply(update, "Usage: <code>/minbounty 500</code>")
        return
    await db.set_prefs(chat_id, min_bounty=value)
    await _reply(update, f"💰 Min bounty threshold set to <b>${value:,}</b>. (Programs with unknown max are still shown.)")


async def cmd_watch(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    if not context.args:
        prefs = await db.get_prefs(chat_id)
        current = ", ".join(prefs.get("keywords") or []) or "(none)"
        await _reply(update, f"🚨 Watchlist: <b>{current}</b>\nUse <code>/watch crypto,api,vpn</code> or <code>/watch clear</code>.")
        return
    raw = " ".join(context.args)
    if raw.strip().lower() in ("clear", "none", "reset"):
        await db.set_prefs(chat_id, keywords=[])
        await _reply(update, "🚨 Watchlist cleared.")
        return
    keywords = [k.strip() for k in raw.split(",") if k.strip()]
    await db.set_prefs(chat_id, keywords=keywords)
    await _reply(update, f"🚨 Watchlist set: <b>{', '.join(keywords)}</b>\nMatches bypass mute and are tagged priority.")


async def cmd_search(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    if not context.args:
        await _reply(update, "Usage: <code>/search &lt;query&gt;</code>")
        return
    query = " ".join(context.args)
    progs = await db.search_programs(query, limit=15)
    if not progs:
        await _reply(update, f"No matches for <b>{query}</b>.")
        return
    lines = [f"🔎 <b>Results for {query}</b>"]
    lines += [formatter.format_program_line(p, i + 1) for i, p in enumerate(progs)]
    await _reply(update, "\n".join(lines))


async def cmd_bookmarks(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    marks = await db.get_bookmarks(chat_id)
    if not marks:
        await _reply(update, "⭐ No bookmarks yet. Tap ⭐ on any alert to save it.")
        return
    lines = ["⭐ <b>Bookmarks</b>"]
    for m in marks:
        icon = config.PLATFORM_ICONS.get(m.get("platform", ""), "🔗")
        lines.append(f"[{m['id']}] {icon} <a href=\"{m['url']}\">{m['name']}</a>")
    lines.append("\nRemove with <code>/unbookmark &lt;id&gt;</code>")
    await _reply(update, "\n".join(lines))


async def cmd_unbookmark(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    if not context.args or not context.args[0].isdigit():
        await _reply(update, "Usage: <code>/unbookmark &lt;id&gt;</code> (see /bookmarks)")
        return
    ok = await db.remove_bookmark(chat_id, int(context.args[0]))
    await _reply(update, "🗑 Removed." if ok else "Not found.")


async def cmd_mute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    await db.set_prefs(chat_id, muted=True)
    await _reply(update, "🔇 Muted. Watchlist (🚨) alerts still come through. /unmute to resume.")


async def cmd_unmute(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = await _register(update)
    await db.set_prefs(chat_id, muted=False)
    await _reply(update, "🔔 Unmuted — alerts resumed.")


async def cmd_status(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _register(update)
    counts = await db.platform_counts()
    total = sum(counts.values())
    uptime = int(time.time() - START_TIME)
    h, rem = divmod(uptime, 3600)
    m, s = divmod(rem, 60)
    last_refresh = context.application.bot_data.get("last_refresh")
    last_txt = last_refresh.strftime("%Y-%m-%d %H:%M UTC") if last_refresh else "not yet"
    backend = config.search_backend() or "none"
    lines = [
        "📟 <b>Status</b>",
        f"⏱ Uptime: {h}h {m}m {s}s",
        f"📦 Programs: <b>{total}</b>",
        f"🕒 Last refresh: {last_txt}",
        f"🔍 Dork backend: {backend}",
        f"🤖 AI enrichment: {'on' if config.ANTHROPIC_API_KEY else 'off'}",
    ]
    await _reply(update, "\n".join(lines))


# ── callbacks ────────────────────────────────────────────────────────
async def on_bookmark(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = str(query.message.chat.id)
    await db.set_prefs(chat_id)
    pid = query.data.split(":", 1)[1]
    prog = await db.get_program(pid)
    if prog:
        added = await db.add_bookmark(chat_id, prog["url"], prog.get("name", prog["url"]), prog.get("platform", ""))
    else:
        # Likely an external find — recover url from the message link.
        url = _url_from_message(query) or pid
        added = await db.add_bookmark(chat_id, url, url, "external")
    await query.answer("⭐ Bookmarked!" if added else "Already bookmarked.")


async def on_recon(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    pid = query.data.split(":", 1)[1]
    prog = await db.get_program(pid)
    if not prog or not prog.get("targets"):
        await query.answer("No in-scope targets stored for this program.", show_alert=True)
        return
    await query.answer("📤 Exporting scope…")
    targets = prog["targets"]
    body = "\n".join(str(t) for t in targets) + "\n"
    buf = io.BytesIO(body.encode("utf-8"))
    safe_name = "".join(c for c in prog.get("name", "program") if c.isalnum() or c in "-_") or "program"
    buf.name = f"scope_{safe_name}.txt"
    await context.bot.send_document(
        chat_id=query.message.chat.id,
        document=buf,
        filename=buf.name,
        caption=(
            f"🛰 In-scope targets for <b>{prog.get('name')}</b> ({len(targets)}).\n"
            "Ready for: <code>subfinder -dL scope.txt | httpx</code>"
        ),
        parse_mode=ParseMode.HTML,
    )


async def on_filter_toggle(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    chat_id = str(query.message.chat.id)
    _, field, value = query.data.split(":", 2)
    prefs = await db.get_prefs(chat_id)

    if field == "platform":
        selected = set(prefs.get("platforms") or [])
        # Empty means "all"; first tap materializes the full set to toggle from.
        if not selected:
            selected = set(FILTER_PLATFORMS)
        if value in selected:
            selected.discard(value)
        else:
            selected.add(value)
        # If everything is selected again, store empty (== all) for clarity.
        new_val = [] if selected == set(FILTER_PLATFORMS) else list(selected)
        await db.set_prefs(chat_id, platforms=new_val)
    elif field == "bounty_only":
        await db.set_prefs(chat_id, bounty_only=not prefs.get("bounty_only"))

    prefs = await db.get_prefs(chat_id)
    try:
        await query.edit_message_reply_markup(reply_markup=_build_filter_keyboard(prefs))
    except Exception:  # message unchanged / too old — ignore
        pass
    await query.answer("Updated.")


def _url_from_message(query) -> str | None:
    """Best-effort extraction of the first hyperlink in a message's entities."""
    msg = query.message
    for entity in (msg.entities or []) + (msg.caption_entities or []):
        if entity.type == "text_link" and entity.url:
            return entity.url
    return None


# ── bootstrap ────────────────────────────────────────────────────────
async def _post_init(application: Application) -> None:
    """Runs once after the Application is initialized: DB, scheduler, seeding."""
    await db.init()
    if config.CHAT_ID:
        await db.set_prefs(config.CHAT_ID)  # register the default feed

    scheduler = BountyScheduler(application)
    application.bot_data["scheduler"] = scheduler
    scheduler.start()

    # Kick off an immediate first refresh (silent seed on empty DB).
    asyncio.create_task(scheduler.refresh_platforms(manual=False))
    log.info("post_init complete")


async def _post_shutdown(application: Application) -> None:
    scheduler = application.bot_data.get("scheduler")
    if scheduler:
        scheduler.shutdown()


def main() -> None:
    if not config.TELEGRAM_TOKEN:
        raise SystemExit("TELEGRAM_TOKEN is not set — copy .env.example to .env and fill it in.")

    application = (
        Application.builder()
        .token(config.TELEGRAM_TOKEN)
        .post_init(_post_init)
        .post_shutdown(_post_shutdown)
        .build()
    )

    handlers = [
        CommandHandler("start", cmd_start),
        CommandHandler("help", cmd_help),
        CommandHandler("latest", cmd_latest),
        CommandHandler("new", cmd_new),
        CommandHandler("dorks", cmd_dorks),
        CommandHandler("platforms", cmd_platforms),
        CommandHandler("filter", cmd_filter),
        CommandHandler("country", cmd_country),
        CommandHandler("minbounty", cmd_minbounty),
        CommandHandler("watch", cmd_watch),
        CommandHandler("search", cmd_search),
        CommandHandler("bookmarks", cmd_bookmarks),
        CommandHandler("unbookmark", cmd_unbookmark),
        CommandHandler("mute", cmd_mute),
        CommandHandler("unmute", cmd_unmute),
        CommandHandler("status", cmd_status),
    ]
    for handler in handlers:
        application.add_handler(handler)

    application.add_handler(CallbackQueryHandler(on_bookmark, pattern=r"^bm:"))
    application.add_handler(CallbackQueryHandler(on_recon, pattern=r"^rc:"))
    application.add_handler(CallbackQueryHandler(on_filter_toggle, pattern=r"^filter_toggle:"))

    log.info("bounty-hunter-bot starting…")
    application.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
