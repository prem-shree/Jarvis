import sqlite3

import pytest

from jarvis.memory.schema import SCHEMA_VERSION
from jarvis.memory.store import MAX_CONTENT, MemoryRefused, MemoryStore, fts_query
from jarvis.storage.db import Database

PHASE3_SCHEMA = """
CREATE TABLE conversations (id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
CREATE TABLE messages (id INTEGER PRIMARY KEY AUTOINCREMENT, conversation_id TEXT NOT NULL REFERENCES conversations(id)
    ON DELETE CASCADE, role TEXT NOT NULL, content TEXT NOT NULL, meta TEXT NOT NULL DEFAULT '{}', created_at TEXT NOT NULL);
CREATE TABLE activity_log (id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT NOT NULL, category TEXT NOT NULL,
    action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'ok');
CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL);
INSERT INTO conversations VALUES ('c1', 'Old chat', '2026-12-01T10:00:00+00:00', '2026-12-01T10:00:00+00:00');
INSERT INTO messages (conversation_id, role, content, created_at) VALUES ('c1', 'user', 'hello', '2026-12-01T10:00:00+00:00');
INSERT INTO settings VALUES ('voice_prefs', '{"speed": 1.2}', '2026-12-01T10:00:00+00:00');
"""


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "m.db")
    yield d
    d.close()


@pytest.fixture
def store(db):
    return MemoryStore(db)


def test_phase3_database_upgrades_in_place_with_memory_off(tmp_path):
    path = tmp_path / "old.db"
    c = sqlite3.connect(path)
    c.executescript(PHASE3_SCHEMA)
    c.commit()
    c.close()
    db = Database(path)
    try:
        with db.transaction() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master")}
            assert {"memories", "memory_revisions", "memories_fts", "conversation_summaries"} <= tables
            assert conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM conversation_summaries").fetchone()[0] == 0
            assert conn.execute("PRAGMA secure_delete").fetchone()[0] == 1
        assert db.get_setting("memory_prefs") is None           # nothing enabled by the migration
        assert db.get_setting("voice_prefs") == {"speed": 1.2}  # Phase 3 data intact
        assert [m["content"] for m in db.get_messages("c1")] == ["hello"]
    finally:
        db.close()
    Database(path).close()                                       # re-opening is a no-op


def test_add_list_search_and_fts_follow_edits(store):
    a = store.add("Takes coffee black, no sugar.", "preference", "coffee")
    store.add("Sister Priya lives in Leeds.", "person", "Priya (sister)")
    assert [m["id"] for m in store.list(q="coffee")["items"]] == [a["id"]]
    store.update(a["id"], changed_by="panel", content="Takes tea with milk now.")
    assert store.list(q="black sugar")["items"] == []           # old text left the index
    assert store.list(q="milk")["total"] == 1 and store.list(q="coffee")["total"] == 1  # subject kept
    assert store.search("where does Priya live")[0]["subject"] == "Priya (sister)"


def test_write_limits_and_credentials_are_refused(store):
    with pytest.raises(MemoryRefused, match="password manager"):
        store.add("my bank password is hunter2")
    with pytest.raises(MemoryRefused, match="password manager"):
        store.add("Bank login", subject="PIN: 4821")
    with pytest.raises(MemoryRefused):
        store.add("x" * (MAX_CONTENT + 1))
    with pytest.raises(MemoryRefused):
        store.add("   ")
    m = store.add("Likes jazz.")
    with pytest.raises(MemoryRefused, match="password manager"):
        store.update(m["id"], changed_by="panel", content="password: Tr0ub4dor&3")
    assert store.get(m["id"])["content"] == "Likes jazz."


def test_duplicates_and_explicit_save_approves_a_proposal(store):
    first = store.add("Likes jazz.")
    assert store.add("likes  JAZZ.")["duplicate_of"] == first["id"]
    p = store.add("Owns a red bicycle.", status="pending", origin="inferred")
    assert p["status"] == "pending" and p["expires_at"]
    saved = store.add("Owns a red bicycle.", origin="explicit")
    assert saved["id"] == p["id"] and saved["status"] == "active" and saved["approved_proposal"]
    assert store.counts()["pending"] == 0


