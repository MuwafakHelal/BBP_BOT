"""Optional AI enrichment via the Anthropic Claude API.

When ``ANTHROPIC_API_KEY`` is set, :func:`enrich_program` produces a short scope
summary plus a suggested attack-surface angle for a new program. All failures
degrade gracefully to ``None`` so enrichment never blocks or breaks an alert.
"""

from __future__ import annotations

import asyncio
import logging

import aiohttp

import config

log = logging.getLogger("ai")

_API_URL = "https://api.anthropic.com/v1/messages"
_SYSTEM = (
    "You are a bug bounty recon assistant. Given a program's name and in-scope "
    "assets, reply in at most 3 short lines: (1) one-line summary of the scope, "
    "(2) the most promising attack surface to probe first, (3) one recon tip. "
    "Be concise and practical. No preamble."
)


def enabled() -> bool:
    """Whether AI enrichment is configured."""
    return bool(config.ANTHROPIC_API_KEY)


async def enrich_program(session: aiohttp.ClientSession, prog: dict) -> str | None:
    """Return a short Claude-generated scope/attack-surface note, or None."""
    if not enabled():
        return None

    targets = prog.get("targets") or []
    scope_text = ", ".join(str(t) for t in targets[:40]) or "(no scope assets listed)"
    user_prompt = (
        f"Program: {prog.get('name')}\n"
        f"Platform: {prog.get('platform')}\n"
        f"Offers bounty: {prog.get('offers_bounty')}\n"
        f"In-scope assets: {scope_text}"
    )
    headers = {
        "x-api-key": config.ANTHROPIC_API_KEY,
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    payload = {
        "model": config.ANTHROPIC_MODEL,
        "max_tokens": 300,
        "system": _SYSTEM,
        "messages": [{"role": "user", "content": user_prompt}],
    }
    try:
        async with session.post(
            _API_URL, headers=headers, json=payload,
            timeout=aiohttp.ClientTimeout(total=40),
        ) as resp:
            if resp.status != 200:
                log.warning("anthropic HTTP %s", resp.status)
                return None
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("anthropic error: %s", exc)
        return None

    try:
        parts = [b.get("text", "") for b in data.get("content", []) if b.get("type") == "text"]
        text = "".join(parts).strip()
        return text or None
    except (AttributeError, TypeError):
        return None
