"""Fetcher for arkadiyt/bounty-targets-data.

This single repo provides hourly-refreshed dumps for HackerOne, Bugcrowd,
Intigriti, YesWeHack and HackenProof. The per-platform JSON schemas differ, so
each is normalized separately but defensively (key names have shifted over time).
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import aiohttp

import config
from sources import fetch_json

log = logging.getLogger("sources.bounty_targets")


def _extract_targets(entry: dict) -> list[str]:
    """Pull in-scope asset identifiers from a program entry, best-effort."""
    targets = entry.get("targets") or {}
    in_scope = []
    if isinstance(targets, dict):
        in_scope = targets.get("in_scope") or []
    elif isinstance(targets, list):
        in_scope = targets
    out: list[str] = []
    for item in in_scope:
        if isinstance(item, str):
            out.append(item)
            continue
        if isinstance(item, dict):
            for key in ("asset_identifier", "target", "endpoint", "identifier", "asset", "name"):
                val = item.get(key)
                if val:
                    out.append(str(val))
                    break
    return out


def _money(value: Any) -> str:
    """Render a bounty value (number or {value,currency}) as a display string."""
    if value in (None, "", 0, "0"):
        return ""
    if isinstance(value, dict):
        amount = value.get("value") or value.get("amount")
        currency = value.get("currency") or "$"
        if not amount:
            return ""
        symbol = "$" if currency in ("USD", "$", None) else f"{currency} "
        return f"{symbol}{amount}"
    if isinstance(value, (int, float)):
        return f"${int(value):,}"
    return str(value)


def _norm_hackerone(entry: dict) -> Optional[dict]:
    url = entry.get("url") or (f"https://hackerone.com/{entry['handle']}" if entry.get("handle") else None)
    if not url:
        return None
    targets = _extract_targets(entry)
    return {
        "platform": "hackerone",
        "name": entry.get("name") or entry.get("handle") or url,
        "url": url,
        "offers_bounty": bool(entry.get("offers_bounties")),
        "min_bounty": "",
        "max_bounty": "",
        "scope_count": len(targets),
        "countries": [],
        "targets": targets,
    }


def _norm_bugcrowd(entry: dict) -> Optional[dict]:
    url = entry.get("url") or entry.get("program_url")
    if not url:
        return None
    targets = _extract_targets(entry)
    max_payout = entry.get("max_payout") or 0
    return {
        "platform": "bugcrowd",
        "name": entry.get("name") or url,
        "url": url,
        "offers_bounty": bool(max_payout) or bool(entry.get("offers_bounties")),
        "min_bounty": "",
        "max_bounty": _money(max_payout),
        "scope_count": len(targets),
        "countries": [],
        "targets": targets,
    }


def _norm_intigriti(entry: dict) -> Optional[dict]:
    url = entry.get("url")
    if not url:
        return None
    targets = _extract_targets(entry)
    min_b = _money(entry.get("min_bounty"))
    max_b = _money(entry.get("max_bounty"))
    return {
        "platform": "intigriti",
        "name": entry.get("name") or entry.get("handle") or url,
        "url": url,
        "offers_bounty": bool(max_b) or str(entry.get("confidentiality_level", "")).lower() != "vdp",
        "min_bounty": min_b,
        "max_bounty": max_b,
        "scope_count": len(targets),
        "countries": [],
        "targets": targets,
    }


def _norm_yeswehack(entry: dict) -> Optional[dict]:
    # arkadiyt's yeswehack dump has no `url` field — synthesize from the slug id.
    url = entry.get("url")
    if not url:
        slug = entry.get("id") or entry.get("slug")
        if slug:
            url = f"https://yeswehack.com/programs/{slug}"
    if not url:
        return None
    targets = _extract_targets(entry)
    max_b = entry.get("max_bounty")
    return {
        "platform": "yeswehack",
        "name": entry.get("name") or entry.get("title") or url,
        "url": url,
        "offers_bounty": bool(max_b) or bool(entry.get("bounty")),
        "min_bounty": _money(entry.get("min_bounty")),
        "max_bounty": _money(max_b),
        "scope_count": len(targets),
        "countries": [],
        "targets": targets,
    }


def _norm_federacy(entry: dict) -> Optional[dict]:
    url = entry.get("url")
    if not url:
        return None
    targets = _extract_targets(entry)
    return {
        "platform": "federacy",
        "name": entry.get("name") or url,
        "url": url,
        "offers_bounty": bool(entry.get("offers_awards")),
        "min_bounty": "",
        "max_bounty": "",
        "scope_count": len(targets),
        "countries": [],
        "targets": targets,
    }


_NORMALIZERS = {
    "hackerone": _norm_hackerone,
    "bugcrowd": _norm_bugcrowd,
    "intigriti": _norm_intigriti,
    "yeswehack": _norm_yeswehack,
    "federacy": _norm_federacy,
}


async def _fetch_one(session: aiohttp.ClientSession, platform: str, url: str) -> list[dict]:
    """Fetch and normalize a single platform dump."""
    data = await fetch_json(session, url)
    if not isinstance(data, list):
        return []
    normalizer = _NORMALIZERS[platform]
    out: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        try:
            prog = normalizer(entry)
        except Exception as exc:  # never let one bad row kill the batch
            log.debug("normalize %s row failed: %s", platform, exc)
            prog = None
        if prog:
            out.append(prog)
    log.info("bounty_targets:%s -> %d programs", platform, len(out))
    return out


async def fetch(session: aiohttp.ClientSession) -> list[dict]:
    """Fetch all arkadiyt platform dumps concurrently and return normalized dicts."""
    urls = config.SOURCES["bounty_targets"]
    tasks = [_fetch_one(session, platform, url) for platform, url in urls.items()]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    out: list[dict] = []
    for res in results:
        if isinstance(res, list):
            out.extend(res)
        else:
            log.warning("bounty_targets sub-fetch error: %s", res)
    return out
