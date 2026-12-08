"""SQLite persistence: conversations, messages and the activity log.

A single connection guarded by a lock, used from worker threads via
``asyncio.to_thread`` so the event loop never blocks on disk I/O. WAL mode
keeps reads fast while a write is in progress.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          TEXT PRIMARY KEY,
    title       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id               INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id  TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content          TEXT NOT NULL,
    meta             TEXT NOT NULL DEFAULT '{}',
    created_at       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS activity_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        TEXT NOT NULL,
    category  TEXT NOT NULL,
    action    TEXT NOT NULL,
    detail    TEXT NOT NULL DEFAULT '',
    status    TEXT NOT NULL DEFAULT 'ok'
);
CREATE INDEX IF NOT EXISTS idx_activity_ts ON activity_log(id DESC);

CREATE TABLE IF NOT EXISTS settings (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL,
    updated_at  TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON")
            # Phase 4: deleted content is overwritten in the file, not just unlinked.
            self._conn.execute("PRAGMA secure_delete = ON")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL")
            self._conn.executescript(SCHEMA)
            self._conn.commit()
            from jarvis.memory.schema import migrate

            migrate(self._conn)

    @contextlib.contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Run several statements atomically (commit on success, roll back on error)."""
        with self._lock:
            try:
                yield self._conn
                self._conn.commit()
            except BaseException:
                self._conn.rollback()
                raise

    def checkpoint(self, vacuum: bool = False) -> None:
        """Push the write-ahead log into the main file and truncate it, so deleted
        text doesn't linger in the WAL; optionally rebuild the file (VACUUM)."""
        with self._lock:
            if vacuum:
                self._conn.execute("VACUUM")
            if self.path != ":memory:":
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    # ------------------------------------------------------------------ sync core
    def _execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur

    def _query(self, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._conn.execute(sql, params).fetchall()]

    # ------------------------------------------------------------ conversations
    def create_conversation(self, title: str) -> dict[str, Any]:
        conv = {"id": uuid.uuid4().hex, "title": title, "created_at": _now()}
        conv["updated_at"] = conv["created_at"]
        self._execute(
            "INSERT INTO conversations (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (conv["id"], conv["title"], conv["created_at"], conv["updated_at"]),
        )
        return conv

    def get_conversation(self, conversation_id: str) -> dict[str, Any] | None:
        rows = self._query("SELECT * FROM conversations WHERE id = ?", (conversation_id,))
        return rows[0] if rows else None

    def list_conversations(self, limit: int = 50) -> list[dict[str, Any]]:
        return self._query(
            """SELECT c.*, (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id)
                   AS message_count
               FROM conversations c ORDER BY updated_at DESC LIMIT ?""",
            (limit,),
        )

    def delete_conversation(self, conversation_id: str) -> bool:
        return self._execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount > 0

    # ----------------------------------------------------------------- messages
    def add_message(
        self, conversation_id: str, role: str, content: str, meta: dict | None = None
    ) -> dict[str, Any]:
        ts = _now()
        cur = self._execute(
            "INSERT INTO messages (conversation_id, role, content, meta, created_at) VALUES (?, ?, ?, ?, ?)",
            (conversation_id, role, content, json.dumps(meta or {}), ts),
        )
        self._execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (ts, conversation_id))
        return {
            "id": cur.lastrowid,
            "conversation_id": conversation_id,
            "role": role,
            "content": content,
            "meta": meta or {},
            "created_at": ts,
        }

    def get_messages(self, conversation_id: str, limit: int | None = None) -> list[dict[str, Any]]:
        """Messages in chronological order; with ``limit``, only the most recent ones."""
        if limit is None:
            rows = self._query(
                "SELECT * FROM messages WHERE conversation_id = ? ORDER BY id ASC", (conversation_id,)
            )
        else:
            rows = self._query(
                """SELECT * FROM (SELECT * FROM messages WHERE conversation_id = ?
                       ORDER BY id DESC LIMIT ?) ORDER BY id ASC""",
                (conversation_id, limit),
            )
        for r in rows:
            r["meta"] = json.loads(r["meta"] or "{}")
        return rows

    # ------------------------------------------------------------- activity log
    def log_activity(self, category: str, action: str, detail: str = "", status: str = "ok") -> dict:
        ts = _now()
        cur = self._execute(
            "INSERT INTO activity_log (ts, category, action, detail, status) VALUES (?, ?, ?, ?, ?)",
            (ts, category, action, detail[:500], status),
        )
        return {"id": cur.lastrowid, "ts": ts, "category": category, "action": action,
                "detail": detail[:500], "status": status}

    def recent_activity(self, limit: int = 100) -> list[dict[str, Any]]:
        return self._query("SELECT * FROM activity_log ORDER BY id DESC LIMIT ?", (limit,))


    # ------------------------------------------------------------------ settings
    def get_setting(self, key: str, default: Any = None) -> Any:
        rows = self._query("SELECT value FROM settings WHERE key = ?", (key,))
        return json.loads(rows[0]["value"]) if rows else default

    def set_setting(self, key: str, value: Any) -> None:
        self._execute(
            """INSERT INTO settings (key, value, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at""",
            (key, json.dumps(value), _now()),
        )


class AsyncDatabase:
    """Async facade: every call runs on a worker thread."""

    def __init__(self, db: Database):
        self.sync = db

    def __getattr__(self, name: str):
        fn = getattr(self.sync, name)
        if not callable(fn):
            return fn

        async def runner(*args, **kwargs):
            return await asyncio.to_thread(fn, *args, **kwargs)

        return runner
