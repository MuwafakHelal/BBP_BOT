"""Telegram message formatting + per-user alert filtering.

All messages use HTML parse mode. Helper functions return
``(text, InlineKeyboardMarkup)`` tuples ready for ``bot.send_message``.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html import escape

from dateutil import parser as date_parser
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

import config
from diff_engine import _money_to_int, make_id

# Max in-scope items to list in a single alert before truncating.
MAX_SCOPE_LINES = 15

# ── filtering ────────────────────────────────────────────────────────
def passes_filters(prog: dict, prefs: dict) -> bool:
    """Whether a program should be delivered to a user given their prefs."""
    platforms = prefs.get("platforms") or []
    if platforms and prog.get("platform") not in platforms:
        return False

    if prefs.get("bounty_only") and not prog.get("offers_bounty"):
        return False

    min_bounty = int(prefs.get("min_bounty") or 0)
    if min_bounty:
        max_known = _money_to_int(prog.get("max_bounty"))
        # Only filter out when we actually know the max and it's below threshold.
        if max_known and max_known < min_bounty:
            return False

    countries = prefs.get("countries") or []
    prog_countries = prog.get("countries") or []
    if countries and prog_countries:
        if not (set(countries) & set(prog_countries)):
            return False

    return True


def watchlist_hit(prog: dict, prefs: dict) -> str | None:
    """Return the first matching watchlist keyword, or None."""
    keywords = prefs.get("keywords") or []
    if not keywords:
        return None
    haystack = " ".join(
        [
            str(prog.get("name", "")),
            str(prog.get("url", "")),
            " ".join(str(t) for t in (prog.get("targets") or [])),
        ]
    ).lower()
    for kw in keywords:
        if kw and kw.lower() in haystack:
            return kw
    return None


# ── building blocks ──────────────────────────────────────────────────
def _icon(platform: str) -> str:
    return config.PLATFORM_ICONS.get(platform, "🔗")


def _reward_value(prog: dict) -> str:
    """The reward as a bare display string (no emoji), for the Details block."""
    if not prog.get("offers_bounty"):
        return "VDP — no bounty"
    lo = str(prog.get("min_bounty") or "").strip()
    hi = str(prog.get("max_bounty") or "").strip()
    if lo and hi:
        return f"{lo} - {hi}"
    if hi:
        return f"up to {hi}"
    if lo:
        return f"from {lo}"
    return "Paid (amount undisclosed)"


def _fmt_date(value: str | None) -> str:
    """Format an ISO timestamp as 'Jun 25, 2026'; default to today (UTC)."""
    if value:
        try:
            return date_parser.parse(value).strftime("%b %d, %Y")
        except (ValueError, OverflowError, TypeError):
            pass
    return datetime.now(timezone.utc).strftime("%b %d, %Y")


def _scope_block(targets: list, title: str) -> list[str]:
    """Render a bulleted, truncated list of in-scope assets."""
    targets = [str(t) for t in (targets or []) if str(t).strip()]
    if not targets:
        return []
    lines = [f"🎯 <b>{title}</b> ({len(targets)}):"]
    for t in targets[:MAX_SCOPE_LINES]:
        lines.append(f"• <code>{escape(t)}</code>")
    remaining = len(targets) - MAX_SCOPE_LINES
    if remaining > 0:
        lines.append(f"…(+{remaining} more)")
    return lines


def _details_block(prog: dict, date_label: str, date_value: str, extra: list[str] | None = None) -> list[str]:
    """Render the '📝 Details' block."""
    lines = [
        "📝 <b>Details</b>",
        f"Platform: {escape(config.platform_label(prog.get('platform', '')))}",
        f"Reward: {escape(_reward_value(prog))}",
    ]
    countries = prog.get("countries") or []
    if countries:
        lines.append(f"Region: {escape(', '.join(c.upper() for c in countries))}")
    for line in (extra or []):
        lines.append(line)
    lines.append(f"{date_label}: {date_value}")
    return lines


def _buttons(pid: str, url: str, recon: bool = False) -> InlineKeyboardMarkup:
    row = [InlineKeyboardButton("⭐ Bookmark", callback_data=f"bm:{pid}")]
    if recon:
        row.append(InlineKeyboardButton("🛰 Recon", callback_data=f"rc:{pid}"))
    return InlineKeyboardMarkup([row])


# ── alert formatters ─────────────────────────────────────────────────
def format_new(prog: dict, priority_kw: str | None = None, enrichment: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    """Format a NEW program alert (one program per message)."""
    pid = prog.get("id") or make_id(prog["url"])
    icon = _icon(prog.get("platform", ""))
    url = str(prog.get("url", ""))

    header = "🚨 <b>WATCHLIST HIT — NEW PROGRAM ADDED</b>" if priority_kw else "🆕 <b>NEW PROGRAM ADDED</b>"
    lines = [header, "🕒 <i>First 24h — low competition</i>"]
    if priority_kw:
        lines.append(f"🔖 matched watch: <code>{escape(priority_kw)}</code>")
    lines += [
        "",
        f"{icon} <b>{escape(str(prog.get('name', 'Unknown')))}</b>",
        f'🔗 <a href="{escape(url)}">{escape(url)}</a>',
        "",
    ]
    scope = _scope_block(prog.get("targets"), "Scope")
    if scope:
        lines += scope + [""]
    lines += _details_block(prog, "Added", _fmt_date(prog.get("launch_date")))
    if enrichment:
        lines += ["", "🤖 <b>AI recon note</b>", escape(enrichment)]

    return "\n".join(lines), _buttons(pid, url, recon=bool(prog.get("targets")))


def format_changed(entry: dict, priority_kw: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    """Format an UPDATED program alert from a diff entry (one per message)."""
    prog = entry["program"]
    pid = prog.get("id") or make_id(prog["url"])
    icon = _icon(prog.get("platform", ""))
    url = str(prog.get("url", ""))

    # Pick the most salient headline for the change.
    if priority_kw:
        header = "🚨 <b>WATCHLIST HIT — UPDATED</b>"
    elif entry.get("new_scope"):
        header = "🎯 <b>NEW SCOPE ADDED</b>"
    elif entry.get("bounty_raise"):
        header = "📈 <b>BOUNTY RAISED</b>"
    elif entry.get("became_bounty"):
        header = "💰 <b>NOW PAYING BOUNTY</b>"
    else:
        header = "🔄 <b>PROGRAM UPDATED</b>"

    lines = [header]
    if priority_kw:
        lines.append(f"🔖 matched watch: <code>{escape(priority_kw)}</code>")
    lines += [
        "",
        f"{icon} <b>{escape(str(prog.get('name', 'Unknown')))}</b>",
        f'🔗 <a href="{escape(url)}">{escape(url)}</a>',
        "",
    ]

    # Show exactly which assets were added, when we know them.
    added = _scope_block(entry.get("added_targets"), "Scope added/updated")
    if added:
        lines += added + [""]

    # Reward change line for the details block.
    extra = []
    if entry.get("bounty_raise"):
        extra.append(f"Reward change: ${entry.get('old_max', 0):,} → ${entry.get('new_max', 0):,}")
    summary = " · ".join(entry.get("changes") or ["updated"])
    extra.append(f"Change: {escape(summary)}")

    lines += _details_block(prog, "Updated", _fmt_date(None), extra=extra)
    return "\n".join(lines), _buttons(pid, url, recon=bool(prog.get("targets")))


def format_external(entry: dict) -> tuple[str, InlineKeyboardMarkup]:
    """Format an EXTERNAL (dork) find alert."""
    pid = make_id(entry.get("url", ""))
    verified = entry.get("verified")
    verify_line = "✅ security.txt confirmed" if verified else "⚠️ unverified"
    lines = [
        "🌐 <b>EXTERNAL PROGRAM FOUND</b>",
        "",
        f"🔎 {escape(str(entry.get('title') or entry.get('url', '')))}",
        f'🔗 <a href="{escape(str(entry.get("url", "")))}">{escape(str(entry.get("url", "")))}</a>',
        f"🧭 Matched: <code>{escape(str(entry.get('matched_dork', '')))}</code>",
        verify_line,
    ]
    return "\n".join(lines), _buttons(pid, entry.get("url", ""), recon=False)


def format_program_line(prog: dict, index: int | None = None) -> str:
    """Compact one-liner for /latest and /search listings."""
    icon = _icon(prog.get("platform", ""))
    prefix = f"{index}. " if index is not None else ""
    bounty = ""
    if prog.get("offers_bounty"):
        hi = prog.get("max_bounty")
        bounty = f" · 💰{escape(str(hi))}" if hi else " · 💰"
    else:
        bounty = " · 📋VDP"
    return (
        f"{prefix}{icon} <a href=\"{escape(str(prog.get('url', '')))}\">"
        f"{escape(str(prog.get('name', 'Unknown')))}</a>"
        f" ({escape(str(prog.get('platform', '')))}{bounty})"
    )