def test_revisions_keep_last_ten_revert_and_delete_history(store):
    m = store.add("v0")
    for i in range(1, 13):
        store.update(m["id"], changed_by="panel", content=f"v{i}")
    revs = store.revisions(m["id"])
    assert len(revs) == 10 and revs[0]["content"] == "v11" and revs[-1]["content"] == "v2"
    before, after = store.revert(m["id"], revs[5]["id"])
    assert after["content"] == revs[5]["content"] and before["content"] == "v12"
    assert store.revisions(m["id"])[0]["changed_by"] == "revert"   # reverting is undoable too
    assert store.delete_history(m["id"]) == 10
    assert store.revisions(m["id"]) == [] and store.get(m["id"])["content"] == revs[5]["content"]


def test_pending_replacement_applies_on_approval(store):
    m = store.add("Takes coffee black.", "preference", "coffee")
    p = store.add("Takes coffee with milk.", "preference", "coffee", status="pending", origin="inferred",
                  replaces_id=m["id"])
    after = store.approve(p["id"])
    assert after["id"] == m["id"] and after["content"] == "Takes coffee with milk."
    assert store.get(p["id"]) is None and store.revisions(m["id"])[0]["content"] == "Takes coffee black."


def test_deleted_text_is_gone_from_the_database_file(tmp_path):
    path = tmp_path / "sd.db"
    db = Database(path)
    store = MemoryStore(db)
    m = store.add("The zqxjvbwk code name is purple.", subject="zqxjvbwk")
    store.update(m["id"], changed_by="panel", content="The zqxjvbwk project is done.")
    snap = store.snapshot([m["id"]], [])
    store.delete_snapshot(snap)
    db.close()
    raw = b"".join(p.read_bytes() for p in tmp_path.iterdir() if p.name.startswith("sd.db"))
    assert b"zqxjvbwk" not in raw and b"purple" not in raw


def test_resolve_lists_every_match_and_snapshot_round_trip(store, db):
    conv = db.create_conversation("Trip")
    ids = [store.add(f"Priya fact {i}", "person", "Priya")["id"] for i in range(40)]
    store.add("Priya suggestion", "person", "Priya", status="pending", origin="inferred")
    store.add("Unrelated", "fact", "lunch")
    store.save_summary(conv["id"], rolling="We planned Priya's visit.", digest={"title": "Trip",
                       "summary": "Priya visits", "decisions": [], "open_threads": []}, digest_text="Trip Priya visits")
    r = store.resolve(about="priya")
    assert len(r["memories"]) == 40 and len(r["pending"]) == 1 and len(r["summaries"]) == 1
    assert r["summaries"][0]["title"] == "Trip"
    snap = store.snapshot(ids + [r["pending"][0]["id"]], [conv["id"]])
    store.delete_snapshot(snap)
    assert store.counts() == {"active": 1, "pending": 0, "revisions": 0, "summaries": 0}
    assert db.get_conversation(conv["id"]) is not None                 # conversations untouched
    store.restore_snapshot(snap)
    assert store.counts()["active"] == 41 and store.get_summary(conv["id"])["rolling"].startswith("We planned")
    assert store.list(q="Priya")["total"] == 41                         # FTS re-indexed on restore


def test_export_format(store, db):
    conv = db.create_conversation("Trip")
    m = store.add("Likes jazz.", "preference", "music")
    store.update(m["id"], changed_by="panel", content="Likes jazz and blues.")
    store.add("Maybe likes golf.", status="pending", origin="inferred")
    store.save_summary(conv["id"], digest={"title": "T", "summary": "S", "decisions": [], "open_threads": []},
                       digest_text="T S")
    data = store.export()
    assert data["format"] == "jarvis-memory" and data["version"] == 1
    assert len(data["memories"]) == 2 and "revisions" not in data["memories"][0]
    assert data["summaries"][0]["digest"]["summary"] == "S"
    full = store.export(revisions=True, pending=False, summaries=False)
    assert len(full["memories"]) == 1 and full["memories"][0]["revisions"][0]["content"] == "Likes jazz."
    assert "summaries" not in full


def test_summaries_are_redacted_on_write(store, db):
    conv = db.create_conversation("Wifi")
    s = store.save_summary(conv["id"], rolling="Set up wifi; the password is Tr0ub4dor&3.")
    assert "Tr0ub4dor" not in s["rolling"] and "[credential removed]" in s["rolling"]


def test_fts_query_is_safe():
    assert fts_query('what about "Priya" OR NEAR(x) *') == '"priya"* OR "near"*'
    assert fts_query("what is it") is None
