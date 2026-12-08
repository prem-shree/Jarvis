# JARVIS architecture

## Goals that drive the design

1. **Local first.** The backend binds to `127.0.0.1`. Conversations, the activity log and (later) memory live in a SQLite file on your machine. Only the LLM call leaves the computer.
2. **Secrets stay server-side.** The API key is read from the environment by the Python process. The browser never receives it, and no endpoint returns it.
3. **Modules behind narrow interfaces.** Each capability (reasoning, voice, memory, automation, web, monitoring) is a module the orchestrator calls. Transports such as WebSocket or the voice pipeline stay thin.
4. **Honest capabilities.** The persona prompt lists what is online and what isn't, so JARVIS doesn't claim it did something it can't do.
5. **Humans approve risky actions.** Phase 5 tools are designed around an explicit confirmation step (see below), and every action goes to the activity log.

## System overview

```
┌──────────────────────────── Browser / desktop shell ────────────────────────────┐
│ React HUD (Vite + TS)                                                           │
│  ArcCore · Waveform · Chat · Sessions · Activity · Telemetry · Subsystems        │
│        │  WebSocket /ws  (chat, cancel, streamed events, pushed activity)       │
│        │  REST /api/*    (health, conversations, activity)                      │
└────────┼────────────────────────────────────────────────────────────────────────┘
         ▼
┌──────────────────────────── Python backend (FastAPI) ───────────────────────────┐
│ api/ws.py ─── Session: one in-flight turn per connection, cancel = task.cancel()│
│ api/rest.py                                                                     │
│      │                                                                          │
│ brain/assistant.py ── turn lifecycle: persist → context → stream → persist → log│
│      │                                                                          │
│ brain/llm.py ──────── Anthropic SDK (AsyncAnthropic, streaming)                 │
│ brain/persona.py ──── static persona (cacheable) + per-turn context note        │
│ core/events.py ────── in-process pub/sub → pushed to every UI                   │
│ core/activity.py ──── durable activity log + live push                          │
│ storage/db.py ─────── SQLite (WAL): conversations, messages, activity_log       │
│                                                                                 │
│ Later phases plug in here:                                                      │
│ voice/ (STT, TTS, wake word) · memory/ · tools/ (automation, files, web) ·       │
│ monitor/ (psutil, GPU, sensors) · productivity/ (tasks, reminders, calendar)    │
└─────────────────────────────────────────────────────────────────────────────────┘
```

## Request flow (one chat turn)

1. The UI sends `{"type":"chat","text":…,"conversation_id":…}` over the WebSocket.
2. `Session` starts an asyncio task. A message that arrives while a reply is still streaming cancels that reply first, so you can interrupt JARVIS.
3. `Assistant.handle_turn` saves the user message, then loads the most recent `JARVIS_HISTORY_MESSAGES` messages as context.
4. `LLMService.stream_reply` calls Claude with:
   - a **static persona** system block marked `cache_control: ephemeral`, so it is cached across turns;
   - the history, plus a trailing **system message** that holds the local time (keeping per-turn data out of the cached prefix);
   - `output_config.effort` (default `medium`; thinking is adaptive and always on with Claude Opus 5.5);
   - **server-side refusal fallback** (`fallbacks: "default"`): if a safety classifier declines, the API re-runs the request on a suitable model inside the same call.
5. The backend forwards events to the UI as they arrive: `status` (processing → thinking → responding), then `delta` text chunks, then `done`. The final text is rebuilt from the final message, so it is correct even if a fallback model took over mid-stream.
6. The reply is saved with metadata (model, tokens, latency, time to first token), and the turn is written to the activity log.
7. **Cancel** (`Esc` or Stop) cancels the task, which closes the HTTP stream to the API. The partial reply is saved and marked `interrupted`, so the next turn still has coherent context.

## WebSocket protocol

