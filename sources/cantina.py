"""Fetcher for Cantina (web3 competitions & bounties).

Cantina exposes a public JSON API at ``/api/v0/competitions``. Each record has a
prize pot, a company, a creation timestamp and a markdown ``instructions`` blob;
we mine the instructions for GitHub repository URLs to use as the in-scope
targets (handy for the recon-handoff export).
"""

from __future__ import annotations

import logging
import re

import aiohttp

import config
from sources import fetch_json

log = logging.getLogger("sources.cantina")

_GITHUB_RE = re.compile(r"https?://github\.com/[A-Za-z0-9_.\-/]+")


def _money(amount, currency: str) -> str:
    """Render a reward pot like ``2500000`` / ``USDC`` -> ``$2,500,000``."""
    try:
        value = int(float(amount))
    except (TypeError, ValueError):
        return ""
    if value <= 0:
        return ""
    if (currency or "").upper() in ("USD", "USDC", "USDT", "DAI", "$", ""):
        return f"${value:,}"
    return f"{value:,} {currency}"


def _extract_repos(instructions: str) -> list[str]:
    """Pull unique GitHub repo URLs out of the markdown instructions."""
    if not instructions:
        return []
    seen: list[str] = []
    for match in _GITHUB_RE.findall(instructions):
        url = match.rstrip(").,;'\"")
        # Trim to the owner/repo root so recon lists are clean.
        parts = url.split("github.com/", 1)[1].split("/")
        if len(parts) >= 2:
            url = f"https://github.com/{parts[0]}/{parts[1]}"
        if url not in seen:
            seen.append(url)
    return seen


async def fetch(session: aiohttp.ClientSession) -> list[dict]:
    """Return normalized Cantina competitions/bounties."""
    data = await fetch_json(
        session,
        config.SOURCES["cantina"],
        headers={"User-Agent": "bounty-hunter-bot/1.0", "Accept": "application/json"},
    )
    if not isinstance(data, list):
        return []

    out: list[dict] = []
    for entry in data:
        if not isinstance(entry, dict):
            continue
        url = entry.get("url")
        if not url:
            continue
        company = entry.get("company") or {}
        company_name = company.get("name") or company.get("handle")
        comp_name = entry.get("name") or ""
        if company_name and comp_name and company_name.lower() not in comp_name.lower():
            name = f"{company_name}: {comp_name}"
        else:
            name = company_name or comp_name or url

        reward = _money(entry.get("totalRewardPot"), entry.get("currencyCode", ""))
        repos = _extract_repos(entry.get("instructions", ""))

        out.append(
            {
                "platform": "cantina",
                "name": name,
                "url": url,
                "offers_bounty": bool(reward),
                "min_bounty": "",
                "max_bounty": reward,
                "scope_count": len(repos),
                "countries": [],
                "targets": repos,
                "launch_date": entry.get("createdAt") or "",
            }
        )
    log.info("cantina -> %d programs", len(out))
    return out
