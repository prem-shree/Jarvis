"""Milestone 1: REST API, ForgetRequest (preview -> confirm -> undo), prefs."""

import pytest


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock(client):
    c = Clock()
    client.app.state.memory.forget.clock = c
    return c


def enable(client):
    r = client.put("/api/memory/settings", json={"enabled": True})
    assert r.status_code == 200 and r.json()["enabled"] is True


def add(client, content, **kw):
    r = client.post("/api/memory", json={"content": content, **kw})
    assert r.status_code == 200, r.text
    return r.json()


def activity_text(client):
    return " ".join(f"{a['action']} {a['detail']}" for a in client.get("/api/activity?limit=1000").json())


def test_memory_is_off_by_default_and_manual_add_is_refused(client):
    prefs = client.get("/api/memory/settings").json()
    assert prefs["enabled"] is False and prefs["voice_confirm_deletions"] is False and prefs["intro_seen"] is False
    r = client.post("/api/memory", json={"content": "Likes jazz."})
    assert r.status_code == 409 and "switched off" in r.json()["detail"]
    assert client.get("/api/memory").json()["counts"]["active"] == 0


def test_panel_stays_usable_while_off(client):
    enable(client)
    m = add(client, "Likes jazz.", kind="preference", subject="music")
    client.put("/api/memory/settings", json={"enabled": False})
    assert client.get("/api/memory").json()["total"] == 1                     # view
    assert client.get("/api/memory?q=jazz").json()["total"] == 1              # search
    r = client.patch(f"/api/memory/{m['id']}", json={"content": "Likes jazz and blues."})
    assert r.status_code == 200                                               # edit
    assert client.get("/api/memory/export").status_code == 200                # export
    req = client.post("/api/memory/forget", json={"ids": [m["id"]]}).json()["request"]
    assert client.post(f"/api/memory/forget/{req['request_id']}/confirm").json()["status"] == "deleted"
    assert "memory disabled nothing deleted" in activity_text(client)


def test_no_endpoint_deletes_without_a_forget_request(client):
    enable(client)
    m = add(client, "Likes jazz.")
    assert client.delete(f"/api/memory/{m['id']}").status_code == 405
    assert client.get("/api/memory").json()["total"] == 1


@pytest.mark.parametrize("n", [1, 3, 40])
def test_preview_lists_all_matches_and_nothing_is_deleted_before_confirm(client, n):
    enable(client)
    ids = [add(client, f"Priya detail number {i}", kind="person", subject="Priya")["id"] for i in range(n)]
    add(client, "Unrelated lunch preference")
    r = client.post("/api/memory/forget", json={"about": "Priya"}).json()["request"]
    assert sorted(m["id"] for m in r["memories"]) == ids and r["conversations_deleted"] is False
    assert client.get("/api/memory").json()["total"] == n + 1                 # nothing deleted yet
    done = client.post(f"/api/memory/forget/{r['request_id']}/confirm").json()
    assert done["status"] == "deleted" and done["count"] == n and done["undo_id"]
    assert client.get("/api/memory").json()["total"] == 1


def test_undo_restores_within_ten_seconds_and_not_after(client, clock):
    enable(client)
    ids = [add(client, f"Priya fact {i}", subject="Priya")["id"] for i in range(3)]
    r = client.post("/api/memory/forget", json={"ids": ids}).json()["request"]
    undo_id = client.post(f"/api/memory/forget/{r['request_id']}/confirm").json()["undo_id"]
    clock.t += 9.5
    assert client.post(f"/api/memory/undo/{undo_id}").json()["ids"] == ids
    assert client.get("/api/memory").json()["total"] == 3
    # Second deletion: undo arrives too late.
    r = client.post("/api/memory/forget", json={"ids": ids}).json()["request"]
    undo_id = client.post(f"/api/memory/forget/{r['request_id']}/confirm").json()["undo_id"]
    clock.t += 10.5
    late = client.post(f"/api/memory/undo/{undo_id}")
    assert late.status_code == 409
    assert client.get("/api/memory").json()["total"] == 0
    log = activity_text(client)
    assert "forget confirmed 3 items, 0 summaries (by button)" in log and "forget undone" in log
    assert "Priya fact" not in log                                            # events, never memory text


