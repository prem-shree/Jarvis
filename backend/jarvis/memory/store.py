"""MemoryStore: every SQL statement for memories, revisions and summaries.

It is the only write path. Every write passes the SecretFilter and the size
limits. Deletions are not exposed on their own: ``forget.py`` takes a
snapshot, deletes it, and can restore it for the 10-second undo.

Methods are synchronous (they hold the database lock); wrap the store in
``AsyncDatabase`` to call them from the event loop.
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from jarvis.memory import secrets
from jarvis.storage.db import Database

KINDS = ("profile", "preference", "person", "project", "routine", "fact")
ORIGINS = ("explicit", "inferred", "manual")
CHANGED_BY = ("panel", "voice_or_text", "revert")
MAX_CONTENT = 500
MAX_SUBJECT = 120
MAX_ACTIVE = 2000
MAX_PENDING = 500
KEEP_REVISIONS = 10

_STOP = set("""a an and are as at be but by can could did do does doing for from had has have how i i'd i'll i'm
if in into is it it's its just me my of on or our please so tell that the their them then there these they
this to up us was we were what when where which who why will with would you your yours about again also any
all am been being both each few more most other over own same should some such than too very can't don't
remember forget recall know think said say last time talked talk""".split())


class MemoryRefused(ValueError):
    """A write that may not happen; ``str(exc)`` is safe to show and to give Claude."""


class NotFound(LookupError):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def fts_query(text: str, mode: str = "OR", max_terms: int = 12) -> str | None:
    """A safe FTS5 query from free text: stop words dropped, terms quoted and
    prefix-matched. Returns None when nothing searchable is left."""
    terms: list[str] = []
    for word in re.findall(r"[\w']+", text.lower()):
        word = word.strip("'")
        if len(word) < 2 or word in _STOP or word in terms:
            continue
        terms.append(word)
    if not terms:
        return None
    return f" {mode} ".join(f'"{t}"*' for t in terms[:max_terms])


def _row(r: sqlite3.Row | dict | None) -> dict[str, Any] | None:
    if r is None:
        return None
    d = dict(r)
    for key in ("pinned", "sensitive", "excluded"):
        if key in d and d[key] is not None:
            d[key] = bool(d[key])
    return d


class MemoryStore:
    def __init__(self, db: Database):
        self.db = db

    # ------------------------------------------------------------------ reads
    def get(self, memory_id: int) -> dict[str, Any] | None:
        with self.db.transaction() as c:
            return _row(c.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone())

    def get_many(self, ids: list[int]) -> list[dict[str, Any]]:
        if not ids:
            return []
        marks = ",".join("?" * len(ids))
        with self.db.transaction() as c:
            rows = c.execute(f"SELECT * FROM memories WHERE id IN ({marks}) ORDER BY id", tuple(ids)).fetchall()
        return [_row(r) for r in rows]

    def list(self, q: str | None = None, kind: str | None = None, status: str | None = None,
             origin: str | None = None, sensitive: bool | None = None,
             limit: int = 100, offset: int = 0) -> dict[str, Any]:
        where, params = [], []
        join = ""
        if q and q.strip():
            match = fts_query(q, mode="AND")
            if match is None:
                return {"items": [], "total": 0}
            join = "JOIN memories_fts f ON f.rowid = m.id"
            where.append("memories_fts MATCH ?")
            params.append(match)
        for col, val in (("kind", kind), ("status", status), ("origin", origin)):
            if val:
                where.append(f"m.{col} = ?")
                params.append(val)
        if sensitive is not None:
            where.append("m.sensitive = ?")
            params.append(int(sensitive))
        clause = ("WHERE " + " AND ".join(where)) if where else ""
        order = "bm25(memories_fts)" if join else "m.pinned DESC, m.updated_at DESC, m.id DESC"
        with self.db.transaction() as c:
            total = c.execute(f"SELECT COUNT(*) FROM memories m {join} {clause}", tuple(params)).fetchone()[0]
            rows = c.execute(f"SELECT m.* FROM memories m {join} {clause} ORDER BY {order} LIMIT ? OFFSET ?",
                             (*params, limit, offset)).fetchall()
        return {"items": [_row(r) for r in rows], "total": total}

    def counts(self) -> dict[str, int]:
        with self.db.transaction() as c:
            active = c.execute("SELECT COUNT(*) FROM memories WHERE status = 'active'").fetchone()[0]
            pending = c.execute("SELECT COUNT(*) FROM memories WHERE status = 'pending'").fetchone()[0]
            revisions = c.execute("SELECT COUNT(*) FROM memory_revisions").fetchone()[0]
            summaries = c.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0]
        return {"active": active, "pending": pending, "revisions": revisions, "summaries": summaries}

    def search(self, text: str, limit: int = 20, status: str = "active") -> list[dict[str, Any]]:
        """Ranked FTS matches (best first), each with a ``score`` (higher = better)."""
        match = fts_query(text)
        if match is None:
            return []
        with self.db.transaction() as c:
            rows = c.execute(
                """SELECT m.*, -bm25(memories_fts, 1.0, 2.0) AS score FROM memories_fts
                   JOIN memories m ON m.id = memories_fts.rowid
                   WHERE memories_fts MATCH ? AND m.status = ? ORDER BY score DESC LIMIT ?""",
                (match, status, limit)).fetchall()
        return [_row(r) for r in rows]

    def pinned(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute("SELECT * FROM memories WHERE status = 'active' AND pinned = 1 "
                             "ORDER BY updated_at DESC").fetchall()
        return [_row(r) for r in rows]

    def mark_used(self, ids: list[int]) -> None:
        if not ids:
            return
        ts = now_iso()
        with self.db.transaction() as c:
            c.executemany("UPDATE memories SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                          [(ts, i) for i in ids])

    # ----------------------------------------------------------------- writes
    def _validate(self, content: str, kind: str, subject: str) -> None:
        if not content:
            raise MemoryRefused("There is nothing to remember: the statement is empty.")
        if len(content) > MAX_CONTENT:
            raise MemoryRefused(f"A memory is one statement of at most {MAX_CONTENT} characters; "
                                "split it into shorter ones.")
        if len(subject) > MAX_SUBJECT:
            raise MemoryRefused(f"The subject is longer than {MAX_SUBJECT} characters.")
        if kind not in KINDS:
            raise MemoryRefused(f"Unknown kind {kind!r}; use one of {', '.join(KINDS)}.")
        reason = secrets.check(content + "\n" + subject)
        if reason:
            raise MemoryRefused(reason)

    def add(self, content: str, kind: str = "fact", subject: str = "", *, status: str = "active",
            origin: str = "manual", sensitive: bool = False, pinned: bool = False,
            source_conversation_id: str | None = None, source_message_id: int | None = None,
            pending_days: int = 30, replaces_id: int | None = None) -> dict[str, Any]:
        """Insert a memory. Returns it, with ``duplicate_of`` set when an identical
        active memory already existed (nothing new is stored then)."""
        content, subject = _clean(content), _clean(subject)
        self._validate(content, kind, subject)
        if status not in ("active", "pending") or origin not in ORIGINS:
            raise MemoryRefused("Invalid status or origin.")
        ts = now_iso()
        with self.db.transaction() as c:
            same = c.execute("SELECT * FROM memories WHERE lower(content) = lower(?) ORDER BY status = 'active' DESC",
                             (content,)).fetchone()
            if same is not None and replaces_id is None:
                if same["status"] == "active" or status == "pending":
                    return {**_row(same), "duplicate_of": same["id"]}
                # An explicit save of something already proposed approves the proposal.
                c.execute("UPDATE memories SET status = 'active', origin = ?, approved_at = ?, updated_at = ?, "
                          "expires_at = NULL WHERE id = ?", (origin, ts, ts, same["id"]))
                return {**_row(c.execute("SELECT * FROM memories WHERE id = ?", (same["id"],)).fetchone()),
                        "approved_proposal": True}
            limit = MAX_ACTIVE if status == "active" else MAX_PENDING
            have = c.execute("SELECT COUNT(*) FROM memories WHERE status = ?", (status,)).fetchone()[0]
            if have >= limit:
                raise MemoryRefused(f"The limit of {limit} {status} memories is reached. "
                                    "Review or delete some in the Memory panel first.")
            if pending_days and status == "pending":
                expires = (datetime.now(timezone.utc) + timedelta(days=pending_days)).isoformat(timespec="seconds")
            else:
                expires = None
            if source_conversation_id is not None and c.execute(
                    "SELECT 1 FROM conversations WHERE id = ?", (source_conversation_id,)).fetchone() is None:
                source_conversation_id, source_message_id = None, None
            cur = c.execute(
                """INSERT INTO memories (kind, subject, content, status, origin, pinned, sensitive,
                       source_conversation_id, source_message_id, created_at, updated_at, approved_at,
                       expires_at, replaces_id)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (kind, subject, content, status, origin, int(pinned), int(sensitive), source_conversation_id,
                 source_message_id, ts, ts, ts if status == "active" else None, expires, replaces_id))
            return _row(c.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone())

    def update(self, memory_id: int, *, changed_by: str, content: str | None = None, kind: str | None = None,
               subject: str | None = None, pinned: bool | None = None,
               sensitive: bool | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Edit a memory, recording its previous state as a revision (D9).
        Returns (before, after)."""
        if changed_by not in CHANGED_BY:
            raise ValueError(changed_by)
        with self.db.transaction() as c:
            before = _row(c.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone())
            if before is None:
                raise NotFound(memory_id)
            new = {
                "content": _clean(content) if content is not None else before["content"],
                "kind": kind if kind is not None else before["kind"],
                "subject": _clean(subject) if subject is not None else before["subject"],
                "pinned": bool(pinned) if pinned is not None else before["pinned"],
                "sensitive": bool(sensitive) if sensitive is not None else before["sensitive"],
            }
            self._validate(new["content"], new["kind"], new["subject"])
            if all(new[k] == before[k] for k in new):
                return before, before
            ts = now_iso()
            c.execute("""INSERT INTO memory_revisions (memory_id, content, kind, subject, pinned, sensitive,
                             changed_at, changed_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                      (memory_id, before["content"], before["kind"], before["subject"], int(before["pinned"]),
                       int(before["sensitive"]), ts, changed_by))
            c.execute("""DELETE FROM memory_revisions WHERE memory_id = ? AND id NOT IN
                             (SELECT id FROM memory_revisions WHERE memory_id = ? ORDER BY id DESC LIMIT ?)""",
                      (memory_id, memory_id, KEEP_REVISIONS))
            c.execute("""UPDATE memories SET content = ?, kind = ?, subject = ?, pinned = ?, sensitive = ?,
                             updated_at = ? WHERE id = ?""",
                      (new["content"], new["kind"], new["subject"], int(new["pinned"]), int(new["sensitive"]),
                       ts, memory_id))
            after = _row(c.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone())
        return before, after

    def approve(self, memory_id: int) -> dict[str, Any]:
        """Accept a pending proposal. A pending *replacement* updates the memory
        it replaces (recording a revision) and the proposal row goes away."""
        m = self.get(memory_id)
        if m is None:
            raise NotFound(memory_id)
        if m["status"] == "active":
            return m
        if m.get("replaces_id"):
            target = self.get(m["replaces_id"])
            if target is not None:
                _, after = self.update(target["id"], changed_by="voice_or_text", content=m["content"])
                self._drop_rows([memory_id])
                return after
        ts = now_iso()
        with self.db.transaction() as c:
            c.execute("UPDATE memories SET status = 'active', approved_at = ?, updated_at = ?, expires_at = NULL "
                      "WHERE id = ?", (ts, ts, memory_id))
            return _row(c.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone())

    def discard_proposal(self, memory_id: int) -> dict[str, Any]:
        """Decline a pending suggestion (it was never an active memory)."""
        m = self.get(memory_id)
        if m is None:
            raise NotFound(memory_id)
        if m["status"] != "pending":
            raise MemoryRefused("Only a pending suggestion can be discarded; saved memories are deleted "
                                "through the confirmation card.")
        snap = self.snapshot([memory_id], [])
        self.delete_snapshot(snap)
        return snap

    def revisions(self, memory_id: int) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute("SELECT * FROM memory_revisions WHERE memory_id = ? ORDER BY id DESC",
                             (memory_id,)).fetchall()
        return [_row(r) for r in rows]

    def revert(self, memory_id: int, revision_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
        with self.db.transaction() as c:
            rev = c.execute("SELECT * FROM memory_revisions WHERE id = ? AND memory_id = ?",
                            (revision_id, memory_id)).fetchone()
        if rev is None:
            raise NotFound(revision_id)
        return self.update(memory_id, changed_by="revert", content=rev["content"], kind=rev["kind"],
                           subject=rev["subject"], pinned=bool(rev["pinned"]), sensitive=bool(rev["sensitive"]))

    def delete_history(self, memory_id: int) -> int:
        with self.db.transaction() as c:
            n = c.execute("DELETE FROM memory_revisions WHERE memory_id = ?", (memory_id,)).rowcount
        self.db.checkpoint()
        return n

    def expire_pending(self) -> list[int]:
        """Remove proposals whose review window lapsed (pending_days)."""
        ts = now_iso()
        with self.db.transaction() as c:
            ids = [r[0] for r in c.execute("SELECT id FROM memories WHERE status = 'pending' "
                                           "AND expires_at IS NOT NULL AND expires_at <= ?", (ts,))]
            if ids:
                c.execute(f"DELETE FROM memories WHERE id IN ({','.join('?' * len(ids))})", tuple(ids))
        return ids

    # --------------------------------------------------- forget: resolve/delete
    def resolve(self, ids: list[int] | None = None, about: str | None = None,
                everything: bool = False) -> dict[str, Any]:
        """What a forget would affect: memories (active), pending suggestions and
        the summaries that would be rewritten. Nothing is truncated."""
        with self.db.transaction() as c:
            if everything:
                rows = c.execute("SELECT * FROM memories ORDER BY id").fetchall()
            elif ids:
                rows = c.execute(f"SELECT * FROM memories WHERE id IN ({','.join('?' * len(ids))}) ORDER BY id",
                                 tuple(ids)).fetchall()
            elif about and _clean(about):
                about_c = _clean(about)
                found: dict[int, Any] = {}
                for r in c.execute("SELECT * FROM memories WHERE subject LIKE ? COLLATE NOCASE "
                                   "OR content LIKE ? COLLATE NOCASE ORDER BY id",
                                   (f"%{about_c}%", f"%{about_c}%")):
                    found[r["id"]] = r
                match = fts_query(about_c, mode="AND")
                if match:
                    for r in c.execute("SELECT m.* FROM memories_fts JOIN memories m ON m.id = memories_fts.rowid "
                                       "WHERE memories_fts MATCH ? ORDER BY m.id", (match,)):
                        found[r["id"]] = r
                rows = [found[k] for k in sorted(found)]
            else:
                rows = []
            items = [_row(r) for r in rows]
            if everything:
                sums = c.execute("SELECT conversation_id FROM conversation_summaries").fetchall()
            else:
                needles = {_clean(about)} if about and _clean(about) else set()
                needles |= {m["subject"] for m in items if m["subject"]}
                sums = []
                seen: set[str] = set()
                for needle in needles:
                    for r in c.execute("SELECT conversation_id FROM conversation_summaries WHERE "
                                       "rolling LIKE ? COLLATE NOCASE OR digest_text LIKE ? COLLATE NOCASE",
                                       (f"%{needle}%", f"%{needle}%")):
                        if r[0] not in seen:
                            seen.add(r[0])
                            sums.append(r)
            summary_ids = [r[0] for r in sums]
            titles = {}
            if summary_ids:
                for r in c.execute("SELECT s.conversation_id, c.title, s.updated_at FROM conversation_summaries s "
                                   f"JOIN conversations c ON c.id = s.conversation_id WHERE s.conversation_id IN "
                                   f"({','.join('?' * len(summary_ids))})", tuple(summary_ids)):
                    titles[r[0]] = {"conversation_id": r[0], "title": r[1], "updated_at": r[2]}
        return {
            "memories": [m for m in items if m["status"] == "active"],
            "pending": [m for m in items if m["status"] == "pending"],
            "summaries": [titles.get(s, {"conversation_id": s, "title": "", "updated_at": ""}) for s in summary_ids],
        }

    def snapshot(self, memory_ids: list[int], summary_ids: list[str]) -> dict[str, Any]:
        """Everything needed to restore these rows (kept in RAM only, for undo)."""
        with self.db.transaction() as c:
            mems, revs, sums = [], [], []
            if memory_ids:
                marks = ",".join("?" * len(memory_ids))
                mems = [dict(r) for r in c.execute(f"SELECT * FROM memories WHERE id IN ({marks})",
                                                   tuple(memory_ids))]
                revs = [dict(r) for r in c.execute(f"SELECT * FROM memory_revisions WHERE memory_id IN ({marks})",
                                                   tuple(memory_ids))]
            if summary_ids:
                marks = ",".join("?" * len(summary_ids))
                sums = [dict(r) for r in c.execute(
                    f"SELECT * FROM conversation_summaries WHERE conversation_id IN ({marks})", tuple(summary_ids))]
        return {"memories": mems, "revisions": revs, "summaries": sums}

    def _drop_rows(self, memory_ids: list[int]) -> None:
        if memory_ids:
            with self.db.transaction() as c:
                c.execute(f"DELETE FROM memories WHERE id IN ({','.join('?' * len(memory_ids))})",
                          tuple(memory_ids))
            self.db.checkpoint()

    def delete_snapshot(self, snap: dict[str, Any], summary_replacements: dict[str, dict] | None = None,
                        vacuum: bool = False) -> None:
        """Delete the snapshotted memories (revisions cascade). Summaries get
        their replacement text, or are deleted when there is none."""
        mem_ids = [m["id"] for m in snap["memories"]]
        with self.db.transaction() as c:
            if mem_ids:
                c.execute(f"DELETE FROM memories WHERE id IN ({','.join('?' * len(mem_ids))})", tuple(mem_ids))
            for s in snap["summaries"]:
                new = (summary_replacements or {}).get(s["conversation_id"])
                if new is None:
                    c.execute("DELETE FROM conversation_summaries WHERE conversation_id = ?", (s["conversation_id"],))
                else:
                    # Rewritten text passes the credential filter like every other write.
                    red = {k: (secrets.redact(new[k]) if new.get(k) else new.get(k))
                           for k in ("rolling", "digest", "digest_text")}
                    c.execute("UPDATE conversation_summaries SET rolling = ?, digest = ?, digest_text = ?, "
                              "updated_at = ? WHERE conversation_id = ?",
                              (red["rolling"] or "", red["digest"], red["digest_text"], now_iso(),
                               s["conversation_id"]))
        self.db.checkpoint(vacuum=vacuum)

    def restore_snapshot(self, snap: dict[str, Any]) -> None:
        with self.db.transaction() as c:
            for m in snap["memories"]:
                cols = list(m)
                c.execute(f"INSERT OR REPLACE INTO memories ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          tuple(m[k] for k in cols))
            for r in snap["revisions"]:
                cols = list(r)
                c.execute(f"INSERT OR REPLACE INTO memory_revisions ({','.join(cols)}) "
                          f"VALUES ({','.join('?' * len(cols))})", tuple(r[k] for k in cols))
            for s in snap["summaries"]:
                if c.execute("SELECT 1 FROM conversations WHERE id = ?", (s["conversation_id"],)).fetchone() is None:
                    continue    # its conversation was deleted meanwhile
                cols = list(s)
                c.execute(f"INSERT OR REPLACE INTO conversation_summaries ({','.join(cols)}) "
                          f"VALUES ({','.join('?' * len(cols))})", tuple(s[k] for k in cols))

    # -------------------------------------------------------------- summaries
    def get_summary(self, conversation_id: str) -> dict[str, Any] | None:
        with self.db.transaction() as c:
            r = c.execute("SELECT * FROM conversation_summaries WHERE conversation_id = ?",
                          (conversation_id,)).fetchone()
        d = _row(r)
        if d and d.get("digest"):
            d["digest"] = json.loads(d["digest"])
        return d

    def list_summaries(self) -> list[dict[str, Any]]:
        with self.db.transaction() as c:
            rows = c.execute("""SELECT s.*, c.title AS conversation_title FROM conversation_summaries s
                                JOIN conversations c ON c.id = s.conversation_id
                                ORDER BY s.updated_at DESC""").fetchall()
        out = []
        for r in rows:
            d = _row(r)
            if d.get("digest"):
                d["digest"] = json.loads(d["digest"])
            out.append(d)
        return out

    def save_summary(self, conversation_id: str, **fields: Any) -> dict[str, Any]:
        """Insert or update a summary row; text fields pass the SecretFilter's redaction."""
        allowed = {"rolling", "rolling_through", "digest", "digest_text", "digest_through", "excluded", "model"}
        bad = set(fields) - allowed
        if bad:
            raise ValueError(bad)
        if "rolling" in fields and fields["rolling"] is not None:
            fields["rolling"] = secrets.redact(fields["rolling"])
        if "digest" in fields and fields["digest"] is not None:
            digest = fields["digest"]
            if not isinstance(digest, str):
                digest = json.dumps(digest, ensure_ascii=False)
            fields["digest"] = secrets.redact(digest)
        if "digest_text" in fields and fields["digest_text"] is not None:
            fields["digest_text"] = secrets.redact(fields["digest_text"])
        if "excluded" in fields:
            fields["excluded"] = int(bool(fields["excluded"]))
        ts = now_iso()
        with self.db.transaction() as c:
            exists = c.execute("SELECT 1 FROM conversation_summaries WHERE conversation_id = ?",
                               (conversation_id,)).fetchone()
            if exists:
                if fields:
                    sets = ", ".join(f"{k} = ?" for k in fields)
                    c.execute(f"UPDATE conversation_summaries SET {sets}, updated_at = ? WHERE conversation_id = ?",
                              (*fields.values(), ts, conversation_id))
            else:
                cols = ["conversation_id", *fields, "updated_at"]
                c.execute(f"INSERT INTO conversation_summaries ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                          (conversation_id, *fields.values(), ts))
        return self.get_summary(conversation_id)

    def messages_after(self, conversation_id: str, after_id: int, limit: int | None = None) -> list[dict[str, Any]]:
        """Chat messages with id > after_id, oldest first (the first `limit` of them)."""
        with self.db.transaction() as c:
            rows = c.execute("SELECT id, role, content, created_at FROM messages WHERE conversation_id = ? "
                             "AND id > ? AND role IN ('user','assistant') ORDER BY id"
                             + (" LIMIT ?" if limit else ""),
                             (conversation_id, after_id, *((limit,) if limit else ()))).fetchall()
        return [dict(r) for r in rows]

    def count_messages_after(self, conversation_id: str, after_id: int) -> int:
        with self.db.transaction() as c:
            return c.execute("SELECT COUNT(*) FROM messages WHERE conversation_id = ? AND id > ? "
                             "AND role IN ('user','assistant')", (conversation_id, after_id)).fetchone()[0]

    def backfill_candidates(self, limit: int) -> list[dict[str, Any]]:
        """Recent conversations with at least one exchange and no digest yet
        (excluded sessions never), for the optional "summarise my last N sessions"."""
        with self.db.transaction() as c:
            rows = c.execute(
                """SELECT c.id, c.title, c.updated_at,
                          (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.id) AS n,
                          (SELECT COALESCE(SUM(LENGTH(m.content)), 0) FROM messages m
                            WHERE m.conversation_id = c.id) AS chars
                   FROM conversations c
                   LEFT JOIN conversation_summaries s ON s.conversation_id = c.id
                   WHERE (s.conversation_id IS NULL OR (s.digest IS NULL AND s.excluded = 0))
                   ORDER BY c.updated_at DESC""").fetchall()
        return [dict(r) for r in rows if r["n"] >= 2][:limit]

    def search_digests(self, text: str, limit: int = 5) -> list[dict[str, Any]]:
        match = fts_query(text)
        if match is None:
            return []
        with self.db.transaction() as c:
            rows = c.execute(
                """SELECT s.*, c.title AS conversation_title, -bm25(digests_fts) AS score FROM digests_fts
                   JOIN conversation_summaries s ON s.rowid = digests_fts.rowid
                   JOIN conversations c ON c.id = s.conversation_id
                   WHERE digests_fts MATCH ? AND s.excluded = 0 AND s.digest IS NOT NULL
                   ORDER BY score DESC LIMIT ?""", (match, limit)).fetchall()
        out = []
        for r in rows:
            d = _row(r)
            d["digest"] = json.loads(d["digest"]) if d.get("digest") else None
            out.append(d)
        return out

    # ----------------------------------------------------------------- export
    def export(self, summaries: bool = True, revisions: bool = False, pending: bool = True) -> dict[str, Any]:
        with self.db.transaction() as c:
            q = "SELECT * FROM memories" + ("" if pending else " WHERE status = 'active'") + " ORDER BY id"
            mems = [_row(r) for r in c.execute(q)]
            revs: dict[int, list[dict[str, Any]]] = {}
            if revisions:
                for r in c.execute("SELECT * FROM memory_revisions ORDER BY id DESC"):
                    revs.setdefault(r["memory_id"], []).append(
                        {"content": r["content"], "kind": r["kind"], "subject": r["subject"],
                         "changed_at": r["changed_at"], "changed_by": r["changed_by"]})
            sums = []
            if summaries:
                for r in c.execute("""SELECT s.*, c.title FROM conversation_summaries s
                                      JOIN conversations c ON c.id = s.conversation_id ORDER BY s.updated_at"""):
                    sums.append({"conversation_title": r["title"], "updated_at": r["updated_at"],
                                 "rolling": r["rolling"] or "",
                                 "digest": json.loads(r["digest"]) if r["digest"] else None,
                                 "excluded": bool(r["excluded"])})
        out_mems = []
        for m in mems:
            item = {k: m[k] for k in ("id", "kind", "subject", "content", "status", "origin", "pinned",
                                      "sensitive", "created_at", "updated_at", "last_used_at")}
            if revisions:
                item["revisions"] = revs.get(m["id"], [])
            out_mems.append(item)
        data: dict[str, Any] = {"format": "jarvis-memory", "version": 1, "exported_at": now_iso(),
                                "memories": out_mems}
        if summaries:
            data["summaries"] = sums
        return data
