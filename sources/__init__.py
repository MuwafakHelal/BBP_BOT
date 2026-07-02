"""Source fetchers + shared HTTP helpers.

Every source module exposes ``async def fetch(session) -> list[dict]`` returning
normalized program dicts::

    {
      "platform": "hackerone",
      "name": "Example Corp",
      "url": "https://hackerone.com/example",
      "offers_bounty": True,
      "min_bounty": "$100",
      "max_bounty": "$5000",
      "scope_count": 12,
      "countries": ["us"],
      "targets": ["*.example.com", "api.example.com"],
    }
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any, Optional

import aiohttp

import config

log = logging.getLogger("sources")

HTTP_TIMEOUT = aiohttp.ClientTimeout(total=45)


async def fetch_json(session: aiohttp.ClientSession, url: str, **kwargs: Any) -> Optional[Any]:
    """GET *url* and parse JSON, returning None on any failure (never raises)."""
    headers = kwargs.pop("headers", None) or config.github_headers()
    try:
        async with session.get(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs) as resp:
            if resp.status != 200:
                log.warning("fetch_json %s -> HTTP %s", url, resp.status)
                return None
            # Some raw endpoints serve JSON with a text/plain content-type.
            return await resp.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as exc:
        log.warning("fetch_json %s failed: %s", url, exc)
        return None


async def fetch_text(session: aiohttp.ClientSession, url: str, **kwargs: Any) -> Optional[str]:
    """GET *url* and return text, or None on failure (never raises)."""
    headers = kwargs.pop("headers", None) or {"User-Agent": "bounty-hunter-bot/1.0"}
    try:
        async with session.get(url, headers=headers, timeout=HTTP_TIMEOUT, **kwargs) as resp:
            if resp.status != 200:
                log.warning("fetch_text %s -> HTTP %s", url, resp.status)
                return None
            return await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        log.warning("fetch_text %s failed: %s", url, exc)
        return None