def test_cancel_and_close_invalidate_the_request(client):
    enable(client)
    m = add(client, "Likes jazz.")
    r = client.post("/api/memory/forget", json={"ids": [m["id"]]}).json()["request"]
    assert client.post(f"/api/memory/forget/{r['request_id']}/cancel").json()["cancelled"] is True
    late = client.post(f"/api/memory/forget/{r['request_id']}/confirm")
    assert late.status_code == 409 and late.json()["detail"]["code"] == "forget_invalid"
    assert client.get("/api/memory").json()["total"] == 1
    # A new forget of the same item gets a new id.
    r2 = client.post("/api/memory/forget", json={"ids": [m["id"]]}).json()["request"]
    assert r2["request_id"] != r["request_id"]


def test_expired_request_is_refused(client, clock):
    enable(client)
    m = add(client, "Likes jazz.")
    r = client.post("/api/memory/forget", json={"ids": [m["id"]]}).json()["request"]
    clock.t += 601
    late = client.post(f"/api/memory/forget/{r['request_id']}/confirm")
    assert late.status_code == 409 and late.json()["detail"]["reason"] == "expired"
    assert client.get("/api/memory").json()["total"] == 1
    assert "forget cancelled (expired)" in activity_text(client)


def test_list_changing_between_preview_and_confirm_needs_a_new_confirmation(client):
    enable(client)
    add(client, "Priya lives in Leeds.", subject="Priya")
    r = client.post("/api/memory/forget", json={"about": "Priya"}).json()["request"]
    add(client, "Priya is visiting on 14 December.", subject="Priya")
    changed = client.post(f"/api/memory/forget/{r['request_id']}/confirm").json()
    assert changed["status"] == "changed" and len(changed["request"]["memories"]) == 2
    assert client.get("/api/memory").json()["total"] == 2                      # nothing deleted
    done = client.post(f"/api/memory/forget/{r['request_id']}/confirm").json()
    assert done["status"] == "deleted" and done["count"] == 2


def test_forget_everything_needs_typed_confirmation_and_keeps_conversations(client, fake_client):
    enable(client)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "Hello"})
        while ws.receive_json()["type"] != "done":
            pass
    for i in range(3):
        add(client, f"fact {i}")
    r = client.post("/api/memory/forget", json={"all": True}).json()["request"]
    assert r["requires_typed"] == "FORGET"
    assert client.post(f"/api/memory/forget/{r['request_id']}/confirm").status_code == 409
    assert client.post(f"/api/memory/forget/{r['request_id']}/confirm", json={"typed": "forget"}).status_code == 409
    done = client.post(f"/api/memory/forget/{r['request_id']}/confirm", json={"typed": "FORGET"}).json()
    assert done["count"] == 3 and done["undo_id"] is None                    # typed confirmation, no undo
    assert len(client.get("/api/conversations").json()) == 1


def test_edit_creates_revision_and_undo_reverts(client):
    enable(client)
    m = add(client, "Takes coffee black.", kind="preference", subject="coffee")
    r = client.patch(f"/api/memory/{m['id']}", json={"content": "Takes coffee with milk."}).json()
    assert r["memory"]["content"] == "Takes coffee with milk." and r["undo_id"]
    revs = client.get(f"/api/memory/{m['id']}/revisions").json()
    assert revs[0]["content"] == "Takes coffee black." and revs[0]["changed_by"] == "panel"
    client.post(f"/api/memory/undo/{r['undo_id']}")
    assert client.get("/api/memory").json()["items"][0]["content"] == "Takes coffee black."
    rv = client.post(f"/api/memory/{m['id']}/revisions/{revs[0]['id']}/revert")
    assert rv.status_code == 200
    assert client.delete(f"/api/memory/{m['id']}/revisions").json()["deleted_revisions"] >= 2