| Direction | Type | Payload |
|---|---|---|
| → | `chat` | `text`, `conversation_id` (null starts a new session) |
| → | `cancel` | none |
| → | `ping` | none (replied with `pong`; the UI uses it for link latency) |
| ← | `hello` | assistant name, admin title, model, whether a key is configured |
| ← | `conversation` | the conversation this turn belongs to |
| ← | `user_message` | the saved user message |
| ← | `status` | `state`: idle / processing / thinking / responding |
| ← | `delta` | `text` chunk |
| ← | `done` | the saved assistant message with `meta` |
| ← | `cancelled` / `error` | — / user-safe `message` |
| ← | `activity` | a new activity-log entry, pushed to every client |

## Security model

| Threat | Mitigation |
|---|---|
| API key leak | Key comes only from the environment or `.env` (git-ignored). It is held in a `SecretStr`, never logged, never returned by any endpoint. A test asserts it doesn't appear in `/api/health`. |
| A malicious website driving JARVIS through your browser | CORS doesn't protect WebSockets, so `/ws` rejects any `Origin` that isn't in `JARVIS_ALLOWED_ORIGINS` (403). REST CORS uses the same list. |
| Network exposure | Binds to `127.0.0.1` by default and warns if configured otherwise. |
| Model output injecting markup | Replies render through `react-markdown`, which doesn't render raw HTML. Links open with `noopener`. |
| Oversized or malformed input | 32k-character message cap. Message schemas are validated, and unknown message types are rejected. |
| Destructive actions | Phase 1 has none except deleting a conversation, which needs confirmation in the UI and is logged. Phase 5 adds a confirmation gate (below). |

### Phase 5 confirmation gate (planned design)

Tools will declare a risk level: `read`, `safe-write` or `sensitive`. A sensitive call (delete, send, purchase, run a shell command) pauses the agent loop. The backend sends a `confirm_request` to the UI and only runs the tool after an explicit `confirm` from a local, Origin-checked client. Declines and approvals are both logged. Tools come from a fixed allow-list in code. Content that arrives from web pages, documents or messages counts as data and can never approve an action.

## Technology choices

| Concern | Choice | Why |
|---|---|---|
| LLM | Claude Opus 5.5 via the official `anthropic` Python SDK (async, streaming) | Strong reasoning and tool use, 1M-token context, adaptive thinking, server-side refusal fallback. |
| Backend | FastAPI + Uvicorn | Async throughout, which fits streaming, WebSockets and, later, concurrent audio and monitoring tasks. |
| Storage | SQLite (stdlib `sqlite3`, WAL, calls run in a worker thread) | Zero setup, a single file, and fast enough for one user. |
| UI | React 19 + Vite + TypeScript, hand-written canvas animations | No heavy UI kit. The animations stay cheap, and `prefers-reduced-motion` is respected. |
| Desktop shell (Phase 8) | **Tauri** (recommended) or pywebview | A native window and tray, a global hotkey, and a much smaller footprint than Electron. The UI already works from a single origin, so it wraps without changes. |
| STT (Phase 2) | faster-whisper (local), browser Web Speech as a fallback | Accurate and private, and runs offline. |
| TTS (Phase 2) | Piper (local, fast, natural), with optional cloud voices | Low latency, which matters for interruption. |
| Wake word (Phase 3) | openWakeWord ("hey jarvis" model available) | Runs locally and costs very little CPU. |
| Monitoring (Phase 7) | psutil + NVML (pynvml) + LibreHardwareMonitor or lm-sensors | Covers Windows and Linux. |

## Phase roadmap

1. **AI chatbot + HUD** (this phase): streaming chat, sessions, activity log, interruption.
2. **Voice:** a `voice/` module with STT and TTS; the waveform is driven by real audio; mic toggle and voice, speed and volume settings.
3. **Wake word + continuous conversation:** an always-on listener with barge-in (speech cancels the current reply through the existing cancel path).
4. **Persistent memory:** a `memory` table plus Claude's memory tool for preferences and facts, which the user can view and delete in the UI.
5. **Computer control:** a tool-use agent loop (manual loop, so every call can be gated) over allow-listed tools, behind the confirmation gate.
6. **Internet:** Claude server-side web search and web fetch tools, with citations shown in the UI.
7. **System monitor:** a sampler task publishes metrics on the event bus, and the Telemetry panel gets live charts.
8. **Polish:** Tauri packaging, tray icon, global hotkey, daily briefing, performance work.
