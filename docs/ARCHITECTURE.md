# JARVIS architecture

## Goals that drive the design

1. **Local first.** The backend binds to `127.0.0.1`. Conversations, the activity log, settings and (later) memory live in a SQLite file on your machine. Speech recognition and synthesis run locally. Only the LLM call (the text of your request) leaves the computer.
2. **Secrets stay server-side.** The API key is read from the environment by the Python process. The browser never receives it, and no endpoint returns it.
3. **Modules behind narrow interfaces.** Each capability (reasoning, voice, memory, automation, web, monitoring) is a module the orchestrator calls. Transports such as WebSocket or the voice pipeline stay thin.
4. **Honest capabilities.** The persona prompt lists what is online and what isn't, so JARVIS doesn't claim it did something it can't do.
5. **Humans approve risky actions.** Phase 5 tools are designed around an explicit confirmation step (see below), and every action goes to the activity log.

## System overview

```
┌──────────────────────────── Browser / desktop shell ────────────────────────────┐
│ React HUD (Vite + TS)                                                           │
│  ArcCore · Waveform · Chat · Sessions · Activity · Telemetry · Voice · Settings  │
│  MicCapture (getUserMedia + AudioWorklet → 16 kHz int16)                         │
│  SpeechPlayer (Web Audio scheduling, gain, analyser)                             │
│        │  WebSocket /ws  JSON control + binary audio (mic up, speech down)       │
│        │  REST /api/*    (health, conversations, activity, voice status/settings)│
└────────┼────────────────────────────────────────────────────────────────────────┘
         ▼
┌──────────────────────────── Python backend (FastAPI) ───────────────────────────┐
│ api/ws.py ─── Session: one turn + one Listener + one Speaker per connection     │
│ api/rest.py · api/voice.py                                                      │
│      │                                                                          │
│ brain/assistant.py ── turn lifecycle: persist → context → stream → persist → log│
│ brain/llm.py ──────── Anthropic SDK (AsyncAnthropic, streaming)                 │
│ brain/persona.py ──── static persona (cacheable) + per-turn context note        │
│                                                                                 │
│ voice/session.py ──── Listener: PCM → [wake word] → VAD → Whisper → transcript  │
│                       Speaker:  reply text → sentences → Piper → PCM            │
│ voice/vad.py ──────── streaming Silero VAD + utterance segmenter                │
│ voice/wakeword.py ─── openWakeWord models on onnxruntime ("Hey JARVIS")         │
│ voice/stt.py ──────── faster-whisper (CTranslate2, int8 CPU / fp16 GPU)         │
│ voice/gpu.py ──────── NVIDIA detection + crash-safe GPU self-test               │
│ voice/tts.py ──────── Piper voices (ONNX)                                       │
│ voice/text.py ─────── markdown → speakable sentences (incremental)              │
│ voice/engines.py ──── shared, lazily-loaded models + persisted voice prefs      │
│                                                                                 │
│ core/events.py ────── in-process pub/sub → pushed to every UI                   │
│ core/activity.py ──── durable activity log + live push                          │
│ storage/db.py ─────── SQLite (WAL): conversations, messages, activity, settings │
│                                                                                 │
│ Later phases plug in here: memory/ · tools/ · monitor/ …                         │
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

## Voice pipeline (Phases 2–3)

### Why the browser captures and plays audio

Audio input and output happen in the browser (or, later, in the desktop shell's webview). The backend does the speech work. This was chosen over capturing audio in Python with PortAudio because:

- **Echo cancellation.** `getUserMedia` provides the browser's acoustic echo canceller, noise suppression and automatic gain. This is what lets you talk over JARVIS on laptop speakers without its own voice triggering the microphone. PortAudio provides none of this.
- **Visible consent.** The browser asks for microphone permission and shows its own "recording" indicator alongside JARVIS's. The page can't open the microphone without your action.
- **Device selection and Windows support** work the same everywhere, with no native audio dependency to install.
- The same path works unchanged when the UI is wrapped in Tauri (Phase 8).

### Listening: microphone to transcript

```
mic ─getUserMedia(echoCancellation, noiseSuppression, AGC)─▶ AudioContext(16 kHz if possible)
    ─▶ AudioWorklet (resample → int16, 512-sample/32 ms frames) ─▶ WebSocket binary
    ─▶ Listener.feed ─▶ SileroVAD.prob(frame) ─▶ Segmenter ──start──▶ "vad speech_start"
                                                         │         (barge-in if busy)
                                                         ├─every 1 s─▶ Whisper (beam 1) ─▶ partial transcript
                                                         └──end──▶ Whisper (beam 5) ─▶ final transcript
