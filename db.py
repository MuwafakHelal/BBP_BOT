"""SQLite persistence layer.

SQLite calls are synchronous; to keep the asyncio event loop unblocked every
public coroutine wraps its blocking work in :func:`asyncio.to_thread`. A single
shared connection (``check_same_thread=False``) is guarded by a lock so the
thread-pool executor can use it safely.
"""

from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import threading
import time
from typing import Any, Iterable, Optional

import config
from diff_engine import diff_program, fingerprint, make_id, normalize_url

_SCHEMA = """
CREATE TABLE IF NOT EXISTS programs (
    id            TEXT PRIMARY KEY,
    platform      TEXT,
    name          TEXT,
    url           TEXT,
    offers_bounty INTEGER,
    min_bounty    TEXT,
    max_bounty    TEXT,
    scope_count   INTEGER,
    countries     TEXT,
    targets       TEXT,
    launch_date   TEXT,
    fingerprint   TEXT,
    first_seen    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_updated  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS external_programs (
    id           TEXT,
    url          TEXT PRIMARY KEY,
    title        TEXT,
    matched_dork TEXT,
    tld          TEXT,
    found_at     TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    verified     INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS user_prefs (
    chat_id       TEXT PRIMARY KEY,
    platforms     TEXT DEFAULT '',
    countries     TEXT DEFAULT '',
    bounty_only   INTEGER DEFAULT 0,
    min_bounty    INTEGER DEFAULT 0,
    keywords      TEXT DEFAULT '',
    muted         INTEGER DEFAULT 0
);

CREATE TABLE IF NOT EXISTS bookmarks (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id   TEXT,
    url       TEXT,
    name      TEXT,
    platform  TEXT,
    saved_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    UNIQUE(chat_id, url)
);

CREATE INDEX IF NOT EXISTS idx_programs_platform ON programs(platform);
CREATE INDEX IF NOT EXISTS idx_programs_first_seen ON programs(first_seen);
"""

# Columns exposed as prefs, with their defaults.
_PREF_DEFAULTS = {
    "platforms": "",
    "countries": "",
    "bounty_only": 0,
    "min_bounty": 0,
    "keywords": "",
    "muted": 0,
}


