"""Central configuration for the bounty-hunter-bot.

All secrets come from the environment (loaded from ``.env``). Everything else is
a plain constant so the rest of the code can ``import config`` and read values
directly. Nothing here performs I/O beyond reading environment variables.
"""

from __future__ import annotations

import os
from urllib.parse import urlsplit

from dotenv import load_dotenv

load_dotenv()


def _env_int(name: str, default: int) -> int:
    """Return an int env var, falling back to *default* if unset/invalid."""
    try:
        return int(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    """Return a float env var, falling back to *default* if unset/invalid."""
    try:
        return float(os.getenv(name, "").strip() or default)
    except ValueError:
        return default


# ── Secrets / credentials ────────────────────────────────────────────
TELEGRAM_TOKEN: str = os.getenv("TELEGRAM_TOKEN", "").strip()
CHAT_ID: str = os.getenv("CHAT_ID", "").strip()
GITHUB_TOKEN: str = os.getenv("GITHUB_TOKEN", "").strip()

SERPER_API_KEY: str = os.getenv("SERPER_API_KEY", "").strip()
GOOGLE_CSE_KEY: str = os.getenv("GOOGLE_CSE_KEY", "").strip()
GOOGLE_CSE_CX: str = os.getenv("GOOGLE_CSE_CX", "").strip()
BING_API_KEY: str = os.getenv("BING_API_KEY", "").strip()

ANTHROPIC_API_KEY: str = os.getenv("ANTHROPIC_API_KEY", "").strip()
ANTHROPIC_MODEL: str = os.getenv("ANTHROPIC_MODEL", "claude-sonnet-4-6").strip()

# ── Storage ──────────────────────────────────────────────────────────
DB_PATH: str = os.getenv("DB_PATH", "data/bounty.db").strip() or "data/bounty.db"

# ── Aggregated platform feeds (no scraping needed) ───────────────────
SOURCES: dict = {
    # arkadiyt/bounty-targets-data: hourly-updated canonical dumps.
    "bounty_targets": {
        "hackerone": "https://raw.githubusercontent.com/arkadiyt/bounty-targets-data/main/data/hackerone_data.json",
        "bugcrowd": "https://raw.githubusercontent.com/arkadiyt/bounty-targets-data/main/data/bugcrowd_data.json",
        "intigriti": "https://raw.githubusercontent.com/arkadiyt/bounty-targets-data/main/data/intigriti_data.json",
        "yeswehack": "https://raw.githubusercontent.com/arkadiyt/bounty-targets-data/main/data/yeswehack_data.json",
        "federacy": "https://raw.githubusercontent.com/arkadiyt/bounty-targets-data/main/data/federacy_data.json",
    },
    # ProjectDiscovery curated public program list.
    "chaos": "https://raw.githubusercontent.com/projectdiscovery/public-bugbounty-programs/main/dist/data.json",
    # disclose.io VDP directory (self-hosted / no-platform programs).
    "diodb": "https://raw.githubusercontent.com/disclose/diodb/master/program-list.json",
    # FireBounty aggregator.
    "firebounty": "https://firebounty.com/",
    # Cantina (web3 competitions & bounties) — public JSON API.
    "cantina": "https://cantina.xyz/api/v0/competitions",
}

# When the same program (same normalized URL) appears in multiple sources we keep
# the highest-priority platform. Lower number == higher priority.
PLATFORM_PRIORITY: dict = {
    "hackerone": 0,
    "bugcrowd": 1,
    "intigriti": 2,
    "yeswehack": 3,
    "hackenproof": 4,
    "federacy": 4,
    "immunefi": 4,
    "cantina": 4,
    "code4rena": 4,
    "certik": 4,
    "inspectiv": 4,
    "standoff365": 4,
    "openbugbounty": 5,
    "chaos": 6,
    "firebounty": 7,
    "diodb": 8,
    "external": 9,
}

# Reclassify a program to a real platform based on its URL host, regardless of
# which aggregated feed surfaced it. This is how HackenProof / Immunefi / Cantina
# / CertiK / etc. get correct labels when their URLs appear inside chaos, diodb
# or dork results.
PLATFORM_HOST_MAP: dict = {
    "hackerone.com": "hackerone",
    "bugcrowd.com": "bugcrowd",
    "intigriti.com": "intigriti",
    "yeswehack.com": "yeswehack",
    "federacy.com": "federacy",
    "hackenproof.com": "hackenproof",
    "immunefi.com": "immunefi",
    "cantina.xyz": "cantina",
    "code4rena.com": "code4rena",
    "certik.com": "certik",
    "inspectiv.com": "inspectiv",
    "standoff365.com": "standoff365",
    "openbugbounty.org": "openbugbounty",
}

# Human-friendly platform names for message "Details" blocks.
PLATFORM_LABELS: dict = {
    "hackerone": "HackerOne",
    "bugcrowd": "Bugcrowd",
    "intigriti": "Intigriti",
    "yeswehack": "YesWeHack",
    "federacy": "Federacy",
    "hackenproof": "HackenProof",
    "immunefi": "Immunefi",
    "cantina": "Cantina",
    "code4rena": "Code4rena",
    "certik": "CertiK",
    "inspectiv": "Inspectiv",
    "standoff365": "Standoff365",
    "openbugbounty": "Open Bug Bounty",
    "chaos": "Chaos (ProjectDiscovery)",
    "firebounty": "FireBounty",
    "diodb": "disclose.io",
    "external": "External / self-hosted",
}

# ── Timings / caps ───────────────────────────────────────────────────
POLL_INTERVAL_MINUTES: int = _env_int("POLL_INTERVAL_MINUTES", 60)
DORK_INTERVAL_HOURS: int = _env_int("DORK_INTERVAL_HOURS", 12)
MAX_ALERTS_PER_CYCLE: int = _env_int("MAX_ALERTS_PER_CYCLE", 30)
SEND_DELAY_SECONDS: float = _env_float("SEND_DELAY_SECONDS", 1.5)

# Daily digest time (UTC).
DIGEST_HOUR_UTC: int = _env_int("DIGEST_HOUR_UTC", 8)

# ── External-program dork engine ─────────────────────────────────────
DORKS_SOURCE: str = "https://raw.githubusercontent.com/sushiwushi/bug-bounty-dorks/master/dorks.txt"

MAX_DORK_QUERIES_PER_SWEEP: int = _env_int("MAX_DORK_QUERIES_PER_SWEEP", 40)
DORK_DELAY_SECONDS: float = _env_float("DORK_DELAY_SECONDS", 2.0)
DORK_RESULTS_PER_QUERY: int = _env_int("DORK_RESULTS_PER_QUERY", 10)

# Extra high-signal dorks appended to the remote list.
EXTRA_DORKS: list = [
    'inurl:/.well-known/security.txt intext:bounty -hackerone -bugcrowd -synack',
    '"submit vulnerability report" -site:hackerone.com -site:bugcrowd.com',
    'intitle:"Bug Bounty" OR intitle:"Vulnerability Disclosure" intext:reward',
    '"we value security researchers" AND (reward OR bounty)',
]

# Per-country dork templates (expanded over COUNTRY_TLDS).
COUNTRY_DORK_TEMPLATES: list = [
    'site:*.{tld} intext:"responsible disclosure" intext:reward',
    'site:*.{tld} intext:"bug bounty" OR intext:"security reward"',
    'site:*.{tld} inurl:/.well-known/security.txt intext:bounty',
]

# ISO country TLDs to sweep.
COUNTRY_TLDS: list = [
    "us", "ca", "uk", "de", "fr", "nl", "se", "ch", "it", "es", "jp", "au",
    "br", "in", "sg", "ae", "sa", "tr", "pl", "no", "fi", "dk", "be", "at",
    "ie", "nz", "za", "kr", "mx", "ar", "cl", "co", "pt", "gr", "cz", "hu",
    "ro", "ua", "ru", "cn", "hk", "tw", "th", "vn", "id", "my", "ph", "il",
    "eg", "ng", "ke", "ma", "is", "lu", "li", "ee", "lv", "lt", "sk", "si",
    "hr", "rs", "bg", "qa", "kw", "bh", "om", "jo", "lb", "pk", "bd", "lk",
]

# Hosts that are platforms themselves — external dork finds pointing at these
# are dropped (they are already covered by the feeds).
KNOWN_PLATFORM_HOSTS: tuple = (
    "hackerone.com", "bugcrowd.com", "intigriti.com", "yeswehack.com",
    "hackenproof.com", "synack.com", "federacy.com", "openbugbounty.org",
    "firebounty.com", "immunefi.com", "github.com", "gitlab.com",
)

# ── Presentation ─────────────────────────────────────────────────────
PLATFORM_ICONS: dict = {
    "hackerone": "🟣",
    "bugcrowd": "🟠",
    "intigriti": "🔵",
    "yeswehack": "🟢",
    "hackenproof": "🟡",
    "federacy": "🟤",
    "immunefi": "🛡",
    "cantina": "🍸",
    "code4rena": "⚔️",
    "certik": "🐢",
    "inspectiv": "🔎",
    "standoff365": "🎯",
    "openbugbounty": "🐞",
    "chaos": "⚪",
    "firebounty": "🔥",
    "diodb": "📋",
    "external": "🌐",
}


def classify_platform(url: str, fallback: str = "") -> str:
    """Return the real platform for *url* based on its host, else *fallback*."""
    host = (urlsplit(url).hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    for known_host, platform in PLATFORM_HOST_MAP.items():
        if host == known_host or host.endswith("." + known_host):
            return platform
    return fallback


def platform_label(platform: str) -> str:
    """Human-friendly display name for a platform id."""
    return PLATFORM_LABELS.get(platform, platform.title() if platform else "Unknown")


def github_headers() -> dict:
    """Headers for raw.githubusercontent requests (adds auth if a PAT is set)."""
    headers = {"User-Agent": "bounty-hunter-bot/1.0"}
    if GITHUB_TOKEN:
        headers["Authorization"] = f"token {GITHUB_TOKEN}"
    return headers


def search_backend() -> str:
    """Return the name of the configured dork search backend, or "" if none."""
    if SERPER_API_KEY:
        return "serper"
    if GOOGLE_CSE_KEY and GOOGLE_CSE_CX:
        return "google_cse"
    if BING_API_KEY:
        return "bing"
    return ""
