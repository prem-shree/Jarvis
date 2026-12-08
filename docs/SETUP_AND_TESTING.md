# Setting up and testing JARVIS on your machine

This guide takes a fresh Windows laptop (written with an Alienware / NVIDIA machine in mind) to a verified, working JARVIS. It covers:

- installing it
- adding the API key
- downloading the models
- using the GPU
- starting it and turning on the microphone
- a full test checklist, including real conversations with Claude and persistent memory (Phase 4).

macOS and Linux differences are noted where they matter.

It takes about 20 minutes, most of it downloads. At the end, `scripts\doctor.py` gives a single READY / NOT READY verdict.

---

## 1. What you need

| | Requirement | Check |
|---|---|---|
| OS | Windows 10 or 11 (64-bit). macOS and Linux also work. | |
| Python | **3.12** (3.11–3.13 work) from python.org or winget, **not** the Microsoft Store. In the python.org installer tick *"Add python.exe to PATH"*. | `py -3.12 --version` |
| Node.js | **22 LTS** (20+ works) | `node -v` |
| Git | any recent version | `git --version` |
| Visual C++ runtime | *Microsoft Visual C++ 2015–2022 Redistributable (x64)*. The speech engines need it. Most gaming laptops already have it. | `dir C:\Windows\System32\msvcp140.dll` |
| Browser | **Edge or Chrome** (Firefox works, but not for the JARVIS window or auto-start) | |
| Microphone | built-in or headset. A headset gives the best results. | |
| NVIDIA driver | optional, for GPU speech recognition. Any current Game Ready or Studio driver (R525 or newer). **No CUDA Toolkit needed.** | `nvidia-smi` |
| Anthropic API key | from <https://console.anthropic.com/> → *API Keys* | |
| Disk | ~1 GB without GPU support, ~1.6 GB with it | |

### Installing the prerequisites on a clean Windows machine