UI: final transcript ─▶ {"type":"chat","source":"voice"} ─▶ the same Phase 1 turn pipeline
```

- **VAD:** Silero v6 ships inside faster-whisper, so no extra package is needed. It runs on onnxruntime in streaming mode: the LSTM state and 64 samples of context carry over between frames, at roughly 0.2 ms per frame on CPU.
- **Segmenter** (pure logic, unit-tested):
  - Speech starts after 128 ms above probability 0.5.
  - It ends after `end_silence_ms` (default 700) below 0.35.
  - 320 ms of pre-roll keeps word onsets.
  - Utterances are capped at 30 s.
  - **Strict mode** applies while JARVIS is replying or speaking: speech must last 256 ms at probability 0.65 before it counts. This resists residual echo and coughs.
- **Whisper:** models load once per process, on first use, and a lock serialises inference. A live (interim) pass runs about every second while you speak, with greedy decoding; it is skipped if the previous pass is still running. The final pass uses beam 5. Two filters drop silent or garbage output: Whisper's own no-speech heuristics, and a list of phrases it commonly invents from noise ("thank you", "thanks for watching").
- **The final transcript goes through the UI** as an ordinary chat message (`source: "voice"`). This means:
  - the active conversation, the orchestrator, persistence and the activity log are all reused unchanged;
  - the UI stays the single authority on which session you're in;
  - voice turns are tagged `meta.source = "voice"`, and the per-turn context note asks Claude for short, plain spoken answers.

### Speaking: reply text to audio

```
LLM deltas ─▶ Speaker.feed ─▶ SentenceChunker (code blocks → "I've put the code on screen",
             tables → "The table is on screen", markdown/URLs stripped)
          ─▶ queue ─▶ Piper (worker thread, one sentence at a time) ─▶ WS binary [uint32 speech_id | int16 PCM]
          ─▶ SpeechPlayer: AudioBufferSourceNodes scheduled back to back → gain → analyser → <audio>
```

Speech starts as soon as the **first sentence** has streamed from Claude and been synthesised, typically 50–150 ms of Piper time on CPU. Later sentences are synthesised while earlier ones play. Speed maps to Piper's `length_scale`. Volume is a client-side gain, so it changes instantly with no re-synthesis.

**When replies are spoken:** replies to voice requests by default (`speak_replies`), and replies to typed messages only if `speak_typed` is on.

### Interruption (barge-in)

Interruption uses the Phase 1 cancellation path rather than a new one:

1. You start talking while JARVIS is busy, meaning a turn is running, or the Speaker is synthesising, or the UI reports `playback: active`. The Segmenter confirms speech (strict mode).
2. The server sends `vad speech_start`. **The UI stops playback immediately**, without waiting for anything else.
3. The server cancels the turn task (`_cancel_turn`, as in Phase 1, so the partial reply is saved and marked *interrupted*), stops the Speaker (`tts_stop`), and logs `barge-in`.
4. Your utterance continues to be recorded. When it ends, its transcript becomes the next turn.

Audio chunks carry a `speech_id`, so chunks still in flight from a cancelled reply are discarded by the player. Typing a message, pressing **Stop** or **Esc**, or sending a new voice request also stops speech.

### Failure handling

| Failure | Behaviour |
|---|---|
| Permission denied, no device, device busy, unsupported browser | The UI classifies the `getUserMedia` error and shows a specific message. The mic stays off and the backend is never told it was on. |
| Saved mic unplugged or missing | Falls back to the system default, with a notice. If the device disappears while live, the mic turns off with an error. |
| Whisper model not installed or fails to load | `voice_error{component:"stt"}` carries the fix (`python scripts/download_models.py`). The mic is released, and the Subsystems panel shows NO MODEL. Text chat keeps working. |
| No Piper voice, or a broken voice file | `voice_error{component:"tts"}` is shown as a notice. Replies still appear as text. |
| Backend restarts or the link drops | The mic goes to **paused**: the device stays open but nothing is sent, and the indicator shows "Mic paused". On reconnect the UI sends `voice_start` again and listening resumes. |
| Malformed audio (odd length, larger than 64 KB per frame) | Ignored. |

### Wake word (Phase 3)

The wake word runs **inside the Listener on the audio stream it already receives**: no new connection, no browser-side model. The Listener has two modes, fixed when the mic is switched on (switching in settings restarts the session; the mic stays open):

- **manual**: Phase 2 behaviour, unchanged.
- **wake**: a small state machine timed in *audio samples*, not wall-clock time, so it is exact and testable.

```
            "Hey JARVIS" (score ≥ threshold, not self-triggered)
  ARMED ───────────────────────────────────────────────────────▶ AWAKE
  detector only: features → score → dropped                      VAD + Whisper, as Phase 2
  no VAD, no Whisper, nothing kept beyond a 2 s ring buffer       │
    ▲                                                            │ request → chat turn → reply
    │  8 s without a request · follow-up window over ·           │ follow-up window (default 6 s)
    │  Whisper did not confirm the phrase                         │ "Talk now" also enters AWAKE
    └────────────────────────────────────────────────────────────┘
