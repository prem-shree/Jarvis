# J.A.R.V.I.S. — personal AI desktop assistant

A personal AI assistant that runs locally, with a cinematic HUD interface, a Python core and Claude for reasoning. You can talk to it by voice or text.

![JARVIS HUD](docs/screenshots/phase1-hud.png)

**Status: Phases 1–4 of 8 are implemented** (Phase 4, persistent memory, is tested automatically and in Windows CI but not yet validated on real hardware). New here? Follow **[docs/SETUP_AND_TESTING.md](docs/SETUP_AND_TESTING.md)**: install, API key, GPU check, and a step-by-step test checklist. To validate on your own hardware (GPU speed-up, wake-word accuracy, false activations through speakers, latency, privacy, start with Windows, memory, and that nothing spoken can approve a deletion), use **[docs/VALIDATION.md](docs/VALIDATION.md)**: exact commands, expected output and a results template.

- **Phase 1:** streaming chat, saved sessions, interruption, activity log, and the HUD.
- **Phase 2:** local voice. Silero VAD and faster-whisper handle speech recognition, and Piper speaks the replies. Listening is continuous, so there is no push-to-talk. You can interrupt JARVIS by talking over it. The HUD shows live transcription and is driven by real audio, and voice settings persist.
- **Phase 3:** "Hey JARVIS" wake word, detected offline. While JARVIS waits for the phrase, audio is only scored locally and then discarded. Each detection is double-checked by speech recognition before anything happens. JARVIS can't wake itself, there's a follow-up window and a "Talk now" button, and sensitivity and phrase are configurable. Whisper uses an NVIDIA GPU automatically when one passes a self-test.
- **Phase 4:** persistent memory, **off until you turn it on**. "Remember that …" saves at once (with Undo); things JARVIS notices are only suggestions until you keep them. Each request carries only the few memories relevant to it, and "Used N memories" under the reply shows which. Forgetting is always previewed and needs your confirmation, followed by a 10-second undo. A Memory panel lets you search, edit (with history), pin, mark sensitive, delete and export everything. Session summaries, made by a cheaper configurable model, keep long conversations' beginnings and let later sessions pick up where you left off. Credentials are never stored. Hardening: Whisper preloads at start-up, `small.en` is picked on a working GPU, speech starts at the first clause, and a Windows CI runs every test on each push.

The design for every phase is in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

![Waiting for the wake word](docs/screenshots/phase3-armed.png)

## Requirements

- **Python 3.11–3.13.** 3.12 or 3.13 is recommended, especially on Windows, where every voice dependency ships ready-made wheels.
- **Node.js 20+**, tested on 22.
- **An Anthropic API key** from <https://console.anthropic.com/>.
- **About 450 MB of disk** for the speech and wake-word models. Any modern CPU is fine. An **NVIDIA GPU** is optional: it is used for speech recognition when present (about 550 MB more for the cuBLAS library; no CUDA Toolkit needed).
- **A Chromium-based browser** (Chrome or Edge) or Firefox, for microphone capture. Open JARVIS at `http://127.0.0.1:8765` or `http://localhost:8765`. Browsers only allow the microphone on a secure origin, and localhost counts as one.

## Setup

**macOS / Linux**
```bash
scripts/setup.sh        # venv + deps (+ GPU support if an NVIDIA GPU is found), UI, models, .env, doctor
# edit .env and set ANTHROPIC_API_KEY=...
scripts/run.sh          # then open http://127.0.0.1:8765
```

**Windows (PowerShell)**
```powershell
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1     # add -NoGpu to skip GPU support
# edit .env and set ANTHROPIC_API_KEY=...
.venv\Scripts\python scripts\doctor.py --live                  # verify everything, incl. one tiny Claude request
powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open   # opens the JARVIS window when ready
# (without -Open: open http://127.0.0.1:8765 yourself)
# optional, off by default: start with Windows
powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Enable
```

