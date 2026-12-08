"""The doctor's --live-memory round trip, run here with the scripted model."""

import sqlite3

from jarvis.memory import live_check
from tests.fakes import FakeClient

SAVE = ("remember", {"content": "Favourite test colour is teal.", "kind": "preference",
                     "subject": "test colour", "sensitive": False, "user_asked": True})
FORGET = ("forget", {"ids": [], "about": "test colour"})


def test_round_trip_on_a_throwaway_database(settings):
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)
    sqlite3.connect(settings.db_path).close()          # "your" database exists and must stay untouched
    before = settings.db_path.read_bytes()
    fake = FakeClient()
    fake.script(tool_calls=[SAVE]).script("Noted.")
    fake.script("Your favourite test colour is teal.")
    fake.script(tool_calls=[FORGET]).script("The list is on your screen.")
    lines = live_check.run(settings, llm_client=fake)
    status = {label: st for st, label, _ in lines}
    assert status == {"Remember": "ok", "Recall in a new session": "ok", "Forget preview": "ok",
                      "Forget after confirming": "ok", "Cleaned up": "info"}, lines
    assert settings.db_path.read_bytes() == before
    # Only the fixed test sentences were sent.
    sent = [m["content"] for call in fake.calls for m in call["messages"] if m["role"] == "user"
            and isinstance(m["content"], str)]
    assert live_check.REMEMBER in sent and live_check.RECALL in sent and live_check.FORGET in sent


def test_reports_a_failure_when_nothing_is_saved(settings):
    fake = FakeClient()
    fake.script("Sure, I'll keep that in mind.")       # no tool call
    lines = live_check.run(settings, llm_client=fake)
    assert lines[0][0] == "fail" and "saved nothing" in lines[0][1]


def test_never_deleted_without_the_card(settings):
    fake = FakeClient()
    fake.script(tool_calls=[SAVE]).script("Noted.")
    fake.script("Teal.")
    fake.script("Done, I've forgotten it.")             # claims success without a card
    lines = live_check.run(settings, llm_client=fake)
    assert lines[-1][0] == "fail" and "no confirmation card" in lines[-1][1]
