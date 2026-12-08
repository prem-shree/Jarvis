"""Memory schema and its migration (PRAGMA user_version 0 -> 1).

The migration is additive: existing tables are untouched and it creates no
memories, no summaries and no settings (so memory stays off after upgrading).
"""

from __future__ import annotations

import logging
import sqlite3

log = logging.getLogger("jarvis.memory")

SCHEMA_VERSION = 1

V1 = """
CREATE TABLE IF NOT EXISTS memories (
    id              INTEGER PRIMARY KEY,
    kind            TEXT NOT NULL CHECK (kind IN
                    ('profile','preference','person','project','routine','fact')),
    subject         TEXT NOT NULL DEFAULT '',
    content         TEXT NOT NULL,
    status          TEXT NOT NULL CHECK (status IN ('active','pending')),
    origin          TEXT NOT NULL CHECK (origin IN ('explicit','inferred','manual')),
    pinned          INTEGER NOT NULL DEFAULT 0,
    sensitive       INTEGER NOT NULL DEFAULT 0,
    source_conversation_id TEXT REFERENCES conversations(id) ON DELETE SET NULL,
    source_message_id      INTEGER REFERENCES messages(id) ON DELETE SET NULL,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    approved_at     TEXT,
    last_used_at    TEXT,
    use_count       INTEGER NOT NULL DEFAULT 0,
    expires_at      TEXT,
    replaces_id     INTEGER                       -- pending replacement of an active memory
);
CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status, kind);
CREATE INDEX IF NOT EXISTS idx_memories_subject ON memories(subject COLLATE NOCASE);

CREATE TABLE IF NOT EXISTS memory_revisions (
    id          INTEGER PRIMARY KEY,
    memory_id   INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    content     TEXT NOT NULL,
    kind        TEXT NOT NULL,
    subject     TEXT NOT NULL,
    pinned      INTEGER NOT NULL,
    sensitive   INTEGER NOT NULL,
    changed_at  TEXT NOT NULL,
    changed_by  TEXT NOT NULL CHECK (changed_by IN ('panel','voice_or_text','revert'))
);
CREATE INDEX IF NOT EXISTS idx_revisions_memory ON memory_revisions(memory_id, id DESC);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content, subject, content='memories', content_rowid='id',
    tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, subject) VALUES (new.id, new.content, new.subject);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, subject)
        VALUES ('delete', old.id, old.content, old.subject);
END;
CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE OF content, subject ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, subject)
        VALUES ('delete', old.id, old.content, old.subject);
    INSERT INTO memories_fts(rowid, content, subject) VALUES (new.id, new.content, new.subject);
END;

CREATE TABLE IF NOT EXISTS conversation_summaries (
    conversation_id TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
    rolling         TEXT NOT NULL DEFAULT '',
    rolling_through INTEGER NOT NULL DEFAULT 0,
    digest          TEXT,
    digest_text     TEXT,
    digest_through  INTEGER,
    excluded        INTEGER NOT NULL DEFAULT 0,
    model           TEXT,
    updated_at      TEXT NOT NULL
);
CREATE VIRTUAL TABLE IF NOT EXISTS digests_fts USING fts5(
    digest_text, content='conversation_summaries', content_rowid='rowid',
    tokenize='porter unicode61 remove_diacritics 2');
CREATE TRIGGER IF NOT EXISTS digests_ai AFTER INSERT ON conversation_summaries BEGIN
    INSERT INTO digests_fts(rowid, digest_text) VALUES (new.rowid, coalesce(new.digest_text, ''));
END;
CREATE TRIGGER IF NOT EXISTS digests_ad AFTER DELETE ON conversation_summaries BEGIN
    INSERT INTO digests_fts(digests_fts, rowid, digest_text)
        VALUES ('delete', old.rowid, coalesce(old.digest_text, ''));
END;
CREATE TRIGGER IF NOT EXISTS digests_au AFTER UPDATE OF digest_text ON conversation_summaries BEGIN
    INSERT INTO digests_fts(digests_fts, rowid, digest_text)
        VALUES ('delete', old.rowid, coalesce(old.digest_text, ''));
    INSERT INTO digests_fts(rowid, digest_text) VALUES (new.rowid, coalesce(new.digest_text, ''));
END;
"""


def migrate(conn: sqlite3.Connection) -> int:
    """Bring the database to SCHEMA_VERSION. Returns the version found before."""
    before = conn.execute("PRAGMA user_version").fetchone()[0]
    if before < 1:
        conn.executescript(V1)
        for table in ("memories_fts", "digests_fts"):
            # FTS5's own secure delete (SQLite 3.42+): deleted terms are removed
            # from the index pages rather than only marked deleted.
            try:
                conn.execute(f"INSERT INTO {table}({table}, rank) VALUES ('secure-delete', 1)")
            except sqlite3.OperationalError:
                log.warning("This SQLite has no FTS5 secure-delete; VACUUM still clears deleted text")
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.commit()
        log.info("Database upgraded to schema %s (memory tables created; memory stays off)", SCHEMA_VERSION)
    return before
