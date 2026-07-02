"""Program identity, fingerprinting and change detection.

This module is pure (no I/O, no DB) so it can be imported by both ``db`` and the
source fetchers without creating cycles.

A program is identified by the *normalized URL* alone (not the platform) so that
the same program appearing in several feeds deduplicates to one record. The
*fingerprint* is a hash of only the fields we care about watching for changes;
if it differs between two snapshots we emit an "updated" alert describing what
moved.
"""

from __future__ import annotations

import hashlib
import re
from urllib.parse import urlsplit, urlunsplit


def normalize_url(url: str) -> str:
    """Canonicalize a program URL for stable identity/dedup.

    Lower-cases the scheme+host, drops ``www.``, removes a trailing slash and
    any query/fragment. Falls back to a trimmed lower-case string if the URL is
    unparseable.
    """
    if not url:
        return ""
    url = url.strip()
    if "://" not in url:
        url = "https://" + url
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        if host.startswith("www."):
            host = host[4:]
        if parts.port:
            host = f"{host}:{parts.port}"
        path = re.sub(r"/+$", "", parts.path)
        return urlunsplit((parts.scheme.lower(), host, path, "", ""))
    except ValueError:
        return url.lower().rstrip("/")


def make_id(url: str) -> str:
    """Return a stable 40-char program id derived from the normalized URL.

    40 hex chars keeps Telegram ``callback_data`` (``bm:<id>``) under the 64-byte
    limit while remaining collision-safe for this data size.
    """
    return hashlib.sha256(normalize_url(url).encode("utf-8")).hexdigest()[:40]


def _money_to_int(value) -> int:
    """Best-effort parse of a bounty string like ``"$5,000"`` -> ``5000``."""
    if value is None:
        return 0
    if isinstance(value, (int, float)):
        return int(value)
    digits = re.sub(r"[^0-9]", "", str(value))
    return int(digits) if digits else 0


def fingerprint(prog: dict) -> str:
    """Hash of the watched fields: offers_bounty, max_bounty, scope_count."""
    watched = "|".join(
        [
            str(int(bool(prog.get("offers_bounty")))),
            str(_money_to_int(prog.get("max_bounty"))),
            str(_money_to_int(prog.get("min_bounty"))),
            str(int(prog.get("scope_count") or 0)),
        ]
    )
    return hashlib.sha256(watched.encode("utf-8")).hexdigest()[:16]


def diff_program(old_row: dict, new_prog: dict) -> dict:
    """Compare a stored row against an incoming program.

    Returns a dict::

        {
          "changed": bool,          # fingerprint differs
          "changes": [str, ...],    # human-readable change summaries
          "new_scope": bool,        # scope_count increased
          "bounty_raise": bool,     # max_bounty increased
          "became_bounty": bool,    # VDP -> paid bounty
        }
    """
    changes: list[str] = []
    new_scope = False
    bounty_raise = False
    became_bounty = False

    # Which specific in-scope assets were added (set difference, order-preserving).
    old_targets = old_row.get("targets") or []
    new_targets = new_prog.get("targets") or []
    old_set = set(old_targets)
    added_targets = [t for t in new_targets if t not in old_set]

    old_scope = int(old_row.get("scope_count") or 0)
    new_scope_count = int(new_prog.get("scope_count") or 0)
    if new_scope_count > old_scope:
        delta = new_scope_count - old_scope
        changes.append(f"+{delta} scope{'s' if delta != 1 else ''} ({old_scope} → {new_scope_count})")
        new_scope = True
    elif new_scope_count < old_scope:
        changes.append(f"scope {old_scope} → {new_scope_count}")

    old_max = _money_to_int(old_row.get("max_bounty"))
    new_max = _money_to_int(new_prog.get("max_bounty"))
    if new_max > old_max:
        changes.append(f"Max bounty ${old_max:,} → ${new_max:,}")
        bounty_raise = True
    elif new_max < old_max and new_max:
        changes.append(f"Max bounty ${old_max:,} → ${new_max:,} (lowered)")

    old_paid = bool(old_row.get("offers_bounty"))
    new_paid = bool(new_prog.get("offers_bounty"))
    if new_paid and not old_paid:
        changes.append("VDP → paid bounty 💰")
        became_bounty = True
    elif old_paid and not new_paid:
        changes.append("Bounty → VDP-only")

    changed = fingerprint(old_row) != fingerprint(new_prog)
    return {
        "changed": changed,
        "changes": changes,
        "new_scope": new_scope,
        "bounty_raise": bounty_raise,
        "became_bounty": became_bounty,
        "added_targets": added_targets,
        "old_max": _money_to_int(old_row.get("max_bounty")),
        "new_max": _money_to_int(new_prog.get("max_bounty")),
    }
