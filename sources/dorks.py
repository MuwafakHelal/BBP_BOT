"""External-program discovery via search-engine dorks.

Loads a dork list (remote list + config extras + expanded per-country
templates), runs each query through whichever search API is configured
(Serper / Google CSE / Bing), stores previously-unseen result URLs in the
``external_programs`` table and — optionally — verifies a find by fetching its
``/.well-known/security.txt`` and looking for a bounty/reward keyword.

Ethics: this only *discovers and links* publicly listed programs. It never
tests, scans, logs into, or otherwise interacts with target systems beyond a
single GET of the public ``security.txt`` file.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import re
from urllib.parse import urlsplit

import aiohttp

import config
from sources import fetch_text

log = logging.getLogger("sources.dorks")

_CACHE_FILE = os.path.join(os.path.dirname(config.DB_PATH) or ".", "dorks_cache.txt")
_BOUNTY_KEYWORDS = ("bounty", "reward", "hall of fame", "hall-of-fame", "swag", "recompense")


# ── dork list assembly ───────────────────────────────────────────────
async def load_dorks(session: aiohttp.ClientSession) -> list[str]:
    """Assemble the full dork list: remote list + extras + country templates.

    The remote list is cached to disk so a fetch failure still yields dorks.
    """
    remote_text = await fetch_text(session, config.DORKS_SOURCE)
    if remote_text:
        try:
            with open(_CACHE_FILE, "w", encoding="utf-8") as fh:
                fh.write(remote_text)
        except OSError as exc:
            log.debug("could not cache dorks: %s", exc)
    elif os.path.exists(_CACHE_FILE):
        with open(_CACHE_FILE, encoding="utf-8") as fh:
            remote_text = fh.read()

    dorks: list[str] = []
    if remote_text:
        for line in remote_text.splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                dorks.append(line)

    dorks.extend(config.EXTRA_DORKS)

    for tld in config.COUNTRY_TLDS:
        for template in config.COUNTRY_DORK_TEMPLATES:
            dorks.append(template.format(tld=tld))

    # De-dupe while preserving order.
    seen: set[str] = set()
    unique = []
    for dork in dorks:
        if dork not in seen:
            seen.add(dork)
            unique.append(dork)
    log.info("loaded %d dorks", len(unique))
    return unique


# ── search API abstraction ───────────────────────────────────────────
async def _search_serper(session: aiohttp.ClientSession, query: str, num: int) -> list[dict]:
    headers = {"X-API-KEY": config.SERPER_API_KEY, "Content-Type": "application/json"}
    try:
        async with session.post(
            "https://google.serper.dev/search",
            headers=headers,
            json={"q": query, "num": num},
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                log.warning("serper HTTP %s for %r", resp.status, query)
                return []
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("serper error: %s", exc)
        return []
    return [{"url": r.get("link"), "title": r.get("title", "")} for r in data.get("organic", []) if r.get("link")]


async def _search_google_cse(session: aiohttp.ClientSession, query: str, num: int) -> list[dict]:
    params = {
        "key": config.GOOGLE_CSE_KEY,
        "cx": config.GOOGLE_CSE_CX,
        "q": query,
        "num": min(num, 10),
    }
    try:
        async with session.get(
            "https://www.googleapis.com/customsearch/v1",
            params=params,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                log.warning("google_cse HTTP %s for %r", resp.status, query)
                return []
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("google_cse error: %s", exc)
        return []
    return [{"url": r.get("link"), "title": r.get("title", "")} for r in data.get("items", []) if r.get("link")]


async def _search_bing(session: aiohttp.ClientSession, query: str, num: int) -> list[dict]:
    headers = {"Ocp-Apim-Subscription-Key": config.BING_API_KEY}
    params = {"q": query, "count": num}
    try:
        async with session.get(
            "https://api.bing.microsoft.com/v7.0/search",
            headers=headers,
            params=params,
            timeout=aiohttp.ClientTimeout(total=30),
        ) as resp:
            if resp.status != 200:
                log.warning("bing HTTP %s for %r", resp.status, query)
                return []
            data = await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("bing error: %s", exc)
        return []
    values = (data.get("webPages") or {}).get("value", [])
    return [{"url": r.get("url"), "title": r.get("name", "")} for r in values if r.get("url")]


async def _search(session: aiohttp.ClientSession, query: str, num: int) -> list[dict]:
    backend = config.search_backend()
    if backend == "serper":
        return await _search_serper(session, query, num)
    if backend == "google_cse":
        return await _search_google_cse(session, query, num)
    if backend == "bing":
        return await _search_bing(session, query, num)
    return []


# ── verification ─────────────────────────────────────────────────────
async def verify_security_txt(session: aiohttp.ClientSession, url: str) -> bool:
    """GET the host's /.well-known/security.txt and look for a bounty keyword."""
    parts = urlsplit(url)
    if not parts.hostname:
        return False
    base = f"{parts.scheme or 'https'}://{parts.hostname}"
    for path in ("/.well-known/security.txt", "/security.txt"):
        text = await fetch_text(session, base + path)
        if text and any(kw in text.lower() for kw in _BOUNTY_KEYWORDS):
            return True
    return False


def _tld_of(url: str) -> str:
    host = (urlsplit(url).hostname or "").lower()
    return host.rsplit(".", 1)[-1] if "." in host else ""


def _is_platform_host(url: str) -> bool:
    host = (urlsplit(url).hostname or "").lower()
    return any(host == h or host.endswith("." + h) for h in config.KNOWN_PLATFORM_HOSTS)


# ── sweep runner ─────────────────────────────────────────────────────
async def run(
    session: aiohttp.ClientSession,
    database,
    max_queries: int | None = None,
    verify: bool = True,
) -> list[dict]:
    """Run a dork sweep. Returns the list of newly-stored external finds."""
    if not config.search_backend():
        log.warning("no search API key configured — skipping dork sweep")
        return []

    max_queries = max_queries or config.MAX_DORK_QUERIES_PER_SWEEP
    dorks = await load_dorks(session)
    if not dorks:
        return []

    # Rotate through the list so each sweep covers different queries over time.
    random.shuffle(dorks)
    batch = dorks[:max_queries]

    new_finds: list[dict] = []
    for query in batch:
        results = await _search(session, query, config.DORK_RESULTS_PER_QUERY)
        for res in results:
            url = res.get("url")
            if not url or _is_platform_host(url):
                continue
            if await database.is_external_seen(url):
                continue
            verified = False
            if verify:
                verified = await verify_security_txt(session, url)
            entry = {
                "url": url,
                "title": res.get("title", ""),
                "matched_dork": query,
                "tld": _tld_of(url),
                "verified": verified,
            }
            if await database.add_external(entry):
                new_finds.append(entry)
        # Rate-limit friendliness: base delay + jitter.
        await asyncio.sleep(config.DORK_DELAY_SECONDS + random.uniform(0, 1.0))

    log.info("dork sweep: %d queries -> %d new finds", len(batch), len(new_finds))
    return new_finds