**Manual setup**
```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements-dev.txt     # Windows: .venv\Scripts\pip
cd frontend && npm install && npm run build && cd ..
.venv/bin/pip install -r backend/requirements-gpu.txt     # optional: NVIDIA GPU for Whisper
.venv/bin/python scripts/download_models.py               # speech + wake-word models (one-time)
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
| Wake word (openWakeWord) | `hey_jarvis_v0.1` (+ Alexa, Hey Mycroft, Hey Rhasspy) | `models/wakeword/*.onnx`, SHA-256 checked | 6 MB |
| Voices (Piper) | `en_GB-alan-medium` (British male, the default JARVIS voice), `en_GB-northern_english_male-medium`, `en_US-ryan-high`, `en_GB-jenny_dioco-medium` | `models/piper/*.onnx` + `.onnx.json` | about 300 MB |

```bash
python scripts/download_models.py --whisper small.en             # more accurate, ~3x slower
python scripts/download_models.py --skip-whisper --voice en_US-lessac-high   # add any Piper voice
```

The browse page for all Piper voices is <https://rhasspy.github.io/piper-samples/>. New voices show up in **Voice settings** automatically. To move the models, set `JARVIS_MODELS_DIR`. To use a different Whisper model, set `JARVIS_STT_MODEL` to match a downloaded one. **Custom wake words:** train one with [openWakeWord](https://github.com/dscripka/openWakeWord#training-new-models), then drop the `.onnx` into `models/wakeword/`. It appears in Voice settings.

**NVIDIA GPU:** nothing to configure (`JARVIS_STT_DEVICE=auto`).
- When Whisper first loads, JARVIS runs a short self-test on the GPU in a separate process, so a broken CUDA setup can't crash the backend.
- If the test passes, Whisper runs there in float16. Otherwise it uses the CPU, and the reason is shown in Voice settings.
- It needs only the NVIDIA driver plus `pip install -r backend/requirements-gpu.txt`, which supplies cuBLAS 12 (cuDNN ships with CTranslate2).
- `python scripts/doctor.py` reports the GPU, runs the self-test and benchmarks CPU against GPU.

With a GPU, `small.en` is affordable and more accurate.

## Using it

| Action | How |
|---|---|
| Send a typed message | `Enter` (`Shift+Enter` for a new line) |
| **Talk (wake word, default)** | Turn the mic on (mic button, **MIC** chip or `Ctrl+Shift+M`). The core turns amber: say **"Hey JARVIS, …"** with your request, in one go or with a pause. You hear a chime and see a live transcript, and the answer is spoken. For a few seconds afterwards you can ask a follow-up without the phrase. |
| Talk now (no phrase) | **Talk now** in the Voice panel, or `Ctrl+Shift+J` |
| **Talk (mic button mode)** | Voice settings → Activation → *Mic button*: while the mic is on, everything you say is a request (Phase 2 behaviour). |
| **Interrupt** | Start talking while JARVIS is speaking, or say "Hey JARVIS": it stops at once and handles your new request. **Stop** or `Esc` also works, and so does sending a new typed message. With speakers you can limit interruption to the wake word (*Interrupt JARVIS by talking* off). |
| Voice settings | **Voice → Settings**: activation (wake word or mic button), wake phrase, sensitivity, follow-up window, chime, auto-listen on open, microphone, voice (with preview), speed, volume, end-of-speech pause, speaking options, and audio retention |
| Voice diagnostics | **Voice → Test**: live wake-word score against its threshold, confirmed wakes and ignored near-misses (per hour), the highest score that didn't wake, a speaker self-trigger test, and the timing of the last spoken request (recognition, Claude's first words, first audio) |
| New session | **+ New** or `Ctrl+Shift+N` |
| Delete a session | Hover it and click **×**, then confirm |
| **Memory** | The **Memory off/on** chip in the header, or `Ctrl+Shift+Y`. The first time, an explanation card offers **Turn memory on**. |
| Remember / forget | *"Remember that I take my coffee black."* (saved, with Undo) · *"Forget everything about Priya."* (a card lists every match; nothing is deleted until you press **Forget N**, then Undo for 10 s) |
| Confirming a deletion | Only the card's **Forget N** button (and typing `FORGET` for *Forget everything*). Saying or typing "yes" never deletes anything. |

**HUD states:** *Standing by* · *Say "Hey JARVIS"* (amber: mic open, waiting for the wake word) · *Listening* (mic open, taking a request) · *Hearing you* (speech detected; mint glow) · *Processing / Analysing / Responding* · *Speaking*. The waveform and core react to the real microphone signal and to JARVIS's own voice.

**Echo and speakers.** The browser's echo cancellation is on, so on most laptops you can interrupt JARVIS while it talks through the speakers. If it ever interrupts itself, wear headphones or turn the volume down.

## Privacy

- Speech recognition and synthesis run **on this computer**. Only the recognised *text* of your request is sent to Claude, just like a typed message.
- The microphone is **off on every start** and only turns on when you click. The exception is the opt-in *Listen for the wake word as soon as JARVIS opens*, which is off by default and logged when used. While it's open you'll see a red **MIC LIVE** chip, a red mic button and a LIVE badge, plus the browser's own recording indicator. Every mic on/off event is recorded in the activity log.
- **While waiting for the wake word**, audio is turned into features for the detector and dropped about 2 s later. Nothing is transcribed, stored or sent. Whisper runs only when the detector fires, to confirm the phrase. An unconfirmed detection is logged without any of the words heard.
- Raw audio is held in memory only while an utterance is transcribed, then discarded. **Keep recordings** (off by default) saves each recognised utterance as a WAV file in `data/recordings/`. Turning it on or off is logged.
- **Memory is off by default** and stored only in `data/jarvis.db`. While on, only the memories relevant to a request are sent with it, plus summary requests to the summary model. Turning it off stops retrieval, saving, suggestions and summaries, and deletes nothing. Memory text is passed to Claude as data, never as instructions. Only your click on the card's button can confirm a deletion: not Claude, not anything said aloud, not a chat message. Passwords, keys and card numbers are refused on every write and redacted from summaries.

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
| `JARVIS_STT_DEVICE` / `JARVIS_STT_COMPUTE_TYPE` | `auto` / `auto` | `auto`: the GPU (float16) if it passes a self-test, else the CPU (int8). Force with `cuda` or `cpu`. |
| `JARVIS_STT_LANGUAGE` | `en` | Leave empty for auto-detection with multilingual models |
| `JARVIS_TTS_DEFAULT_VOICE` | `en_GB-alan-medium` | Used until you pick another in the UI |
| `JARVIS_STT_PRELOAD` | `true` | Load Whisper in the background at start-up (reads model files only; the mic stays off) |
| `JARVIS_STT_GPU_MODEL` | `small.en` | Used instead of `JARVIS_STT_MODEL` on a GPU that passes the self-test, if downloaded. Empty turns it off. |
| `JARVIS_SUMMARY_MODEL` | `claude-haiku-5-5` | Model for session summaries (only while memory is on) |
| `JARVIS_SUMMARY_EFFORT` | `low` | Effort for summary requests |

Voice preferences (activation, wake phrase, sensitivity, follow-up, mic, voice, speed, volume, pause length, speaking options and retention) and memory preferences are set in the UI. They are stored in SQLite and survive restarts.

## Troubleshooting voice

| Symptom | Fix |
|---|---|
| "Microphone access was blocked" | Allow the microphone in the browser's site settings (the padlock icon). On Windows, also check *Settings → Privacy & security → Microphone → Let desktop apps / browsers access your microphone*. |
| "Speech recognition model … is not installed" | Run `python scripts/download_models.py`. The Subsystems panel shows **NO MODEL** until you do. |
| The mic button does nothing / "secure origin" | Open JARVIS at `http://127.0.0.1:8765`. A LAN IP or plain-http hostname isn't treated as secure by the browser. |
| JARVIS interrupts itself | Use headphones or lower the volume; your browser or OS may not cancel echo from these speakers. |
| Cuts you off mid-sentence | Raise **End-of-speech pause** in Voice settings. It takes effect the next time you turn the mic on. |
| Wake word rarely triggers | Raise **Sensitivity**, speak toward the mic, or use a headset. **Talk now** always works. |
| Wakes when not called | Lower **Sensitivity**. A false wake still sends nothing unless speech recognition also hears the phrase. |
| GPU not used | `python scripts/doctor.py` says why. Usually it's fixed by `pip install -r backend/requirements-gpu.txt` or a driver update. |
| Recognition accuracy | Try `--whisper small.en` (and set `JARVIS_STT_MODEL=small.en`), and speak close to the mic. |

## Tests

```bash
python scripts/doctor.py [--live]                      # readiness check on this machine
python scripts/doctor.py --live-memory                 # remember/recall/confirmed forget with Claude, throwaway database
python scripts/doctor.py --live-summaries              # summary-accuracy set against JARVIS_SUMMARY_MODEL
cd backend && ../.venv/bin/python -m pytest -q        # 430+ tests: Phases 1-4 (real models when downloaded)
cd frontend && npm run typecheck
node e2e/voice.e2e.cjs                                 # real browser, real speech models (see below)
node e2e/memory.e2e.cjs                                # memory UI, forget cards, button-only deletion
```

- **Backend suite.** It uses a scripted stand-in for Claude, so it needs no API key. Voice tests run in two layers:
  - fast fakes, covering segmentation, barge-in, failures, reconnection, settings and retention;
  - the **real** Silero, Whisper and Piper models: real speech in, transcript, chat, then synthesised audio out over the WebSocket. These skip automatically if the models aren't downloaded.
- Wake-word tests check the detector against the reference openWakeWord implementation's numbers, real "Hey JARVIS" speech, near-misses ("Hey Travis") that must never reach Claude, the self-trigger guard, the follow-up window and re-arming. The GPU tests cover device selection and a crashing CUDA self-test.
- **Memory tests** cover the Gatekeeper (your words decide; Claude can't approve deletions), confirmed forget and undo, the credential filter, relevance-only retrieval and summaries. Regression tests prove that nothing spoken or typed in the chat can approve a deletion: through fakes, the real speech models (including a second voice speaking over yours) and the browser. `e2e/memory.e2e.cjs` (14 scenarios) drives the memory UI end to end in a real browser.
- **Browser E2E** (`e2e/voice.e2e.cjs`, 13 scenarios). It launches Chromium with a fake capture device that plays Piper-rendered speech into `getUserMedia`, so the whole chain runs for real: AudioWorklet capture, VAD, Whisper, chat, Piper and Web Audio playback, including barge-in. It also covers permission and device failures, settings persistence across reloads, and backend restart and recovery. It needs the [`playwright`](https://playwright.dev) package with Chromium (`npm i -g playwright && npx playwright install chromium`), and the UI built first.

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
    voice/wakeword.py    offline wake-word detector (openWakeWord models on onnxruntime)
    voice/gpu.py         NVIDIA detection, CUDA libraries, crash-safe GPU self-test
    voice/engines.py     shared lazily-loaded models + persisted preferences
    voice/prefs.py       voice preference schema
    core/events.py       pub/sub to the UI
    core/activity.py     activity log
    storage/db.py        SQLite
    memory/              Phase 4: store + revisions (store.py), Gatekeeper (gate.py), intent rules (intent.py),
                         retrieval (context.py), forget requests (forget.py), credential filter (secrets.py),
                         spoken count for a deletion card (card_prompt.py), summaries (summariser.py)
    api/memory.py        memory REST API (the only way to confirm a deletion)
  tests/
frontend/
  public/mic-processor.js          AudioWorklet: mic → 16 kHz int16 frames
  src/lib/voice/MicCapture.ts      getUserMedia, device fallback, levels, error classification
  src/lib/voice/SpeechPlayer.ts    streamed speech playback, volume, analyser
  src/hooks/useVoice.ts            mic state machine, transcripts, playback, settings
  src/hooks/useJarvisSocket.ts     reconnecting WebSocket (JSON + binary) + latency
  src/components/                  ArcCore, Waveform, ChatPanel, VoicePanel, VoiceSettings, …
e2e/                               browser E2E: voice and memory (server with scripted LLM + Playwright)
models/                            downloaded speech models (git-ignored)
docs/ARCHITECTURE.md
docs/SETUP_AND_TESTING.md          install + GPU + test checklist for a real machine
docs/VALIDATION.md                 hardware validation with pass marks + results template
docs/PHASE4_ROADMAP.md             Phase 4 plan, progress, implementation notes and known limitations
docs/PHASE4_ARCHITECTURE.md        Phase 4 technical design: schema, retrieval, privacy, summaries
scripts/                           setup / run (-Open) / autostart (Windows) / dev / download_models / doctor
```

## Licences

JARVIS's own code has no third-party licence obligations, but it depends on packages with their own licences:

- **`piper-tts` 1.9** is GPL-3.0. That's fine for personal use. If you ever *distribute* JARVIS bundled with Piper, the GPL applies to that distribution.
- **Piper voices** each carry their own licence, listed in the voice's `MODEL_CARD` on Hugging Face.
- **faster-whisper** and **Silero VAD** are MIT.
- **openWakeWord**: `voice/wakeword.py` re-implements its streaming inference, whose code is Apache-2.0. Its pretrained models, including "Hey Jarvis", are **CC BY-NC-SA 4.0: non-commercial use only**. A custom-trained model avoids that restriction.
