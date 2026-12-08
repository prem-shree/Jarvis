import pytest
from starlette.websockets import WebSocketDisconnect


def recv_until(ws, kind, limit=50):
    seen = []
    for _ in range(limit):
        msg = ws.receive_json()
        seen.append(msg)
        if msg["type"] == kind:
            return msg, seen
    raise AssertionError(f"never got {kind}: {[m['type'] for m in seen]}")


def test_health(client):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "online" and body["llm_key_configured"] is True
    assert "test-key" not in r.text  # secrets never leave the backend


def test_chat_flow_persists_and_carries_context(client, fake_client):
    fake_client.script("At your ", "service.").script("You said hello.")
    with client.websocket_connect("/ws") as ws:
        assert ws.receive_json()["type"] == "hello"
        ws.send_json({"type": "chat", "text": "Hello JARVIS"})
        done, seen = recv_until(ws, "done")
        types = [m["type"] for m in seen]
        assert "conversation" in types and "user_message" in types and "delta" in types
        assert done["message"]["content"] == "At your service."
        conv_id = next(m for m in seen if m["type"] == "conversation")["conversation"]["id"]
        recv_until(ws, "status")  # drain trailing idle status

        ws.send_json({"type": "chat", "text": "What did I say?", "conversation_id": conv_id})
        recv_until(ws, "done")

    # Second request carried the first exchange as context.
    sent = [m for m in fake_client.calls[1]["messages"] if m["role"] != "system"]
    assert [m["content"] for m in sent] == ["Hello JARVIS", "At your service.", "What did I say?"]

    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    convs = client.get("/api/conversations").json()
    assert convs[0]["title"] == "Hello JARVIS"
    actions = [a["action"] for a in client.get("/api/activity").json()]
    assert "replied" in actions and "started" in actions


def test_cancel_interrupts_and_saves_partial(client, fake_client):
    fake_client.script(*[f"w{i} " for i in range(200)], delay=0.02)
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "Tell me a long story"})
        _, seen = recv_until(ws, "delta")
        conv_id = next(m for m in seen if m["type"] == "conversation")["conversation"]["id"]
        ws.send_json({"type": "cancel"})
        _, seen = recv_until(ws, "cancelled")
        assert all(m["type"] != "done" for m in seen)
    assert fake_client.streams[0].closed
    msgs = client.get(f"/api/conversations/{conv_id}/messages").json()
    assert msgs[-1]["role"] == "assistant" and msgs[-1]["meta"]["interrupted"] is True
    assert msgs[-1]["content"].startswith("w0")


def test_llm_error_reaches_ui(client, fake_client):
    import anthropic
    import httpx2
    fake_client.script(error=anthropic.APIConnectionError(request=httpx2.Request("POST", "https://x")))
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "hi"})
        err, _ = recv_until(ws, "error")
        assert "can't reach" in err["message"]


def test_malformed_messages(client):
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": 42})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "launch_missiles"})
        assert "Unknown" in ws.receive_json()["message"]
        ws.send_json({"type": "chat", "text": "   "})
        recv_until(ws, "error")


def test_foreign_origin_rejected(client):
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_allowed_origin_accepted(client):
    with client.websocket_connect("/ws", headers={"origin": "http://localhost:5173"}) as ws:
        assert ws.receive_json()["type"] == "hello"


def test_delete_conversation(client, fake_client):
    with client.websocket_connect("/ws") as ws:
        ws.receive_json()
        ws.send_json({"type": "chat", "text": "temp"})
        _, seen = recv_until(ws, "done")
    conv_id = next(m for m in seen if m["type"] == "conversation")["conversation"]["id"]
    assert client.delete(f"/api/conversations/{conv_id}").status_code == 200
    assert client.get(f"/api/conversations/{conv_id}/messages").status_code == 404
    assert client.delete(f"/api/conversations/{conv_id}").status_code == 404