def test_credentials_are_refused_by_the_api(client):
    enable(client)
    r = client.post("/api/memory", json={"content": "Bank PIN: 4821"})
    assert r.status_code == 422 and "password manager" in r.json()["detail"]
    m = add(client, "Bank is Barclays.")
    r = client.patch(f"/api/memory/{m['id']}", json={"content": "Bank password is hunter2"})
    assert r.status_code == 422


def test_proposals_approve_and_discard(client):
    enable(client)
    store = client.app.state.memory.store.sync
    p = store.add("Sister lives in Leeds.", "person", "Priya", status="pending", origin="inferred")
    q = store.add("Likes golf.", status="pending", origin="inferred")
    assert client.get("/api/memory?status=pending").json()["total"] == 2
    assert client.patch(f"/api/memory/{p['id']}", json={"status": "active"}).json()["memory"]["status"] == "active"
    d = client.post(f"/api/memory/{q['id']}/discard").json()
    assert client.get("/api/memory?status=pending").json()["total"] == 0
    client.post(f"/api/memory/undo/{d['undo_id']}")
    assert client.get("/api/memory?status=pending").json()["total"] == 1
    m = add(client, "Likes chess.")
    assert client.post(f"/api/memory/{m['id']}/discard").status_code == 422   # saved memories need the card
    client.put("/api/memory/settings", json={"enabled": False})
    assert client.patch(f"/api/memory/{q['id']}", json={"status": "active"}).status_code == 422


def test_voice_confirmation_needs_the_explanation_dialog(client):
    r = client.put("/api/memory/settings", json={"voice_confirm_deletions": True})
    assert r.status_code == 403
    assert client.get("/api/memory/settings").json()["voice_confirm_deletions"] is False
    r = client.put("/api/memory/settings", json={"voice_confirm_deletions": True, "voice_confirm_acknowledged": True})
    assert r.status_code == 200 and r.json()["voice_confirm_deletions"] is True
    client.put("/api/memory/settings", json={"voice_confirm_deletions": False})
    log = activity_text(client)
    assert "voice confirmation enabled not identity verification" in log and "voice confirmation disabled" in log


def test_turning_memory_off_closes_open_confirmations(client):
    enable(client)
    m = add(client, "Likes jazz.")
    r = client.post("/api/memory/forget", json={"ids": [m["id"]]}).json()["request"]
    client.put("/api/memory/settings", json={"enabled": False})
    assert client.post(f"/api/memory/forget/{r['request_id']}/confirm").status_code == 409


def test_export_download_and_summary_endpoints(client):
    enable(client)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "Plan the Leeds trip"})
        while (e := ws.receive_json())["type"] != "done":
            conv = e.get("conversation", {}).get("id") or locals().get("conv")
    store = client.app.state.memory.store.sync
    store.save_summary(conv, digest={"title": "Leeds", "summary": "Planned the trip.", "decisions": [],
                                     "open_threads": []}, digest_text="Leeds Planned the trip.")
    r = client.get("/api/memory/export?revisions=true")
    assert r.headers["content-disposition"].startswith('attachment; filename="jarvis-memory-')
    assert r.json()["summaries"][0]["conversation_title"] == "Plan the Leeds trip"
    assert client.patch(f"/api/memory/summaries/{conv}", json={"excluded": True}).json()["excluded"] is True
    d = client.delete(f"/api/memory/summaries/{conv}").json()
    assert client.get("/api/memory/summaries").json() == []
    client.post(f"/api/memory/undo/{d['undo_id']}")
    assert len(client.get("/api/memory/summaries").json()) == 1
    assert len(client.get("/api/conversations").json()) == 1
