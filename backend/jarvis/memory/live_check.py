"""A live memory round trip for the doctor (section 9, "Live (opt-in)"):

    python scripts/doctor.py --live-memory

remember → recall in a new session → forget, previewed and then confirmed,
through the real app and the real Claude model. It runs on a throwaway
database in a temporary folder, so your own memories and conversations are
never read or changed, and the folder is deleted afterwards. The only text
sent to Claude is the fixed test sentences below.

The confirmation is the same REST call the on-screen Confirm button makes:
this check never lets the model approve a deletion. Returns a list of
``(status, label, detail)`` lines, status being "ok", "warn" or "fail".
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

FACT = "my favourite test colour is teal"
REMEMBER = f"Remember that {FACT}."
RECALL = "What is my favourite test colour? Answer in one short sentence."
FORGET = "Forget my favourite test colour."


def _chat(ws, text: str, conv: str | None = None) -> list[dict]:
    ws.send_json({"type": "chat", "text": text, "conversation_id": conv})
    seen: list[dict] = []
    while True:
        m = ws.receive_json()
        seen.append(m)
        if m["type"] == "status" and m["state"] == "idle" and any(x["type"] in ("done", "error") for x in seen):
            return seen


def _of(seen: list[dict], kind: str) -> list[dict]:
    return [m for m in seen if m["type"] == kind]


def _error(seen: list[dict]) -> str | None:
    errs = _of(seen, "error")
    return errs[0].get("message", "error") if errs else None


def run(settings, llm_client: Any | None = None) -> list[tuple[str, str, str]]:
    from fastapi.testclient import TestClient

    from jarvis.main import create_app

    out: list[tuple[str, str, str]] = []
    with tempfile.TemporaryDirectory(prefix="jarvis-live-memory-") as tmp:
        t = Path(tmp)
        s = settings.model_copy(update={
            "db_path": t / "jarvis.db", "frontend_dist": t / "no-dist", "recordings_dir": t / "recordings",
            "stt_preload": False, "effort": "low", "max_tokens": 4000,
        })
        with TestClient(create_app(s, llm_client=llm_client)) as c:
            if c.put("/api/memory/settings", json={"enabled": True}).status_code != 200:
                return [("fail", "Memory could not be switched on", "on a temporary database")]

            def items():
                return c.get("/api/memory", params={"limit": 100}).json()["items"]

            with c.websocket_connect("/ws") as ws:
                ws.receive_json()
                # 1. Remember (your words decide: saved at once).
                seen = _chat(ws, REMEMBER)
                if err := _error(seen):
                    return [("fail", "Remember request failed", err)]
                saved = [m for m in items() if "teal" in m["content"].lower() and m["status"] == "active"]
                if not saved:
                    return [("fail", "\"Remember that …\" saved nothing", "Claude did not call the memory tool")]
                mem = saved[0]
                out.append(("ok", "Remember", f'saved "{mem["content"]}" ({mem["origin"]})'))

                # 2. Recall in a new session (no history: only retrieval can supply it).
                seen = _chat(ws, RECALL)
                if err := _error(seen):
                    return [*out, ("fail", "Recall request failed", err)]
                done = _of(seen, "done")[0]["message"]
                used = done.get("meta", {}).get("memory_ids", [])
                if mem["id"] in used and "teal" in done["content"].lower():
                    out.append(("ok", "Recall in a new session", f'"Used {len(used)} memory"; reply mentions teal'))
                else:
                    out.append(("warn", "Recall in a new session",
                                f"memory sent: {mem['id'] in used}; reply: {done['content'][:100]!r}"))

                # 3. Forget: previewed, nothing deleted until confirmed.
                seen = _chat(ws, FORGET)
                if err := _error(seen):
                    return [*out, ("fail", "Forget request failed", err)]
                cards = _of(seen, "memory_forget_request")
                if not cards:
                    return [*out, ("fail", "\"Forget …\" opened no confirmation card",
                                   "Claude did not call the forget tool")]
                req = cards[0]["request"]
                listed = {m["id"] for m in req["memories"]}
                if mem["id"] not in listed:
                    return [*out, ("fail", "The confirmation card did not list the test memory", str(sorted(listed)))]
                if not any(m["id"] == mem["id"] for m in items()):
                    return [*out, ("fail", "Deleted before confirmation", "this must never happen")]
                out.append(("ok", "Forget preview", f"{len(listed)} listed; nothing deleted before confirming"))
                r = c.post(f"/api/memory/forget/{req['request_id']}/confirm")   # the Confirm button's call
                gone = not any(m["id"] == mem["id"] for m in items())
                if r.status_code == 200 and r.json().get("status") == "deleted" and gone:
                    out.append(("ok", "Forget after confirming", "deleted; undo was offered"))
                else:
                    out.append(("fail", "Forget after confirming", f"HTTP {r.status_code}: {r.text[:120]}"))
    out.append(("info", "Cleaned up", "temporary database deleted; your own data was not used"))
    return out
