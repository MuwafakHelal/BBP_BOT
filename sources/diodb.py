"""Fetcher for disclose.io's diodb (self-hosted / VDP directory).

``program-list.json`` is a JSON array of policy records. These are mostly VDPs
(no cash bounty) hosted on the company's own domain, so ``offers_bounty`` is
False unless the record explicitly says otherwise.
"""

from __future__ import annotations

import logging

import aiohttp

import config
from sources import fetch_json

log = logging.getLogger("sources.diodb")


def _offers_bounty(value) -> bool:
    """Interpret diodb's ``offers_bounty`` field (bool or yes/no/sometimes)."""
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("yes", "true", "sometimes")


async def fetch(session: aiohttp.ClientSession) -> list[dict]:
    """Return normalized VDP/program records from diodb."""
    data = await fetch_json(session, config.SOURCES["diodb"])
    # diodb has historically shipped either a bare list or {"programs": [...]}.
    if isinstance(data, dict):
        data = data.get("programs") or data.get("policies") or []
    if not isinstance(data, list):
        return []

    out: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        url = entry.get("policy_url") or entry.get("contact_url") or entry.get("securitytxt_url")
        if not url:
            continue
        out.append(
            {
                "platform": "diodb",
                "name": entry.get("program_name") or url,
                "url": url,
                "offers_bounty": _offers_bounty(entry.get("offers_bounty")),
                "min_bounty": "",
                "max_bounty": "",
                "scope_count": 0,
                "countries": [],
                "targets": [],
                "launch_date": entry.get("launch_date") or "",
            }
        )
    log.info("diodb -> %d programs", len(out))
    return out