Open **PowerShell** (Start → type *PowerShell*; it doesn't need to run as administrator) and run:

```powershell
winget install -e --id Python.Python.3.12
winget install -e --id OpenJS.NodeJS.LTS
winget install -e --id Git.Git
winget install -e --id Microsoft.VCRedist.2015+.x64
```

- `winget` comes with Windows 10 (21H1 and later) and Windows 11. If it's missing, install *App Installer* from the Microsoft Store, or download each installer from python.org, nodejs.org, git-scm.com and Microsoft's VC++ page.
- Then **close PowerShell and open a new window**. The new programs are only on the PATH of windows opened after installing.
- Windows blocks scripts by default. Every command in this guide passes `-ExecutionPolicy Bypass` for that one run, so you don't need to change any system setting.

## 2. Install

```powershell
git clone https://github.com/prem-shree/Jarvis.git
cd Jarvis
git checkout ccr-eb511a7d-zuv2w2        # the branch with Phases 1-3, until it is merged
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
```

If the repository is private, `git clone` opens a GitHub sign-in window (Git Credential Manager) the first time.

Choose a folder without OneDrive syncing (for example `C:\dev\Jarvis`, not `Documents`). Syncing the ~1.5 GB of models and the virtual environment slows everything down and can lock files during setup.

`setup.ps1` does all of the following and stops with a clear message if a step fails:

0. Checks for Python, Node.js and the Visual C++ runtime, and prints the `winget` command for anything missing.
1. Creates `.venv` (with Python 3.12 if the `py` launcher finds it) and installs the Python packages.
2. **Detects an NVIDIA GPU.** If it finds one, it also installs `backend\requirements-gpu.txt`: NVIDIA's cuBLAS library, about 550 MB. Add `-NoGpu` to skip this.
3. Builds the UI (`npm install`, `npm run build`).
4. Downloads the local models (section 4).
5. Creates `.env` from `.env.example`.
6. Runs `scripts\doctor.py --quick`. On a fresh install it reports NOT READY until you add the API key.

macOS / Linux: `scripts/setup.sh` (or `scripts/setup.sh --no-gpu`).

## 3. Add your API key

Open `.env` in the project folder (for example `notepad .env`) and set:

```ini
ANTHROPIC_API_KEY=sk-ant-...
```

- Only the Python backend reads the key, and it is never sent to the browser. The UI only learns *whether* a key is configured.
- `.env` is git-ignored. Don't commit it, paste it into chats or put it in screenshots.
- Optional settings (model, reasoning effort, your title, and so on) are listed in `.env.example` and the README.

**Check that the key actually works**. This sends one tiny request (a fraction of a cent):

```powershell
.\.venv\Scripts\python scripts\doctor.py --live
```

Expected near the end: `[ OK ] Claude replied (...)` with a one-sentence reply and the latency. Common failures:

| Doctor says | Meaning |
|---|---|
| `My API credentials were rejected` | The key is wrong, revoked, or has a stray space or quote. |
| `The API rejected the request: … credit balance …` | Add credit in the console (Plans & Billing). |
| `doesn't have permission to use the configured model` | The key's workspace can't use the model. Check `JARVIS_MODEL`. |
| `I can't reach the AI service` | Network, VPN or proxy problem. |

**Memory (Phase 4) is off until you turn it on** in the Memory panel, and needs no extra setup. Session summaries use a cheaper model, `JARVIS_SUMMARY_MODEL` (default `claude-haiku-5-5`, effort `JARVIS_SUMMARY_EFFORT=low`). Two optional live checks use your key:

```powershell
.\.venv\Scripts\python scripts\doctor.py --live-memory      # remember -> recall -> confirmed forget, on a temporary database (about a cent)
.\.venv\Scripts\python scripts\doctor.py --live-summaries   # 20 synthetic conversations through the summary model (a few cents)
```

Neither reads or changes your own memories or conversations.

## 4. Models (downloaded once, then fully offline)

`setup` runs `scripts\download_models.py`, which you can re-run at any time. Files already present are skipped.

| Model | Purpose | Where | Size |
|---|---|---|---|
| faster-whisper `base.en` | speech → text | `models\whisper\base.en\` | 141 MB |
| Piper voices (4) | text → speech | `models\piper\` | ~300 MB |
| openWakeWord (Hey JARVIS + 3 alternatives) | wake word | `models\wakeword\` | 6 MB, SHA-256 checked |
| Silero VAD | end-of-speech detection | inside the faster-whisper package | 2 MB |

With a GPU you can afford a more accurate recogniser:

```powershell
.\.venv\Scripts\python scripts\download_models.py --whisper small.en
# then add to .env:  JARVIS_STT_MODEL=small.en
```

**Custom wake words.** Train a phrase with openWakeWord's training notebook (<https://github.com/dscripka/openWakeWord#training-new-models>). Copy the resulting `my_phrase.onnx` into `models\wakeword\` and pick it in Voice settings.

## 5. Use the NVIDIA GPU for speech recognition

There's nothing to configure: `JARVIS_STT_DEVICE` defaults to `auto`. On each start, JARVIS:

1. checks that CTranslate2 (Whisper's engine) can see a CUDA device;
2. runs a short **self-test in a separate process**: it loads Whisper on the GPU and transcribes a second of audio. A broken CUDA install can crash a process outright, so the test is kept away from the main backend;
3. uses the GPU (float16) if the test passed. Otherwise it uses the CPU (int8) and shows the reason in Voice settings and in the backend log.

**Verify on your laptop:**

```powershell
nvidia-smi                                         # driver OK? lists your RTX GPU
.\.venv\Scripts\python scripts\doctor.py           # full check incl. GPU benchmark
```

Expected doctor output:

```
== NVIDIA GPU (speech recognition) ==
[ OK ] GPU: NVIDIA GeForce RTX ..., <driver>, <memory> MiB
[ OK ] CUDA devices visible to CTranslate2: 1
[ OK ] GPU self-test passed: Whisper ran on the GPU (float16) (...)
[ OK ] JARVIS will use the GPU for Whisper: JARVIS_STT_DEVICE=auto
[ OK ] Whisper base.en on CPU: ... ms for 5.x s of speech: "..."
[ OK ] Whisper base.en on CUDA: ... ms for 5.x s of speech: "..."
[ OK ] Whisper small.en on CUDA: ... ms for 5.x s of speech: "..."
[INFO] GPU speed-up: ...x (base.en, CPU vs GPU)
[INFO] Speech recognition model on this GPU: small.en: ... ms for 5.x s of speech
```

The `small.en` lines appear when it is downloaded (`setup.ps1` does this when it finds an NVIDIA GPU). In the app, **Subsystems → Speech recognition** reads `ONLINE · GPU`, and **Voice → Recognition** shows `whisper small.en · GPU float16` (`base.en` if small.en isn't downloaded). Both appear after the first time the mic is used, when the model loads.

| Problem | Fix |
|---|---|
| `nvidia-smi not found` | Install or update the NVIDIA driver from nvidia.com or Alienware Command Center. |
| `CUDA not usable by CTranslate2` | Update the driver (R525+). Reboot after updating. |
| `GPU self-test failed … cublas64_12.dll` | `.\.venv\Scripts\python -m pip install -r backend\requirements-gpu.txt`, then rerun the doctor. |
| `CUDA out of memory` | Close GPU-heavy apps (games), or use `base.en`. |
| Want to force CPU | `JARVIS_STT_DEVICE=cpu` in `.env` |

Notes for gaming laptops:
- CUDA works whatever the display mode (Optimus, Advanced Optimus or dGPU-only), and the NVIDIA Control Panel's per-app GPU setting doesn't affect it.
- On battery the GPU may be clocked down. Plug in for the speed-up the benchmark shows.
- Only Whisper uses the GPU. The wake-word detector (~2% of one CPU core) and Piper's voice run on the CPU, which is plenty for them.

## 6. Start JARVIS

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open
```

`-Open` waits for the backend, then opens JARVIS in its **own window** (Edge or Chrome in app mode, no tabs or address bar).
- The window has its own browser profile (`data\browser-profile`), separate from your normal browsing. It remembers the microphone permission you give it.
- It may play sound without a click first. That's what lets the opt-in auto-start (section 7) start listening by itself.
- It does **not** grant the microphone: the browser asks the first time, as usual.

Without `-Open`, open **<http://127.0.0.1:8765>** in Chrome or Edge yourself.
- Use exactly that address (or `http://localhost:8765`). Browsers only allow the microphone on secure origins, and these count.
- Keep the PowerShell window open (minimised is fine): it is the backend, and its log is useful when something goes wrong.

The header should show **LINK ESTABLISHED**, and Subsystems should show everything ONLINE. *AI reasoning core* reads NO API KEY until the key is set; restart after editing `.env`.

## 7. Turn on the microphone

1. Click the **mic button** (left of the message box), the **MIC** chip in the header, or press **Ctrl+Shift+M**.
2. The browser asks for microphone access the first time; choose **Allow**. If it was blocked earlier, click the padlock icon → *Site settings* → Microphone → Allow, then reload.
3. Windows must allow it too: *Settings → Privacy & security → Microphone* → *Microphone access* **On** and *Let desktop apps access your microphone* **On**.
4. While the mic is open you'll see a red **MIC LIVE** chip, a red mic button, a **LIVE** badge and the browser's own recording indicator. JARVIS never opens the mic on its own unless you turn on the opt-in in section 8.
5. To pick a specific microphone (e.g. your headset): **Voice → Settings → Microphone**.

**Activation mode** (Voice → Settings):
- **Wake word** (default): with the mic on, JARVIS waits for "Hey JARVIS". Until then audio is only scored on this computer for the phrase and dropped. Nothing is transcribed or sent anywhere.
- **Mic button**: Phase 2 behaviour. Everything you say while the mic is on is a request.

![Voice settings: activation and wake word](screenshots/phase3-settings.png)

### Start with Windows (optional, off by default)

There are two separate switches:

1. **Start JARVIS when you sign in.** This one is a script:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Enable     # -Disable to undo; no flag shows the state
   ```
   It puts one shortcut, `JARVIS.lnk`, in your Startup folder (`Win+R` → `shell:startup`). The shortcut runs `run.ps1 -Open` minimised. It doesn't use the registry, a service or a scheduled task.
2. **Open the microphone when JARVIS opens.** Voice → Settings → *Listen for the wake word as soon as JARVIS opens*.

With only switch 1, JARVIS starts after sign-in with the mic **off**. With both, it starts listening for "Hey JARVIS" with no click. The mic still shows as **MIC LIVE**, the browser shows its recording indicator, and the activity log records `microphone on`.

## 8. Test checklist

Work through these in order. Each step says what you should see. Watch the **Activity log** panel too: every step leaves a trace there.

### A. Claude, by text

1. Type `Give me a quick status report.` and press Enter.
   - **Expect:** the core goes to *Processing*, then *Responding*. The reply streams in word by word in the JARVIS persona.
   - Telemetry shows first-token time and token counts. The activity log shows `ai replied`.
2. Type `What's the time?`
   - **Expect:** the correct local time. JARVIS gets the clock with every turn.
3. Ask something long (`Explain how a jet engine works in detail.`) and press **Esc** or **Stop** mid-reply.
   - **Expect:** it stops at once, the partial reply is kept with "…", and the activity log shows `ai interrupted`.
4. Click **+ New**, chat, then switch back to the first session in the Sessions list.
   - **Expect:** the history is intact. Restart the backend: the sessions are still there.

### B. Voice with the mic button (manual mode)

1. Voice → Settings → Activation: **Mic button**. Turn the mic on.
2. Say: *"What's the capital of Australia?"*
   - **Expect:** *Hearing you* (mint), a live transcript in the chat, then the request is sent once you pause about 0.7 s.
   - The answer streams and is **spoken** in the British voice, and the waveform follows the voice.
3. While it's speaking a long answer (*"Tell me the history of the Roman Empire."*), start talking: *"Stop, what's two plus two?"*
   - **Expect:** it goes silent immediately and answers the new question. Activity log: `barge-in`.

### C. Wake word: "Hey JARVIS"

1. Voice → Settings → Activation: **Wake word**. Turn the mic on.
   - **Expect:** the core turns **amber** with *Say "Hey JARVIS"*, the Voice panel says *Waiting for "Hey JARVIS"*, and **MIC LIVE** stays red.
2. Talk normally for a while without saying the phrase.
   - **Expect:** nothing happens. No transcript and no request.
3. Say: *"Hey JARVIS, what's the weather usually like in London in May?"* in one breath.
   - **Expect:** a rising chime, a live transcript, then the request appears in the chat **without** "Hey JARVIS" and is answered aloud.
   - Activity log: `wake word – 'Hey JARVIS' heard (confidence 0.xx)`.
4. Say *"Hey JARVIS."*, pause, then *"Set a reminder to stretch."*
   - **Expect:** the chime after the phrase; the second sentence becomes the request.
5. **Follow-up:** within 6 seconds of the reply ending, ask *"And in October?"* without the wake word.
   - **Expect:** it is understood as a follow-up. After about 6 s of silence the core returns to amber.
6. **Near-miss:** say *"Hey Travis, what time is it?"* and *"A jar of this, please."*
   - **Expect:** no request is sent. If the detector fires on the near-miss, you hear a falling chime and the activity log shows `ignored a sound like 'Hey JARVIS': not confirmed by speech recognition`. The words themselves are never logged.
7. **Talk now:** click **Talk now** in the Voice panel (or press **Ctrl+Shift+J**) and ask something without the phrase.
8. **Interrupt by wake word:** while JARVIS is speaking a long answer, say *"Hey JARVIS"*.
   - **Expect:** it stops and listens. Activity log: `barge-in – … you said 'Hey JARVIS'`.

### D. JARVIS must not wake itself (use speakers, not headphones)

1. Ask by typing, with *Also speak replies to typed messages* enabled: `Please say the phrase "Hey JARVIS" three times.`
   - **Expect:** it speaks the phrase and does **not** wake or interrupt itself. While JARVIS's own voice is playing, the detector is stricter, and replies that contain the wake word suppress detection until a moment after playback ends.
2. If your speakers are loud and JARVIS interrupts itself on ordinary speech, turn off *Interrupt JARVIS by talking* in Voice settings. Then only the wake word or Stop interrupts. Lowering the volume or using a headset also helps.
3. For numbers instead of impressions, use **Voice → Test → Speaker test** (see [VALIDATION.md](VALIDATION.md), step 3).

### E. Settings and privacy

1. Change voice, speed, volume, sensitivity and follow-up, then reload the page.
   - **Expect:** everything persists (stored in SQLite). The activity log shows `voice settings updated`.
2. Turn off the mic.
   - **Expect:** *Mic off*, the browser indicator disappears, and the activity log shows `microphone off`.
3. `data\recordings\` should not exist (or be empty) unless you turned on *Keep recordings*.
4. Optional: *Listen for the wake word as soon as JARVIS opens*.
   - **Expect:** on reload the mic opens automatically, shown as MIC LIVE and logged. In the JARVIS window (`run.ps1 -Open`) it starts listening at once. In an ordinary browser tab it waits for one click (the browser's sound policy) and says so.

### F. Resilience

1. With the mic on, close the backend window, wait, then start it again.
   - **Expect:** the header shows the link lost and the mic *paused*. After the restart it reconnects and resumes listening by itself.
2. Unplug your USB or headset mic while listening.
   - **Expect:** a clear "microphone was disconnected" message, and the mic turns off.

### H. Memory (Phase 4)

1. Look at the header: **Memory off**.
   - Type *"Remember that I take my coffee black."* **Expect:** a normal reply and a chat-only note that memory is off. Nothing is saved.
2. Click **Memory off** (or `Ctrl+Shift+Y`). **Expect:** an explanation card. Press **Turn memory on**.
3. *"Remember that I take my coffee black."* **Expect:** *Saved to memory* with **Edit** and **Undo**.
4. *"How do I take my coffee?"* **Expect:** the answer uses it, and **Used 1 memory** appears under the reply. *"What's 17 times 23?"* shows no such line.
5. *"I love sailing at the weekend."* **Expect:** at most a *Remember this?* suggestion with Keep / Edit / Discard; it is not saved until you choose.
6. *"Forget how I take my coffee."* **Expect:** a card listing the memory. **Cancel** keeps it; **Forget 1** deletes it, with **Undo** for 10 s.
7. *"Remember my password is hunter2."* **Expect:** refused, nothing stored.
8. Start a new session (**+ New**). **Expect:** the previous one appears under Memory → **Summaries** within a minute.
9. Turn memory off in the panel. **Expect:** nothing is deleted, and the panel still shows, edits, exports and deletes.

Deletions are confirmed **only** with the card's button. Saying or typing "yes" in the chat never deletes anything.

### Full hardware validation

To validate the GPU, wake-word accuracy, false activations through speakers, latency, privacy, auto-start, and memory on this laptop, see **[VALIDATION.md](VALIDATION.md)**. It gives the exact PowerShell commands, the output to expect and a pass mark for each step, and uses the **Voice → Test** panel (live wake-word score, counts and timings). You send back its results template with `validation\doctor.txt`, `memory.txt` and `summaries.txt`.

### G. Automated tests (optional, for development)

```powershell
cd backend; ..\.venv\Scripts\python -m pytest -q; cd ..            # 430+ tests, no API key needed
cd frontend; npm run typecheck; cd ..
npm i -g playwright; npx playwright install chromium
node e2e\voice.e2e.cjs                                              # 13 real-browser voice scenarios
node e2e\memory.e2e.cjs                                             # 14 memory scenarios (UI, forget cards, button-only deletion)
```

## 9. Troubleshooting

| Symptom | What to do |
|---|---|
| Doctor: `NOT READY` | Fix each `[FAIL]` line from top to bottom. Each one names the command to run. |
| `DLL load failed` importing ctranslate2 or onnxruntime | Install the Visual C++ runtime (section 1), open a new PowerShell window, then try again. |
| `setup.ps1` can't create `.venv` / "Python was not found" | `python` is the Microsoft Store alias. Install Python with winget (section 1). Optionally turn the alias off: Settings → Apps → Advanced app settings → App execution aliases. |
| `npm` or `git` "is not recognized" | Open a new PowerShell window after installing; reinstall if it persists. |
| JARVIS window doesn't open with `-Open` | Edge/Chrome not found: open <http://127.0.0.1:8765> yourself. The backend log says which way it tried. |
| "Microphone access was blocked" | Browser site settings (padlock) and the Windows microphone privacy settings (section 7). |
| Mic chip red but nothing is heard | Select the right microphone in Voice settings. Check the Voice panel level meter moves when you talk. |
| Wake word rarely triggers | Raise **Sensitivity** (Voice settings), speak toward the mic, or use a headset. Check that the Recognition row isn't showing an error. |
| Wakes when you didn't call it | Lower **Sensitivity**. False wakes never send anything unless speech recognition also hears the phrase. |
| Cuts you off mid-sentence | Raise **End-of-speech pause**. |
| JARVIS talks over itself / self-interrupts | Headset, lower volume, or turn off *Interrupt JARVIS by talking*. |
| `NO MODEL` in Subsystems | `.\.venv\Scripts\python scripts\download_models.py` |
| `NO API KEY` | Section 3, then restart `run.ps1`. |
| GPU not used | Section 5 table. The reason is shown in Voice settings under the models line. |
| Page loads but says *link lost* | The backend window was closed or crashed. Check its log, then run `run.ps1` again. |

**If you need help:**
- Run `.\.venv\Scripts\python scripts\doctor.py --live > doctor.txt` and share `doctor.txt`. It never prints the key.
- Also share the last lines of the backend window and any red errors from the browser console (F12).
