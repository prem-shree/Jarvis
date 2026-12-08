# J.A.R.V.I.S. — personal AI desktop assistant

A personal AI assistant that runs locally, with a cinematic HUD interface, a Python core and Claude for reasoning. You can talk to it by voice or text.

![JARVIS HUD](docs/screenshots/phase1-hud.png)

**Status: Phases 1–2 of 8 are complete.**

- **Phase 1:** streaming chat, saved sessions, interruption, activity log, and the HUD.
- **Phase 2:** local voice. Silero VAD and faster-whisper handle speech recognition, and Piper speaks the replies. Listening is continuous, so there is no push-to-talk. You can interrupt JARVIS by talking over it. The HUD shows live transcription and is driven by real audio, and voice settings persist.

The design for every phase is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

![Voice: hearing you](docs/screenshots/phase2-hearing.png)

## Requirements

- **Python 3.11–3.13.** 3.12 or 3.13 is recommended, especially on Windows, where every voice dependency ships ready-made wheels.
- **Node.js 20+**, tested on 22.
- **An Anthropic API key** from <https://console.anthropic.com/>.
- **About 450 MB of disk** for the speech models. Any modern CPU is fine; a GPU is optional.
- **A Chromium-based browser** (Chrome or Edge) or Firefox, for microphone capture. Open JARVIS at `http://127.0.0.1:8765` or `http://localhost:8765`. Browsers only allow the microphone on a secure origin, and localhost counts as one.

## Setup

**macOS / Linux**
```bash
scripts/setup.sh        # venv + Python deps, UI build, speech models, creates .env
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
.venv/bin/python scripts/download_models.py               # speech models (one-time)
cp .env.example .env                                      # add your key
cd backend && ../.venv/bin/python -m jarvis.main
```

**Development with hot reload:** `scripts/dev.sh` runs the backend with auto-reload on `:8765` and the Vite UI on <http://127.0.0.1:5173>, which proxies `/api` and `/ws` to the backend.

## Speech models

`scripts/download_models.py` downloads the models from Hugging Face once. After that, all speech processing runs offline.

| What | Default | Stored in | Size |
|---|---|---|---|
| Speech recognition (faster-whisper / CTranslate2) | `base.en` | `models/whisper/base.en/` | 141 MB |
| Voice activity detection (Silero v6) | ships inside the `faster-whisper` package | — | 2 MB |
| Voices (Piper) | `en_GB-alan-medium` (British male, the default JARVIS voice), `en_GB-northern_english_male-medium`, `en_US-ryan-high`, `en_GB-jenny_dioco-medium` | `models/piper/*.onnx` + `.onnx.json` | about 300 MB |

```bash
python scripts/download_models.py --whisper small.en             # more accurate, ~3x slower
python scripts/download_models.py --skip-whisper --voice en_US-lessac-high   # add any Piper voice
```

The browse page for all Piper voices is <https://rhasspy.github.io/piper-samples/>. New voices show up in **Voice settings** automatically. To move the models, set `JARVIS_MODELS_DIR`. To use a different Whisper model, set `JARVIS_STT_MODEL` to match a downloaded one. For an NVIDIA GPU, set `JARVIS_STT_DEVICE=cuda` and `JARVIS_STT_COMPUTE_TYPE=float16`; this needs the CUDA 12 and cuDNN 9 runtime.

## Using it

| Action | How |
|---|---|
| Send a typed message | `Enter` (`Shift+Enter` for a new line) |
| **Talk** | Click the mic button (or the **MIC** chip, or press `Ctrl+Shift+M`), then just speak. JARVIS detects when you've finished, shows a live transcript while you talk, and answers out loud. |
| **Interrupt** | Start talking while JARVIS is speaking: it stops at once and handles your new request. **Stop** or `Esc` also works. Sending a new typed message interrupts too. |
| Voice settings | **Voice → Settings**: microphone, voice (with preview), speed, volume, end-of-speech pause, whether to speak replies to typed messages, and audio retention |
| New session | **+ New** or `Ctrl+Shift+N` |
| Delete a session | Hover it and click **×**, then confirm |

**HUD states:** *Standing by* · *Listening* (mic open) · *Hearing you* (speech detected; mint glow) · *Processing / Analysing / Responding* · *Speaking*. The waveform and core react to the real microphone signal and to JARVIS's own voice.

**Echo and speakers.** The browser's echo cancellation is on, so on most laptops you can interrupt JARVIS while it talks through the speakers. If it ever interrupts itself, wear headphones or turn the volume down.

## Privacy

