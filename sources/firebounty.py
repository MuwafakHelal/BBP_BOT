"""Fetcher for FireBounty (aggregator).

FireBounty is JS-heavy and its export endpoints change; this fetcher tries a
couple of JSON export URLs first and falls back to a light BeautifulSoup parse
of the homepage. It is intentionally best-effort — if nothing usable is found it
returns an empty list rather than raising, so the refresh cycle continues.
"""

from __future__ import annotations

import logging
from urllib.parse import urljoin

import aiohttp
from bs4 import BeautifulSoup

import config
from sources import fetch_json, fetch_text

log = logging.getLogger("sources.firebounty")

_JSON_CANDIDATES = [
    "scope.json",
    "api/v1/scope/all/url_only/",
]


def _norm_json_entry(entry: dict) -> dict | None:
    """Normalize a FireBounty JSON program record (schema is loose)."""
    url = entry.get("url") or entry.get("program_url") or entry.get("link")
    name = entry.get("name") or entry.get("company") or entry.get("title")
    if not url:
        # Some exports only carry a slug/company; synthesize a firebounty URL.
        slug = entry.get("slug")
        if slug:
            url = urljoin(config.SOURCES["firebounty"], f"bugbounty/{slug}")
    if not url:
        return None
    scopes = entry.get("scopes") or entry.get("targets") or []
    return {
        "platform": "firebounty",
        "name": name or url,
        "url": url,
        "offers_bounty": bool(entry.get("bounty", entry.get("reward", False))),
        "min_bounty": "",
        "max_bounty": "",
        "scope_count": len(scopes) if isinstance(scopes, list) else 0,
        "countries": [],
        "targets": [str(s) for s in scopes] if isinstance(scopes, list) else [],
    }


async def _try_json(session: aiohttp.ClientSession) -> list[dict]:
    base = config.SOURCES["firebounty"]
    for path in _JSON_CANDIDATES:
        data = await fetch_json(session, urljoin(base, path), headers={"User-Agent": "bounty-hunter-bot/1.0"})
        rows = None
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            rows = data.get("programs") or data.get("data")
        if isinstance(rows, list) and rows:
            out = [p for p in (_norm_json_entry(r) for r in rows if isinstance(r, dict)) if p]
            if out:
                log.info("firebounty (json:%s) -> %d programs", path, len(out))
                return out
    return []


async def _try_html(session: aiohttp.ClientSession) -> list[dict]:
    base = config.SOURCES["firebounty"]
    html = await fetch_text(session, base)
    if not html:
        return []
    soup = BeautifulSoup(html, "html.parser")
    out: list[dict] = []
    seen: set[str] = set()
    for anchor in soup.select("a[href]"):
        href = anchor.get("href", "")
        if "/bugbounty/" not in href:
            continue
        url = urljoin(base, href)
        if url in seen:
            continue
        seen.add(url)
        name = anchor.get_text(strip=True) or url
        out.append(
            {
                "platform": "firebounty",
                "name": name,
                "url": url,
                "offers_bounty": False,
                "min_bounty": "",
                "max_bounty": "",
                "scope_count": 0,
                "countries": [],
                "targets": [],
            }
        )
    log.info("firebounty (html) -> %d programs", len(out))
    return out


async def fetch(session: aiohttp.ClientSession) -> list[dict]:
    """Return normalized FireBounty programs (JSON export, HTML fallback)."""
    out = await _try_json(session)
    if out:
        return out
    return await _try_html(session)
