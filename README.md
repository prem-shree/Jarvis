# J.A.R.V.I.S. — personal AI desktop assistant

A personal AI assistant that runs locally, with a cinematic HUD interface, a Python core and Claude for reasoning.

![JARVIS HUD](docs/screenshots/phase1-hud.png)

**Status: Phase 1 of 8 is complete.** It provides streaming text chat with the JARVIS persona, saved sessions, interruption, a live activity log and the HUD. The design for every phase is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

## Requirements

- Python 3.10+ (tested on 3.13)
- Node.js 20+ (tested on 22)
- An Anthropic API key from <https://console.anthropic.com/>

## Setup

**macOS / Linux**
```bash
scripts/setup.sh        # venv + Python deps, npm install + UI build, creates .env
# edit .env and set ANTHROPIC_API_KEY=...
scripts/run.sh          # then open http://127.0.0.1:8765
```

**Windows (PowerShell)**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
# edit .env and set ANTHROPIC_API_KEY=...
powershell -ExecutionPolicy Bypass -File scripts\run.ps1
# then open http://127.0.0.1:8765
```

**Manual setup**
```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt     # Windows: .venv\Scripts\pip
cd frontend && npm install && npm run build && cd ..
cp .env.example .env                                      # add your key
cd backend && ../.venv/bin/python -m jarvis.main
```

**Development with hot reload:** `scripts/dev.sh` runs the backend with auto-reload on `:8765` and the Vite UI on <http://127.0.0.1:5173>, which proxies `/api` and `/ws` to the backend.

## Using it

| Action | How |
|---|---|
| Send | `Enter` (`Shift+Enter` for a new line) |
| Interrupt a reply | `Esc` or **Stop**. The partial reply is kept and marked *interrupted*. Sending a new message also interrupts. |
| New session | **+ New** or `Ctrl+Shift+N` |
| Delete a session | Hover it and click **×**, then confirm |

## Configuration (`.env`)

| Variable | Default | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | — | Required. Read only by the backend. |
| `JARVIS_MODEL` | `claude-opus-5-5` | Claude model |
| `JARVIS_EFFORT` | `medium` | `low` is faster and cheaper; `high` or `xhigh` give deeper reasoning |
| `JARVIS_MAX_TOKENS` | `64000` | Maximum reply length |
| `JARVIS_HISTORY_MESSAGES` | `40` | How many recent messages are sent as context |
| `JARVIS_ADMIN_TITLE` | `Administrator` | What JARVIS calls you |
| `JARVIS_REFUSAL_FALLBACK` | `true` | Use server-side fallback if a request is declined |
| `JARVIS_HOST` / `JARVIS_PORT` | `127.0.0.1` / `8765` | Keep the host on localhost |
| `JARVIS_DB_PATH` | `data/jarvis.db` | SQLite file for conversations and the activity log |

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q
cd frontend && npm run typecheck
```

The backend suite uses a scripted fake Claude client, so it needs no API key and makes no network calls. It covers storage, request shape, streaming, refusal and truncation handling, error mapping, the WebSocket protocol, interruption, context carry-over and the WebSocket Origin check.

## Project layout

```
backend/
  jarvis/
    config.py            settings from env / .env
    main.py              FastAPI app factory + entry point
    api/ws.py            WebSocket session (chat, cancel, push events)
    api/rest.py          health, conversations, activity
    brain/assistant.py   turn orchestration
    brain/llm.py         Claude streaming client
    brain/persona.py     JARVIS persona + per-turn context
    core/events.py       pub/sub to the UI
    core/activity.py     activity log
    storage/db.py        SQLite
  tests/
frontend/
  src/App.tsx            state + layout
  src/hooks/useJarvisSocket.ts   reconnecting WebSocket + latency
  src/components/        ArcCore, Waveform, ChatPanel, panels…
docs/ARCHITECTURE.md
scripts/                 setup / run / dev
```