- Speech recognition and synthesis run **on this computer**. Only the recognised *text* of your request is sent to Claude, just like a typed message.
- The microphone is **off on every start** and only turns on when you click. While it's open you'll see a red **MIC LIVE** chip, a red mic button and a LIVE badge, plus the browser's own recording indicator. Every mic on/off event is recorded in the activity log.
- Raw audio is held in memory only while an utterance is transcribed, then discarded. **Keep recordings** (off by default) saves each recognised utterance as a WAV file in `data/recordings/`. Turning it on or off is logged.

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
| `JARVIS_DB_PATH` | `data/jarvis.db` | SQLite file: conversations, activity log, settings |
| `JARVIS_MODELS_DIR` | `models` | Where the speech models live |
| `JARVIS_STT_MODEL` | `base.en` | Folder under `models/whisper/` |
| `JARVIS_STT_DEVICE` / `JARVIS_STT_COMPUTE_TYPE` | `cpu` / `int8` | `cuda` / `float16` for an NVIDIA GPU |
| `JARVIS_STT_LANGUAGE` | `en` | Leave empty for auto-detection with multilingual models |
| `JARVIS_TTS_DEFAULT_VOICE` | `en_GB-alan-medium` | Used until you pick another in the UI |

Voice preferences (mic, voice, speed, volume, pause length, speaking options and retention) are set in the UI. They are stored in SQLite and survive restarts.

## Troubleshooting voice

| Symptom | Fix |
|---|---|
| "Microphone access was blocked" | Allow the microphone in the browser's site settings (the padlock icon). On Windows, also check *Settings → Privacy & security → Microphone → Let desktop apps / browsers access your microphone*. |
| "Speech recognition model … is not installed" | Run `python scripts/download_models.py`. The Subsystems panel shows **NO MODEL** until you do. |
| The mic button does nothing / "secure origin" | Open JARVIS at `http://127.0.0.1:8765`. A LAN IP or plain-http hostname isn't treated as secure by the browser. |
| JARVIS interrupts itself | Use headphones or lower the volume; your browser or OS may not cancel echo from these speakers. |
| Cuts you off mid-sentence | Raise **End-of-speech pause** in Voice settings. It takes effect the next time you turn the mic on. |
| Recognition accuracy | Try `--whisper small.en` (and set `JARVIS_STT_MODEL=small.en`), and speak close to the mic. |

## Tests

```bash
cd backend && ../.venv/bin/python -m pytest -q        # 58 tests: Phase 1 + voice (real models when downloaded)
cd frontend && npm run typecheck
node e2e/voice.e2e.cjs                                 # real browser, real speech models (see below)
```

- **Backend suite.** It uses a scripted stand-in for Claude, so it needs no API key. Voice tests run in two layers:
  - fast fakes, covering segmentation, barge-in, failures, reconnection, settings and retention;
  - the **real** Silero, Whisper and Piper models: real speech in, transcript, chat, then synthesised audio out over the WebSocket. These skip automatically if the models aren't downloaded.
- **Browser E2E** (`e2e/voice.e2e.cjs`). It launches Chromium with a fake capture device that plays Piper-rendered speech into `getUserMedia`, so the whole chain runs for real: AudioWorklet capture, VAD, Whisper, chat, Piper and Web Audio playback, including barge-in. It also covers permission and device failures, settings persistence across reloads, and backend restart and recovery. It needs the [`playwright`](https://playwright.dev) package with Chromium (`npm i -g playwright && npx playwright install chromium`), and the UI built first.

## Project layout

```
backend/
  jarvis/
    config.py            settings from env / .env
    main.py              FastAPI app factory + entry point
    api/ws.py            WebSocket session: chat, cancel, voice audio in/out, barge-in
    api/rest.py          health, conversations, activity
    api/voice.py         voice status, voices, settings
    brain/assistant.py   turn orchestration
    brain/llm.py         Claude streaming client
    brain/persona.py     JARVIS persona + per-turn context (spoken-style for voice)
    voice/vad.py         streaming Silero VAD + utterance segmenter
    voice/stt.py         faster-whisper speech-to-text
    voice/tts.py         Piper text-to-speech
    voice/text.py        markdown → speakable sentences
    voice/session.py     per-connection Listener (mic → text) and Speaker (text → audio)
    voice/engines.py     shared lazily-loaded models + persisted preferences
    voice/prefs.py       voice preference schema
    core/events.py       pub/sub to the UI
    core/activity.py     activity log
    storage/db.py        SQLite
  tests/
frontend/
  public/mic-processor.js          AudioWorklet: mic → 16 kHz int16 frames
  src/lib/voice/MicCapture.ts      getUserMedia, device fallback, levels, error classification
  src/lib/voice/SpeechPlayer.ts    streamed speech playback, volume, analyser
  src/hooks/useVoice.ts            mic state machine, transcripts, playback, settings
  src/hooks/useJarvisSocket.ts     reconnecting WebSocket (JSON + binary) + latency
  src/components/                  ArcCore, Waveform, ChatPanel, VoicePanel, VoiceSettings, …
e2e/                               browser voice E2E (server with scripted LLM + Playwright)
models/                            downloaded speech models (git-ignored)
docs/ARCHITECTURE.md
scripts/                           setup / run / dev / download_models
```

## Licences

JARVIS's own code has no third-party licence obligations, but it depends on packages with their own licences:

- **`piper-tts` 1.9** is GPL-3.0. That's fine for personal use. If you ever *distribute* JARVIS bundled with Piper, the GPL applies to that distribution.
- **Piper voices** each carry their own licence, listed in the voice's `MODEL_CARD` on Hugging Face.
- **faster-whisper** and **Silero VAD** are MIT.
