"""Fetcher for projectdiscovery/public-bugbounty-programs (chaos list).

Schema: ``{"programs": [{"name", "url", "bounty": bool, "swag": bool,
"domains": [...]}]}``.
"""

from __future__ import annotations

import logging

import aiohttp

import config
from sources import fetch_json

log = logging.getLogger("sources.chaos")


async def fetch(session: aiohttp.ClientSession) -> list[dict]:
    """Return normalized programs from the chaos bug bounty list."""
    data = await fetch_json(session, config.SOURCES["chaos"])
    if not isinstance(data, dict):
        return []
    out: list[dict] = []
    for entry in data.get("programs", []):
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not url:
            continue
        domains = [d for d in (entry.get("domains") or []) if d]
        out.append(
            {
                "platform": "chaos",
                "name": entry.get("name") or url,
                "url": url,
                "offers_bounty": bool(entry.get("bounty")),
                "min_bounty": "",
                "max_bounty": "",
                "scope_count": len(domains),
                "countries": [],
                "targets": domains,
            }
        )
    log.info("chaos -> %d programs", len(out))
    return out