class Database:
    """Thin async-friendly wrapper over a single SQLite connection."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        self._conn: Optional[sqlite3.Connection] = None

    # ── lifecycle ────────────────────────────────────────────────────
    def _connect(self) -> None:
        directory = os.path.dirname(self.path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    async def init(self) -> None:
        """Create the connection and all tables."""
        await asyncio.to_thread(self._connect)

    def _cur(self) -> sqlite3.Cursor:
        assert self._conn is not None, "Database.init() was not awaited"
        return self._conn.cursor()

    # ── programs ─────────────────────────────────────────────────────
    def _upsert_program(self, prog: dict) -> None:
        pid = make_id(prog["url"])
        fp = fingerprint(prog)
        targets = json.dumps(prog.get("targets") or [])
        countries = ",".join(prog.get("countries") or [])
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO programs
                    (id, platform, name, url, offers_bounty, min_bounty,
                     max_bounty, scope_count, countries, targets, launch_date,
                     fingerprint, first_seen, last_updated)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)
                ON CONFLICT(id) DO UPDATE SET
                    platform=excluded.platform,
                    name=excluded.name,
                    url=excluded.url,
                    offers_bounty=excluded.offers_bounty,
                    min_bounty=excluded.min_bounty,
                    max_bounty=excluded.max_bounty,
                    scope_count=excluded.scope_count,
                    countries=excluded.countries,
                    targets=excluded.targets,
                    launch_date=excluded.launch_date,
                    fingerprint=excluded.fingerprint,
                    last_updated=CURRENT_TIMESTAMP
                """,
                (
                    pid,
                    prog.get("platform"),
                    prog.get("name"),
                    prog.get("url"),
                    int(bool(prog.get("offers_bounty"))),
                    str(prog.get("min_bounty") or ""),
                    str(prog.get("max_bounty") or ""),
                    int(prog.get("scope_count") or 0),
                    countries,
                    targets,
                    str(prog.get("launch_date") or ""),
                    fp,
                ),
            )
            self._conn.commit()

    async def upsert_program(self, prog: dict) -> None:
        """Insert or update a single normalized program dict."""
        await asyncio.to_thread(self._upsert_program, prog)

    async def get_program(self, pid: str) -> Optional[dict]:
        """Return a program row (as dict) by its id, or None."""
        def _q() -> Optional[dict]:
            row = self._cur().execute(
                "SELECT * FROM programs WHERE id = ?", (pid,)
            ).fetchone()
            return _row_to_program(row) if row else None

        return await asyncio.to_thread(_q)

    def _diff_snapshot(self, new_programs: Iterable[dict]) -> tuple[list, list]:
        added: list[dict] = []
        changed: list[dict] = []
        for prog in new_programs:
            if not prog.get("url"):
                continue
            pid = make_id(prog["url"])
            row = self._cur().execute(
                "SELECT * FROM programs WHERE id = ?", (pid,)
            ).fetchone()
            if row is None:
                prog["id"] = pid
                added.append(prog)
            else:
                old = _row_to_program(row)
                result = diff_program(old, prog)
                if result["changed"]:
                    prog["id"] = pid
                    changed.append({"program": prog, **result})
            self._upsert_program(prog)
        return added, changed

    async def diff_snapshot(self, new_programs: Iterable[dict]) -> tuple[list, list]:
        """Diff incoming programs against the store, upserting as we go.

        Returns ``(added, changed)`` where *added* is a list of new program
        dicts and *changed* is a list of ``{"program", "changes", ...}`` dicts.
        """
        return await asyncio.to_thread(self._diff_snapshot, list(new_programs))

    async def count_programs(self) -> int:
        """Total number of stored platform programs."""
        def _q() -> int:
            return self._cur().execute("SELECT COUNT(*) FROM programs").fetchone()[0]

        return await asyncio.to_thread(_q)

    async def platform_counts(self) -> dict:
        """Return ``{platform: count}`` across the programs table."""
        def _q() -> dict:
            rows = self._cur().execute(
                "SELECT platform, COUNT(*) c FROM programs GROUP BY platform ORDER BY c DESC"
            ).fetchall()
            return {r["platform"]: r["c"] for r in rows}

        return await asyncio.to_thread(_q)

    async def latest_programs(self, limit: int = 10, platform: Optional[str] = None) -> list:
        """Most recently first-seen programs, optionally filtered by platform."""
        def _q() -> list:
            if platform:
                rows = self._cur().execute(
                    "SELECT * FROM programs WHERE platform = ? "
                    "ORDER BY first_seen DESC LIMIT ?",
                    (platform, limit),
                ).fetchall()
            else:
                rows = self._cur().execute(
                    "SELECT * FROM programs ORDER BY first_seen DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [_row_to_program(r) for r in rows]

        return await asyncio.to_thread(_q)

    async def search_programs(self, query: str, limit: int = 20) -> list:
        """Search stored programs by name or URL (case-insensitive)."""
        def _q() -> list:
            like = f"%{query}%"
            rows = self._cur().execute(
                "SELECT * FROM programs WHERE name LIKE ? OR url LIKE ? "
                "ORDER BY first_seen DESC LIMIT ?",
                (like, like, limit),
            ).fetchall()
            return [_row_to_program(r) for r in rows]

        return await asyncio.to_thread(_q)

    # ── external (dork) finds ────────────────────────────────────────
    def _add_external(self, entry: dict) -> bool:
        url = entry.get("url")
        if not url:
            return False
        eid = make_id(url)
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO external_programs
                    (id, url, title, matched_dork, tld, verified)
                VALUES (?,?,?,?,?,?)
                """,
                (
                    eid,
                    normalize_url(url),
                    entry.get("title", ""),
                    entry.get("matched_dork", ""),
                    entry.get("tld", ""),
                    int(bool(entry.get("verified"))),
                ),
            )
            self._conn.commit()
            return cur.rowcount > 0

    async def add_external(self, entry: dict) -> bool:
        """Store a dork find. Returns True only if it was newly inserted."""
        return await asyncio.to_thread(self._add_external, entry)

    async def is_external_seen(self, url: str) -> bool:
        """Whether this external URL is already recorded."""
        def _q() -> bool:
            row = self._cur().execute(
                "SELECT 1 FROM external_programs WHERE url = ?",
                (normalize_url(url),),
            ).fetchone()
            return row is not None

        return await asyncio.to_thread(_q)

    async def set_external_verified(self, url: str, verified: bool = True) -> None:
        """Mark an external find as security.txt-confirmed (or not)."""
        def _q() -> None:
            with self._lock:
                self._conn.execute(
                    "UPDATE external_programs SET verified = ? WHERE url = ?",
                    (int(verified), normalize_url(url)),
                )
                self._conn.commit()

        await asyncio.to_thread(_q)

    # ── prefs ────────────────────────────────────────────────────────
    def _get_prefs(self, chat_id: str) -> dict:
        row = self._cur().execute(
            "SELECT * FROM user_prefs WHERE chat_id = ?", (str(chat_id),)
        ).fetchone()
        if row is None:
            prefs = {"chat_id": str(chat_id), **_PREF_DEFAULTS}
        else:
            prefs = dict(row)
        prefs["platforms"] = _split(prefs.get("platforms"))
        prefs["countries"] = _split(prefs.get("countries"))
        prefs["keywords"] = _split(prefs.get("keywords"))
        prefs["bounty_only"] = bool(prefs.get("bounty_only"))
        prefs["muted"] = bool(prefs.get("muted"))
        prefs["min_bounty"] = int(prefs.get("min_bounty") or 0)
        return prefs

    async def get_prefs(self, chat_id: str) -> dict:
        """Return a chat's prefs (lists parsed), with defaults if none stored."""
        return await asyncio.to_thread(self._get_prefs, chat_id)

    def _set_prefs(self, chat_id: str, **kwargs: Any) -> None:
        # Normalize list values to comma strings.
        for key in ("platforms", "countries", "keywords"):
            if key in kwargs and isinstance(kwargs[key], (list, tuple, set)):
                kwargs[key] = ",".join(sorted({str(x).strip().lower() for x in kwargs[key] if str(x).strip()}))
        for key in ("bounty_only", "muted"):
            if key in kwargs:
                kwargs[key] = int(bool(kwargs[key]))
        if "min_bounty" in kwargs:
            kwargs["min_bounty"] = int(kwargs["min_bounty"])

        with self._lock:
            # Ensure the row exists first.
            self._conn.execute(
                "INSERT OR IGNORE INTO user_prefs (chat_id) VALUES (?)",
                (str(chat_id),),
            )
            if kwargs:
                cols = ", ".join(f"{k} = ?" for k in kwargs)
                self._conn.execute(
                    f"UPDATE user_prefs SET {cols} WHERE chat_id = ?",
                    (*kwargs.values(), str(chat_id)),
                )
            self._conn.commit()

    async def set_prefs(self, chat_id: str, **kwargs: Any) -> None:
        """Update one or more preference columns for a chat."""
        await asyncio.to_thread(self._set_prefs, chat_id, **kwargs)

    async def all_chat_ids(self) -> list:
        """Every chat id that has ever set prefs (subscribers)."""
        def _q() -> list:
            rows = self._cur().execute("SELECT chat_id FROM user_prefs").fetchall()
            return [r["chat_id"] for r in rows]

        return await asyncio.to_thread(_q)

    # ── bookmarks ────────────────────────────────────────────────────
    async def add_bookmark(self, chat_id: str, url: str, name: str, platform: str) -> bool:
        """Save a bookmark. Returns True if newly added, False if duplicate."""
        def _q() -> bool:
            with self._lock:
                cur = self._conn.execute(
                    "INSERT OR IGNORE INTO bookmarks (chat_id, url, name, platform) "
                    "VALUES (?,?,?,?)",
                    (str(chat_id), url, name, platform),
                )
                self._conn.commit()
                return cur.rowcount > 0

        return await asyncio.to_thread(_q)

    async def get_bookmarks(self, chat_id: str) -> list:
        """List a chat's bookmarks (newest first)."""
        def _q() -> list:
            rows = self._cur().execute(
                "SELECT * FROM bookmarks WHERE chat_id = ? ORDER BY saved_at DESC",
                (str(chat_id),),
            ).fetchall()
            return [dict(r) for r in rows]

        return await asyncio.to_thread(_q)

    async def remove_bookmark(self, chat_id: str, bookmark_id: int) -> bool:
        """Delete a bookmark by its numeric id. Returns True if a row was removed."""
        def _q() -> bool:
            with self._lock:
                cur = self._conn.execute(
                    "DELETE FROM bookmarks WHERE chat_id = ? AND id = ?",
                    (str(chat_id), bookmark_id),
                )
                self._conn.commit()
                return cur.rowcount > 0

        return await asyncio.to_thread(_q)


def _split(value) -> list:
    """Split a comma string pref into a clean list."""
    if not value:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [x.strip() for x in str(value).split(",") if x.strip()]


def _row_to_program(row: sqlite3.Row) -> dict:
    """Convert a programs row into the normalized program dict."""
    prog = dict(row)
    prog["offers_bounty"] = bool(prog.get("offers_bounty"))
    prog["countries"] = _split(prog.get("countries"))
    try:
        prog["targets"] = json.loads(prog.get("targets") or "[]")
    except (json.JSONDecodeError, TypeError):
        prog["targets"] = []
    return prog


# Module-level singleton used across the app.
db = Database(config.DB_PATH)

# Timestamp of process start, exposed for /status uptime.
START_TIME = time.time()