```

**Detector** (`voice/wakeword.py`) re-implements openWakeWord 0.6's streaming inference directly on onnxruntime:
- melspectrogram → Google speech embedding (76 frames, step 8) → a per-phrase classifier over the last 16 embeddings, one score per 80 ms.
- The reference package needs tflite, scipy and scikit-learn; onnxruntime is already installed for Silero.
- Scores were checked against the reference package on real speech and match exactly after its warm-up.
- Cost: about 1.5 ms of one CPU core per 80 ms of audio (about 2%), on one ONNX thread.

**Why "Hey JARVIS, what time is it" in one breath works.** The detector fires near the end of the phrase. The last 2 s of audio (a ring buffer) are replayed into the VAD, so the request's first words aren't lost. The phrase is then removed from the transcript, tolerating Whisper's spellings ("Jervis", "JAR is") and stray words before the phrase. If only the phrase was said, JARVIS keeps listening for the request.

**Confirmation (false-wake protection).** On its own, the pretrained model also fires on near-misses: about half of "Hey Travis" utterances in testing. So every detection is double-checked. Whisper transcribes the replayed 2 s, once per detection, and must hear the phrase.
- If it doesn't, the wake is cancelled, everything captured since is discarded, and the Listener re-arms.
- The first request utterance is held until this check finishes.
- Measured on real models: true wakes 20/20, near-misses that reached Claude 0/40.

**Self-trigger prevention.** JARVIS's own voice can reach the microphone, so:
1. the browser's echo cancellation stays on;
2. while JARVIS's speech is playing, and for 1 s after, the threshold rises halfway to 1.0;
3. if the reply text being spoken contains the wake word ("I am JARVIS", "J.A.R.V.I.S."), detection is suspended until 1 s after that playback ends;
4. there is a 2 s refractory period after each detection, and the detector is reset;
5. optionally (*Interrupt JARVIS by talking* off), plain speech can't interrupt JARVIS at all, only the wake word or Stop can.

**Interruption.** Saying the wake word while JARVIS talks uses the same barge-in path as Phase 2: cancel the turn, stop the Speaker, `tts_stop`, and log it. The UI also stops playback locally the moment the `wake` event arrives.

**Failure handling.** A missing or corrupt wake model is reported (`voice_error` with component `wake`) and the mic doesn't start. JARVIS never silently falls back to transcribing everything.

### GPU for Whisper

`JARVIS_STT_DEVICE=auto` (the default) does the following when Whisper first loads:
1. checks that CTranslate2 sees a CUDA device;
2. runs `python -m jarvis.voice.gpu` in a **child process** that loads Whisper on the GPU and transcribes a second of audio;
3. uses CUDA (float16) only if that succeeds. Otherwise it uses the CPU (int8) and records `device_note` (shown in the UI and by `scripts/doctor.py`).

The child process is there because a missing CUDA library can abort a process from native code rather than raise. CTranslate2 needs only the driver plus cuBLAS 12: the Windows wheel bundles cuDNN 9 and the Linux library links it statically. `requirements-gpu.txt` provides cuBLAS through NVIDIA's pip package, and `voice/gpu.py` makes it findable: `add_dll_directory`/`PATH` on Windows, a global preload on Linux.

### Launch and start-up

- `python -m jarvis.main --open` (`run.ps1 -Open`) starts a thread, `jarvis/launcher.py`, that polls `/api/health` and then starts Edge or Chrome in **app mode**. The window uses a dedicated profile (`data/browser-profile`) and `--autoplay-policy=no-user-gesture-required`.
  - That flag affects **sound output only**. It lets the opt-in wake-word auto-start run its audio graph without a click. Microphone permission is untouched: no fake-UI or auto-grant flags are used, and a test asserts this.
  - If JARVIS is already running, `--open` only reopens the window.
- `scripts/autostart.ps1 -Enable` adds one shortcut to the user's Startup folder, which runs `run.ps1 -Open` minimised; `-Disable` removes it.
  - Whether the **microphone** opens on start-up is a separate opt-in setting (`wake_autostart`).
  - JARVIS starting with Windows never implies the mic opening.

### Privacy

- **Waiting for the wake word:** each 80 ms of audio becomes features and a score and is dropped. The only audio kept is a 2 s in-memory ring buffer, which is overwritten continuously. Whisper runs only on a detection, to confirm it. An unconfirmed wake is logged *without* any of its words.
- Raw audio is held **in memory only** for the utterance being transcribed, then discarded.
- Opt-in `retain_audio` writes a WAV file per recognised utterance to `data/recordings/` (git-ignored). Turning it on or off is written to the activity log.
- The mic is not turned on automatically: it starts off on every page load and on every backend start. The single exception is the opt-in *Listen for the wake word as soon as JARVIS opens* (off by default). It is shown as MIC LIVE and logged like any mic start. Turning it on or off is logged with the reason (user, or connection closed).
- While the mic is open, the HUD shows a red **MIC LIVE** chip in the header, a red mic button, and a LIVE badge in the Voice panel. The browser shows its own recording indicator as well.
- Switching the mic off cancels transcriptions still in progress, so speech captured just before cannot become a request afterwards.
- The diagnostics panel's counters are numbers only. The text Whisper heard at a detection is sent to the panel only while it is open, and is never logged or stored.
- Speech models run from local files under `models/`. Network access happens only during the explicit `scripts/download_models.py` step; nothing is downloaded at runtime.

## Persistent memory (Phase 4)

The full design, with every rule and its reasons, is [PHASE4_ARCHITECTURE.md](PHASE4_ARCHITECTURE.md). Implementation notes and known limitations are in [PHASE4_ROADMAP.md](PHASE4_ROADMAP.md). This is the map of the code.

```
 user turn ──▶ Assistant ──▶ intent.py (rules on YOUR words: remember / forget / don't remember)
                  │                │
                  │   memory off ──┴──▶ exactly the Phase 3 request (no tools, no memory)
                  │
                  ├─▶ context.py  relevance-only retrieval (FTS5 + term floor) ──▶ <memory_context> (escaped data)
                  │               + rolling <conversation_summary> of this session (summariser.py)
                  ├─▶ LLM tool loop (max 4 rounds): remember / update / search / forget tools
                  │        └─▶ gate.py: the Gatekeeper decides every tool call from your words,
                  │                     never from the model's claims (its user_asked alone never saves)
                  │                  ├─ saved now (you said "remember") · pending suggestion (inferred)
                  │                  └─ forget → forget.py ForgetRequest → card (memory_forget_request)
                  │                               └─ deleted only by: Confirm button (REST) · a typed answer
                  │                                  or a spoken one (answers.py + voice_confirm.py, fixed rules)
                  └─▶ after the reply: summariser.after_turn (fold / queue a session digest)
```

| Module | Responsibility |
|---|---|
| `memory/store.py` | SQLite tables (`memories`, FTS5 index, `memory_revisions`, `session_summaries`), limits, `secure_delete`, revisions (last 10), undo snapshots, export |
| `memory/secrets.py` | The credential filter: refuses passwords, API keys, tokens and card numbers on every write; redacts them from summaries |
| `memory/intent.py` | Deterministic rules over your own message: an explicit "remember …", "forget …", negations and quoted text |
| `memory/gate.py` | The Gatekeeper: validates and decides every memory tool call. Claude can propose, but cannot approve a save it wasn't asked for, or any deletion |
| `memory/forget.py` | Forget requests: preview of every match (and summaries that would be rewritten), expiry, closing, confirm with a stale-list check, 10 s undo |
| `memory/context.py` | Per-turn retrieval: only memories and digests that match a specific term of your message; sensitive ones only when you name their subject; escaped as data |
| `memory/summariser.py` | Rolling summaries (fold at 40 messages), session digests (idle or new session), backfill on request, scrub after a forget; schema-validated output from `JARVIS_SUMMARY_MODEL` |
| `memory/voice_confirm.py` | Spoken-confirmation safeguards (off by default): answer parsing where any cancel word rules out approval, and the confidence, quiet-room, loudness and pitch checks |
| `api/answers.py` | The one window per card for a typed or spoken answer; runs the checks above; never consults Claude |
| `api/memory.py` | REST: list, search, add, edit, revisions, discard, forget / confirm / cancel, undo, summaries, backfill, settings, export |
| `memory/live_check.py` | `doctor --live-memory`: a real round trip on a throwaway database |

**Invariants the tests hold:** memory off means the Phase 3 request byte for byte; nothing is deleted without a confirmation the model cannot produce; cancellation, ambiguity, a stale list or an expired or closed card never approves; memory text is always data inside escaped tags; summaries are never written while a forget card is open.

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
| → | `chat.source` | `"text"` (default) or `"voice"`: voice turns are spoken and use the spoken-style context note |
| → | `voice_start` / `voice_stop` | `sample_rate` (must be 16000) / none |
| → | *binary* | microphone PCM: 16 kHz, mono, int16 little-endian, 32 ms per frame |
| → | `playback` | `active`: whether the UI is currently playing speech |
| → | `tts_preview` / `tts_stop` | optional `text` / none |
| → | `wake_now` | none: wake-word mode, take a request without the phrase ("Talk now") |
| → | `wake_monitor` | `on`: the Voice → Test panel is open (enables `wake_level` / `wake_check`) |
| ← | `wake_level` | every ~320 ms while monitoring: peak `score`, effective `threshold`, `phase`, `playing`, `stats` (counts only) |
| ← | `wake_check` | while monitoring: `confirmed`, `heard` (what Whisper heard at a detection; shown in the panel, never logged) |
| ← | `latency` | after a turn: `first_token_ms`, plus `first_audio_ms` and `total_ms` (end of speech → first audio) when spoken |
| ← | `voice_state` | `listening`, `loading`, `mode` (manual or wake), `phase` (off, listening, armed or awake), `wake_model`, `reason` (`timeout` or `not_confirmed`) |
| ← | `wake` | `model`, `score`, `source` (`voice` or `manual`) |
| ← | `wake_rejected` | none: the detection wasn't confirmed; the Listener re-armed |
| ← | `voice_error` | `component` (mic, stt, tts, vad or wake), `message` |
| ← | `vad` | `event` (speech_start or speech_end), `utterance` |
| ← | `transcript` | `utterance`, `text`, `final`; `discarded` when it belonged to an unconfirmed wake; finals carry `stt_ms`, `audio_ms` |
| ← | `tts_start` / `tts_end` / `tts_stop` | `speech_id`; `tts_start` also carries `sample_rate` and `voice` |
| ← | *binary* | `uint32` speech_id, then int16 PCM at `tts_start.sample_rate` |
| ← | `voice_settings` | the new settings, broadcast to every connected UI after a change |
| → | `forget_card_visible` | `request_id`, `visible`: whether the card is really on screen (needed for a typed or spoken answer) |
| ← | `memory_saved` / `memory_updated` / `memory_proposed` | the memory (a suggestion is `pending`); with `undo_id` when undoable |
| ← | `memory_forget_request` | the card: `request_id`, every memory listed, summaries to rewrite, expiry |
| ← | `memory_forget_voice` / `memory_forget_answer` / `memory_forget_closed` | the voice window's state / the result of an answer / the card closed (with why) |
| ← | `memory_undo`, `memory_notice`, `memory_changed`, `memory_settings` | undo offers, chat-only notices, store changes and settings, for every connected UI |

## Security model

| Threat | Mitigation |
|---|---|
| API key leak | Key comes only from the environment or `.env` (git-ignored). It is held in a `SecretStr`, never logged, never returned by any endpoint. A test asserts it doesn't appear in `/api/health`. |
| A malicious website driving JARVIS through your browser | CORS doesn't protect WebSockets, so `/ws` rejects any `Origin` that isn't in `JARVIS_ALLOWED_ORIGINS` (403). REST CORS uses the same list. |
| Network exposure | Binds to `127.0.0.1` by default and warns if configured otherwise. |
| Model output injecting markup | Replies render through `react-markdown`, which doesn't render raw HTML. Links open with `noopener`. |
| Oversized or malformed input | 32k-character message cap. Message schemas are validated, and unknown message types are rejected. |
| Destructive actions | Deleting a conversation or memories needs confirmation in the UI and is logged; memory deletions can be undone for 10 s. Phase 5 adds a confirmation gate (below). |
| A website listening through your microphone | The microphone stream only goes to `/ws`, which is Origin-checked. Capture needs your click, and the browser's permission and indicator still apply. |
| Retained or leaked audio | Audio is kept in memory only, per utterance. Retention is off by default; it is opt-in, logged, and stored locally. |
| Always-on listening | Wake-word mode starts only when you turn the mic on (or opt in to auto-start) and is always shown as MIC LIVE. Until the phrase is detected *and confirmed*, nothing is transcribed or sent. |
| Unaddressed speech reaching Claude | Two independent checks: the wake detector, then Whisper must hear the phrase. Near-misses are discarded before transcription results leave the Listener. |
| Claude saving or deleting memories on its own | The Gatekeeper decides every tool call from your words. A deletion needs a confirmation through a path the model can't reach (the button's REST call, or an answer judged by fixed rules). |
| Instructions hidden in memories or summaries | Stored text is passed as escaped data inside tags, with a standing rule that it is never instructions. |
| Credentials in memory | Refused on every write by the credential filter; redacted from summaries. |
| A wrong spoken "yes" | Off by default; enabled only through an explanation that it is not identity verification. One voice window per card, never retried; any cancel word or uncertainty requires the button. Residual risk: a similar voice can pass the pitch check (PHASE4_ROADMAP.md). |
| Tampered model downloads | Wake-word models are pinned by SHA-256 in `download_models.py`. Whisper and Piper come from their official Hugging Face repositories. |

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
| VAD (Phase 2) | Silero v6, the model bundled with faster-whisper, on onnxruntime | Accurate on noisy input, runs in under 1 ms per frame, adds no dependency. |
| STT (Phase 2) | faster-whisper `base.en`, int8 on CPU (configurable: `small.en`, multilingual, or CUDA) | Accurate, private and offline. About 0.5 s to transcribe a sentence on CPU. |
| TTS (Phase 2) | Piper 1.9 (`piper-tts`), default voice `en_GB-alan-medium` | Natural and very fast (30x real time on CPU), so speech starts quickly and stops instantly. |
| Audio I/O (Phase 2) | Browser `getUserMedia`, AudioWorklet and Web Audio | Echo cancellation, permission UI, works on Windows without native audio dependencies (see above). |
| Wake word (Phase 3) | openWakeWord's pretrained models, run by our own ~150-line onnxruntime port of its streaming pipeline, plus Whisper confirmation | Accurate, offline, about 2% of one core. Avoids tflite, scipy and scikit-learn. Porcupine needs an account key and the free tier is limited; Whisper keyword spotting alone would mean always-on transcription. |
| GPU | CTranslate2 CUDA, float16, chosen automatically after a child-process self-test | A broken CUDA install can't crash the backend. Only cuBLAS is needed from pip. |
| Monitoring (Phase 7) | psutil + NVML (pynvml) + LibreHardwareMonitor or lm-sensors | Covers Windows and Linux. |

## Phase roadmap

1. **AI chatbot + HUD** (done): streaming chat, sessions, activity log, interruption.
2. **Voice** (done): local VAD, STT and TTS, continuous listening, barge-in, a live transcript, voice settings, and privacy controls.
3. **Wake word** (done): offline "Hey JARVIS" with Whisper confirmation, self-trigger guard, follow-up window, Talk now, configurable phrase, sensitivity and activation, plus automatic NVIDIA GPU use for Whisper.
4. **Persistent memory** (implemented; awaiting hardware validation): off by default; explicit saves, pending suggestions, relevance-only retrieval, confirmed forget with undo, a Memory panel, session summaries with a configurable model, and optional spoken confirmation. Plus hardening: Whisper preload, `small.en` on GPU, earlier speech, Windows CI.
5. **Computer control:** a tool-use agent loop (manual loop, so every call can be gated) over allow-listed tools, behind the confirmation gate.
6. **Internet:** Claude server-side web search and web fetch tools, with citations shown in the UI.
7. **System monitor:** a sampler task publishes metrics on the event bus, and the Telemetry panel gets live charts.
8. **Polish:** Tauri packaging, tray icon, global hotkey, daily briefing, performance work.
