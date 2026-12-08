from jarvis.storage.db import Database


def test_conversation_and_messages_roundtrip(tmp_path):
    db = Database(tmp_path / "t.db")
    conv = db.create_conversation("Hello")
    for i in range(5):
        db.add_message(conv["id"], "user" if i % 2 == 0 else "assistant", f"m{i}", {"i": i})

    all_msgs = db.get_messages(conv["id"])
    assert [m["content"] for m in all_msgs] == ["m0", "m1", "m2", "m3", "m4"]
    assert all_msgs[1]["meta"] == {"i": 1}

    window = db.get_messages(conv["id"], limit=2)
    assert [m["content"] for m in window] == ["m3", "m4"]  # most recent, chronological

    listed = db.list_conversations()
    assert listed[0]["id"] == conv["id"] and listed[0]["message_count"] == 5


def test_delete_cascades(tmp_path):
    db = Database(tmp_path / "t.db")
    conv = db.create_conversation("x")
    db.add_message(conv["id"], "user", "hi")
    assert db.delete_conversation(conv["id"])
    assert db.get_conversation(conv["id"]) is None
    assert db.get_messages(conv["id"]) == []
    assert not db.delete_conversation(conv["id"])


def test_activity_log_is_newest_first(tmp_path):
    db = Database(tmp_path / "t.db")
    db.log_activity("system", "a")
    db.log_activity("system", "b", "x" * 1000)
    rows = db.recent_activity()
    assert [r["action"] for r in rows] == ["b", "a"]
    assert len(rows[0]["detail"]) == 500
