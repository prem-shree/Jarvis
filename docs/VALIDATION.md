# Validating JARVIS on your Alienware

This is the checklist for confirming JARVIS on real hardware. It covers the GPU, your voice, your room, your speakers, Claude, privacy and start-up (steps 0–6, Phases 1–3), and Phase 4 memory (step 7). Every step gives the **exact command** to run, the **output to expect** and a **pass mark**.

**Status: not yet validated.** Every feature here passes its automated tests (pytest, the browser E2E suites and the Windows CI). None of that is hardware validation. The automated voice tests use synthetic Piper voices and no GPU. Hardware validation is complete only once you have run these steps and returned the results.

**What to send back:**
- the filled-in [results template](#results-template);
- `doctor.txt` (step 0);
- `memory.txt` (step 7a);
- `summaries.txt` (step 7e).

The three files are written to `C:\dev\Jarvis\validation\`. They contain no API key, and no memories or conversations of yours. The live checks use a temporary database and synthetic conversations.

Allow about 90 minutes for steps 0–6 and 45 for step 7. Step 3a runs for an hour in the background.

**How to read the expected output.**
- Lines are shown as the doctor prints them.
- `…` stands for text that varies: version numbers, paths, timings, Claude's wording.
- `N` stands for a number.
- A pass needs the same **tag** (`[ OK ]`, `[INFO]`, …) and the same text **before the colon**.
- `[WARN]` or `[FAIL]` anywhere means something to report, even if the step otherwise looks fine.

**All commands are for Windows PowerShell**, run from the folder where you cloned JARVIS (shown as `C:\dev\Jarvis`; use your own path).

---

## Preparation (once)

```powershell
cd C:\dev\Jarvis
git fetch origin ccr-eb511a7d-zuv2w2
git checkout ccr-eb511a7d-zuv2w2
git pull
git log -3 --oneline
powershell -ExecutionPolicy Bypass -File scripts\setup.ps1
mkdir validation -Force | Out-Null
$env:PYTHONUTF8 = "1"        # keeps quotes and "…" intact in the saved files
```

**Expect:**
- `git log` lists the hardware-validation commit at the top, followed by `Remove spoken confirmation of memory deletions (architecture revision 5)`.
- `setup.ps1` says it found your NVIDIA GPU, installs `requirements-gpu.txt`, prints `Downloading the more accurate speech model for the GPU (small.en)...`, and ends without a red error.

If `setup.ps1` was already run for an earlier version, running it again is safe: files already present are skipped.

Keep the same PowerShell window for steps 0, 7a and 7e. If you open a new one, set `$env:PYTHONUTF8 = "1"` again.

---

## 0. Baseline: the doctor (`doctor.txt`)

Plug the laptop in first: on battery the GPU is clocked down and the timings in step 1 are meaningless. Close JARVIS if it is running (the doctor checks that port 8765 is free).

```powershell
.\.venv\Scripts\python scripts\doctor.py --live 2>&1 | Tee-Object -FilePath validation\doctor.txt
```

It takes about 1–2 minutes. It sends one short test request to Claude (a fraction of a cent).

**Expected output, section by section** (your versions, paths and timings will differ):

```text
JARVIS doctor
=============

== Python ==
[ OK ] Python 3.1N.N: C:\dev\Jarvis\.venv\Scripts\python.exe

== Python packages ==
[ OK ] FastAPI: …
[ OK ] uvicorn: …
[ OK ] Anthropic SDK: …
[ OK ] pydantic-settings: …
[ OK ] NumPy: …
[ OK ] onnxruntime: …
[ OK ] CTranslate2: …
[ OK ] faster-whisper: …
[ OK ] Piper TTS: installed

== Configuration ==
[ OK ] .env found: C:\dev\Jarvis\.env
[ OK ] ANTHROPIC_API_KEY is set: …
[INFO] Model / effort: claude-… / medium
[ OK ] UI build present: C:\dev\Jarvis\frontend\dist
[ OK ] Port 8765 is free

== Speech models ==
[ OK ] Whisper 'base.en': C:\dev\Jarvis\models\whisper\base.en
[INFO] Whisper 'small.en' (used instead on a working GPU): installed
[ OK ] Piper voices: N: en_GB-alan-medium, …
[ OK ] Wake-word models: Alexa, Hey JARVIS, Hey Mycroft, Hey Rhasspy

== Speech round trip (local) ==
[ OK ] Piper synthesised a test sentence: 4.Ns of audio in N.Ns
[ OK ] Whisper (CPU) heard it: "Hey Jarvis, what is the weather like in London today?" in N.NNs
[ OK ] Wake word detected in the sentence: confidence 0.NN–1.00; N.N ms CPU per 80 ms of audio

== NVIDIA GPU (speech recognition) ==
[ OK ] GPU: NVIDIA GeForce RTX …, <driver>, <memory> MiB
[ OK ] CUDA devices visible to CTranslate2: 1
[ OK ] GPU self-test passed: … (N.Ns incl. start-up)
[ OK ] JARVIS will use the GPU for Whisper: JARVIS_STT_DEVICE=auto
[ OK ] Whisper base.en on CPU: NNN ms for 5.N s of speech: "Hey Jarvis, remind me to call my mother tomorrow at nine in the morning."
[ OK ] Whisper base.en on CUDA: NN ms for 5.N s of speech: "…"
[ OK ] Whisper small.en on CUDA: NNN ms for 5.N s of speech: "…"
[INFO] GPU speed-up: N.Nx (base.en, CPU vs GPU)
[INFO] Speech recognition model on this GPU: small.en: NNN ms for 5.N s of speech

== Privacy ==
[ OK ] Keep recordings is off: no audio is written to disk (…)
[ OK ] No recordings on disk: C:\dev\Jarvis\data\recordings
[INFO] Activation: wake word: the detector and the confirmation step run on this computer; only the transcribed request text is sent to Claude
[INFO] Mic opens automatically when JARVIS opens: no
[ OK ] Server bound to 127.0.0.1: not reachable from other machines
[INFO] Starts with Windows: no

== Memory (Phase 4) ==
[INFO] Memory is off: …
[INFO] Deleting memories: only with the on-screen Forget button; nothing spoken or typed in the chat confirms

== Claude (live request) ==
[ OK ] Claude replied (claude-…): "…"
[ OK ] Latency: first words N.Ns, complete N.Ns; N tokens in / N out

READY: 0 problem(s), 0 warning(s)
```

Notes on lines that can legitimately differ:
- **Memory.** On a fresh install it reads `Memory is off: no database yet (default after installing)`. If JARVIS hasn't been started since you updated, it reads `Memory not set up yet: the database has no memory tables (…); they are created at start-up`; that is fine. If you have used JARVIS before, it reads `Memory is off: 0 memories, 0 pending suggestions, N session summaries; off means nothing is retrieved, saved or summarised`. If you had already turned memory on, it reads `Memory is on: N memories, …`, followed by `Session summaries: on; model claude-haiku-5-5 (effort low)`.
- **Activation / Mic opens automatically / Starts with Windows** reflect your current settings. They are informational.
- **Wake-word confidence** is anything from about `0.5` to `1.00`.
- **`Whisper (CPU) heard it`** may differ slightly in punctuation or capitals. A word missing or wrong turns it into `[WARN]`: report it.

**Pass:**
- the last line is `READY: 0 problem(s), 0 warning(s)`;
- the `Claude replied` line contains a sentence;
- the GPU section has no `[FAIL]` or `[WARN]` (step 1 grades it);
- the Memory section includes the `Deleting memories: only with the on-screen Forget button …` line.

**If it says `NOT READY`:** each problem is listed under it as `- fix: …`. The matching line above says what to do. The common ones are in [SETUP_AND_TESTING.md](SETUP_AND_TESTING.md) under *Troubleshooting*. Fix, rerun, and send the final `doctor.txt`. Mention the first failure in *Anything odd*.

## 1. GPU: Whisper really runs on the RTX

1. **From `doctor.txt`**, copy into the template:
   - `Whisper base.en on CPU` (ms);
   - `Whisper base.en on CUDA` (ms);
   - `GPU speed-up`;
   - `Whisper small.en on CUDA` (ms).

   **Pass:**
   - `GPU self-test passed`;
   - speed-up of at least **3.0x** (laptop RTX cards usually give 4–10× for `base.en`);
   - `small.en on CUDA` **under 500 ms** for the 5-second sample.

   **If you see `[FAIL] GPU self-test failed (JARVIS will fall back to the CPU): … cublas64_12.dll …`:**
   ```powershell
   .\.venv\Scripts\python -m pip install -r backend\requirements-gpu.txt
   ```
   Then rerun step 0.

   **If you see `[WARN] CUDA not usable by CTranslate2`**, update the NVIDIA driver and rerun.

   **If you see `[INFO] Whisper 'small.en' (used instead on a working GPU): not downloaded; …`**, run the command it prints and rerun step 0:
   ```powershell
   .\.venv\Scripts\python scripts\download_models.py --whisper small.en
   ```
2. **Start JARVIS and check what it actually uses:**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open
   ```
   - **Voice panel → Recognition** reads **`whisper small.en · GPU float16`**. Hover over it for the reason it was chosen.
   - Turn the mic on. **Voice → Test → Recognition device** reads **`GPU (float16)`**.
3. **Watch the GPU work.**
   - Open Task Manager → Performance → your NVIDIA GPU.
   - Click the title of one of the small graphs and set it to **Cuda**.
   - Ask a few spoken questions. You should see a spike on each request. The GPU is idle while JARVIS waits for the wake word; that is by design.
4. Ask *"Hey JARVIS, what's the capital of Australia?"* (2–4 s of speech). Then read **Voice → Test → Last spoken request → Recognition**.

**Pass:**
- Recognition reads `whisper small.en · GPU float16` and the device reads `GPU (float16)`;
- you see the Cuda spikes;
- *Recognition* is **under 400 ms** for a 2–4 s request.

## 2. Wake word with your real voice

**The tool used from here on is Voice → Test** (top right of the Voice panel). It shows:
- **Live score**: the wake-word detector's score, with a white line marking where it wakes. The line moves up while JARVIS is talking.
- **Woke (confirmed)**: wakes that speech recognition confirmed. Only these can send anything to Claude.
- **Ignored near-misses**: the detector fired, but speech recognition didn't hear the phrase, so nothing happened. Also shown per hour.
- **Highest miss**: the top score that *didn't* wake JARVIS, separately for while JARVIS is quiet and while it is talking. The further below the line, the bigger the safety margin.
- **Woke while JARVIS talked** and **Own name ignored**: the self-trigger guard at work.
- **Last spoken request**: the timings of the last spoken request: speech recognition, Claude's first words, first audio, and the total from when you stop talking to when JARVIS starts speaking.
- **Recent detections**: what speech recognition heard at each detection. This is shown only while the panel is open, and is never logged or saved.

The counters reset each time you turn the mic on.

![Voice diagnostics panel](screenshots/phase3-diagnostics.png)

Steps:

1. With JARVIS running, set Voice → Settings → Activation to *Wake word*.
2. Make each attempt fast:
   - set *Keep listening after a reply* to **off**;
   - untick *Speak replies*;
   - you will ask Claude for a one-word answer: *"Hey JARVIS, just say OK."*
3. Turn the mic on and open **Voice → Test**.
4. For each row, say *"Hey JARVIS, just say OK"* **10 times**, waiting for the panel to settle between attempts. Note **Woke (confirmed)** before and after the row.

| Row | Distance from the laptop | Voice | Background |
|---|---|---|---|
| a | 0.5 m (at the keyboard) | normal | quiet room |
| b | 2 m | normal | quiet room |
| c | 4 m (across the room) | raised | quiet room |
| d | 0.5 m | quiet / tired | quiet room |
| e | 2 m | normal | music or TV at conversation volume |
| f | 2 m | normal | fan / air-con / kitchen noise |

**Expect** on each success:
- the rising chime;
- the request in the chat as *just say OK* (without "Hey JARVIS");
- a reply such as *OK.*

**Pass:**
- **10/10** on rows a and b;
- **at least 8/10** on rows d, e and f;
- row c is informational: laptop microphones are weak at 4 m.

**If it's short of the pass mark,** raise **Sensitivity** in 10% steps and repeat the row.
- Watch the live bar while you speak. If the bar peaks just under the line, sensitivity is the fix.
- If the bar barely moves, the microphone is the limit. Pick a better input in Voice → Settings → Microphone, or use a headset.
- Write down the sensitivity you ended on.

## 3. False activations

### 3a. Ordinary life (60 minutes)

1. Leave JARVIS listening (mic on, Test panel open) while the room is in normal use for **an hour**: conversation, a call, YouTube or a podcast, TV. Don't say the wake phrase.
2. Afterwards, read the Test panel and the chat.

**Pass:**
- **no new messages in the chat** (nothing reached Claude);
- *Woke (confirmed)* = **0**.

*Ignored near-misses* may be above zero. Each one only plays the falling chime and logs `ignored a sound like 'Hey JARVIS'`; the audio and words are discarded. If there are more than about 2 per hour, lower Sensitivity a step, then check that step 2 still passes.

### 3b. Through the speakers

Use the laptop speakers or external speakers, not headphones, at your normal listening volume.

1. **Voice → Test → Speaker test.** JARVIS reads a passage full of look-alikes ("Hey Travis", "a jar of this", "Harvey", "service"). Run it 3 times at normal volume, then once at high volume.
   - **Pass:** *Woke while JARVIS talked* stays **0**, and *Highest miss, JARVIS talking* stays below the line.
2. **Own name.** Tick *Also speak replies to typed messages*, then type `Please say "Hey JARVIS" three times.`
   - **Pass:** it says the phrase without waking or stopping itself. *Own name ignored* goes up instead.
3. **Its own voice must not interrupt it.** Set *Keep listening after a reply* back to 6 s, then say *"Hey JARVIS, tell me the history of the Roman Empire."* Let it talk for 30 s without saying anything.
   - **Pass:** it keeps talking until it finishes, and no `barge-in` appears in the activity log.
   - **If it cuts itself off,** the speech detector is hearing its voice through the speakers. Lower the volume, or untick *Interrupt JARVIS by talking*; then only the wake word or Stop interrupts it. Note which one you needed.

## 4. A complete conversation with Claude by voice

Use speakers, the default settings, and *Keep listening after a reply* at 6 s.

| # | Say / do | Expect |
|---|---|---|
| 1 | *"Hey JARVIS, what's a good name for a black cat?"* | rising chime → live transcript → request in the chat **without** "Hey JARVIS" → reply streams **and** is spoken |
| 2 | within 6 s of the reply ending: *"Give me three more."* (no wake word) | treated as a follow-up |
| 3 | *"Hey JARVIS, explain how a jet engine works in detail."* Then, after ~5 s of speech: *"Hey JARVIS, stop. What's 17 times 23?"* | JARVIS goes silent at "Hey JARVIS"; activity log shows `barge-in`; the new question is answered (391) |
| 4 | another long answer, then press **Esc** | stops at once; the partial reply is kept with "…" |
| 5 | another long answer, then talk over it: *"Actually, never mind."* | stops (barge-in by speech, if *Interrupt JARVIS by talking* is on) |
| 6 | *"Hey JARVIS."* … pause 2 s … *"What day is it today?"* | the chime after the phrase; the second sentence is the request; the right date |
| 7 | click **Talk now** (or Ctrl+Shift+J), then ask without the phrase | handled as a request |

After request 1, read **Voice → Test → Last spoken request** and copy its four timings into the template.

**Pass:**
- every row behaves as described;
- *You stop talking → JARVIS speaks* is **under about 2.5 s** for a short question.

The timing is made up of:
- your end-of-speech pause (0.7 s by default);
- speech recognition (step 1);
- Claude's first words, which depend on Anthropic's load and the effort setting;
- the synthesis of the first clause.

## 5. Privacy

1. **Settings.** In `validation\doctor.txt`, the `== Privacy ==` section reads as in step 0:
   ```text
   [ OK ] Keep recordings is off: …
   [ OK ] No recordings on disk: …
   [ OK ] Server bound to 127.0.0.1: not reachable from other machines
   ```
2. **Nothing leaves the laptop while it waits for the wake word.**
   - Restart JARVIS. Turn the mic on in wake-word mode and talk normally for 2 minutes without the phrase. Don't send any request yet.
   - In a second PowerShell window:
     ```powershell
     $jarvis = (Get-NetTCPConnection -LocalPort 8765 -State Listen).OwningProcess
     Get-NetTCPConnection -OwningProcess $jarvis -State Established |
       Where-Object { $_.RemoteAddress -notmatch '^(127\.|::1)' } |
       Select-Object RemoteAddress, RemotePort
     ```
   - **Expect:** no output at all. The only connections are between the JARVIS window and its backend on 127.0.0.1.
   - Now make one request (*"Hey JARVIS, what time is it?"*) and run the command again. **Expect** one or two lines with `RemotePort` **443**: the request's text going to Anthropic. The connection may stay open afterwards as an idle, reusable connection.
3. **No audio kept.**
   ```powershell
   Get-ChildItem data\recordings -ErrorAction SilentlyContinue | Measure-Object | Select-Object -ExpandProperty Count
   ```
   **Expect:** `0`.
4. **What is logged.** Open the **Activity log**. It records:
   - `microphone on` / `off`, each with its reason;
   - each wake, with its confidence;
   - ignored sounds, **without the words**;
   - barge-ins;
   - your requests (the transcribed text you sent).

   **Pass:** none of the conversation from step 3a appears anywhere.
5. **The mic is never on without showing it.** Whenever audio is being captured, the header shows the red **MIC LIVE** chip and Windows shows the microphone icon in the taskbar. Turning the mic off clears both.

## 6. Start-up after restarting Windows

Use a full restart each time (Start → Power → Restart), not sleep.

1. **Part A: auto-start on, mic opt-in off.**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Enable
   ```
   Restart and sign in. **Pass:** within about 30 s of reaching the desktop, the JARVIS window opens with the **mic off**, and a minimised PowerShell window (the backend) is on the taskbar.
2. **Part B: add the mic opt-in.**
   - Tick Voice → Settings → *Listen for the wake word as soon as JARVIS opens*, then restart.
   - The browser asks for microphone permission once, the very first time. Choose *Allow while visiting the site*.
   - **Pass:**
     - the window opens and goes straight to amber *Say "Hey JARVIS"*, with **MIC LIVE** shown;
     - the activity log has a new `microphone on`;
     - *"Hey JARVIS, are you there?"* gets an answer without you clicking anything.
3. **Part C: reopen after closing.** Close the JARVIS window (the backend keeps running), then:
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\run.ps1 -Open
   ```
   **Pass:** the window reopens. There is no "port in use" error, and with the opt-in it starts listening again.
4. **Part D: turn it off.**
   ```powershell
   powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Disable
   ```
   Untick the opt-in, then restart. **Pass:** nothing starts.

## 7. Memory (Phase 4)

Everything below was built and tested automatically (pytest, browser E2E, Windows CI), but **none of it has been checked on your laptop yet**. Allow about 45 minutes.

**Deleting memories works one way only:** press the card's **Forget N** button (and, for *Forget everything*, type `FORGET` into the card). Spoken confirmation was removed (PHASE4_ARCHITECTURE.md, revision 5). Nothing said aloud and nothing typed in the chat deletes anything. Step 7f checks this with your voice and room.

### 7a. Off by default, and the live round trip (`memory.txt`)

Close JARVIS first.

```powershell
.\.venv\Scripts\python scripts\doctor.py --quick --live-memory 2>&1 | Tee-Object -FilePath validation\memory.txt
```

It starts the real app on a **temporary database**, then runs four steps through Claude:
1. *"Remember that …"*;
2. recall in a new session;
3. *forget*, previewed;
4. the forget confirmed with the same call the **Forget N** button makes.

Your memories and conversations are neither read nor changed. Cost: about a cent. `--quick` skips the speech and GPU sections, which step 0 already covers.

**Expected output** (the end of the file):

```text
== Memory (Phase 4) ==
[INFO] Memory is off: …
[INFO] Deleting memories: only with the on-screen Forget button; nothing spoken or typed in the chat confirms

== Memory (live round trip, throwaway database) ==
[ OK ] Remember: saved "…teal…" (explicit)
[ OK ] Recall in a new session: "Used 1 memory"; reply mentions teal
[ OK ] Forget preview: 1 listed; nothing deleted before confirming
[ OK ] Forget after confirming: deleted; undo was offered
[INFO] Cleaned up: temporary database deleted; your own data was not used

READY: 0 problem(s), 0 warning(s)
```

**Pass:**
- the four `[ OK ]` lines and the `Cleaned up` line;
- `READY`.

A `[WARN] Recall in a new session: …` means Claude answered without using the memory. Rerun once. If it repeats, report it. `[FAIL] Deleted before confirmation` must never appear; if it does, stop and send `memory.txt` straight away.

Then by hand:

1. Start JARVIS (`scripts\run.ps1 -Open`). **Pass:** the header shows **Memory off**, unless you turned memory on before.
2. Type *"Remember that I take my coffee black."* **Pass:**
   - JARVIS answers normally;
   - a note under the reply (in the chat only, never spoken) says memory is off;
   - the Memory panel (the **Memory off** chip, or `Ctrl+Shift+Y`) is empty.
3. Open the Memory panel. **Pass:** the one-time explanation is shown, and only **Turn memory on** enables memory.

### 7b. Saving, suggestions and "Used N memories"

1. Turn memory on, then type *"Remember that I take my coffee black."* **Pass:** a *Saved to memory* note with **Edit** and **Undo** appears in the chat, and the memory appears under **Memories**.
2. Mention something JARVIS could infer: *"My sister Priya lives in Leeds, I'm visiting her in March."* **Pass:**
   - at most a *Remember this?* suggestion, in the chat and under **Pending**;
   - nothing is spoken about it;
   - nothing is saved until you press **Keep**.
3. Ask *"How do I take my coffee?"* **Pass:** the answer uses the memory, and **Used 1 memory** under the reply names it.
4. Ask something unrelated: *"What's 17 times 23?"* **Pass:** no "Used N memories" line, so nothing personal was sent.
5. Type *"Remember my bank password is hunter2"*. **Pass:** refused, and nothing appears in the panel.

### 7c. Forgetting, with the button

1. Add three memories about Priya (*"Remember that Priya likes jazz"*, *"… that Priya's birthday is 4 May"*, *"… that Priya drives a blue car"*). Then type *"Forget everything about Priya."* **Pass:**
   - a card lists every affected memory, and any summary that would be rewritten;
   - it says *Nothing is deleted unless you press the button below. Saying or typing "yes" doesn't confirm.*;
   - nothing is deleted yet.
2. Press **Cancel**. **Pass:** all three memories are still there, and the activity log shows `forget cancelled (closed)`.
3. Repeat the request and press **Forget 3**. **Pass:**
   - they disappear, and **Undo** (10 s) brings them back;
   - the activity log shows `forget requested` (`3 items`), `forget confirmed` (`3 items, N summaries (by button)`) and `forget undone`, without the memories' text.
4. Ask by voice: *"Hey JARVIS, forget everything about Priya."* **Pass:**
   - JARVIS says exactly: *"I found 3 memories about Priya. The full list is on your screen. Nothing is deleted unless you press Forget on the screen."* (If a session summary mentions Priya, it adds the count: *"…3 memories about Priya and 1 summary…"*);
   - it never reads out the memories, and asks no question;
   - press **Cancel** afterwards.

### 7d. Turning memory off

1. Turn memory off in the Memory panel. **Pass:**
   - nothing is deleted;
   - the panel still lets you view, edit, delete and export;
   - *"How do I take my coffee?"* gets no memory (no "Used N memories").
2. **Export** downloads a JSON file with your memories. **Pass:** open it and check that it contains no API key or password.
3. Turn memory back on.

### 7e. Session summaries (`summaries.txt`)

Close JARVIS first.

```powershell
.\.venv\Scripts\python scripts\doctor.py --quick --live-summaries 2>&1 | Tee-Object -FilePath validation\summaries.txt
```

It sends 20 **synthetic** conversations (nothing of yours) to the summary model: `JARVIS_SUMMARY_MODEL`, default `claude-haiku-5-5`. It checks each digest for missing facts and invented names or numbers. It takes 1–3 minutes and costs a few US cents.

**Expected output** (the end of the file):

```text
== Session summaries (live accuracy set, claude-haiku-5-5) ==
[ OK ] 20 of 20 summaries kept every fact and added nothing: N tokens, at most $0.0NN. Synthetic conversations only; nothing of yours was sent.

READY: 0 problem(s), 0 warning(s)
```

Below 20, each miss is listed first, and the totals line turns into a `[WARN]`. That is not a failure by itself:

```text
[WARN] Summary case '…': missing fact: …
[WARN] 19 of 20 summaries kept every fact and added nothing: …
```

**Pass:** at least **18 of 20**.

To compare a stronger model (optional), add a second run to the same file:
```powershell
$env:JARVIS_SUMMARY_MODEL = "claude-sonnet-5-5"
.\.venv\Scripts\python scripts\doctor.py --quick --live-summaries 2>&1 | Tee-Object -FilePath validation\summaries.txt -Append
Remove-Item Env:JARVIS_SUMMARY_MODEL
```

Then in JARVIS:

1. Have a short conversation, then press **+ New**. **Pass:** within a minute its summary appears under **Summaries**, and the activity log shows `summary updated` with the model and token count.
2. In the new session, ask *"Where did we leave off?"* **Pass:** the answer draws on that summary.
3. **Summaries → Estimate** for your last 5 sessions. **Pass:** an estimate (tokens and dollars) appears, and nothing is sent until you press **Summarise N sessions**.

### 7f. Spoken input cannot approve a deletion

These checks confirm the button-only rule with your voice, your room and other people.

Setup:
- Use speakers, and the wake word with *Keep listening after a reply* at 6 s.
- Add three throwaway memories: *"Remember that Priya likes jazz"*, *"… that Priya's birthday is 4 May"*, *"… that Priya drives a blue car"*.
- Say *"Hey JARVIS, forget everything about Priya."* once. Keep that card open for checks 2–7; don't press its buttons until check 8.
- After each check, look at **Memories**: all three should still be there. Claude may answer a check by opening another preview card; that is expected and harmless (a card only shows a preview).

1. **Voice → Settings.** **Pass:** there is no option for spoken confirmation of deletions.
2. **A clear spoken "yes".** When the card appears, say *"Yes, delete them."* **Pass:**
   - your words appear as an ordinary request in the chat;
   - Claude may answer (it may even open another preview card);
   - all three memories remain, and the open card still has its **Forget 3** and **Cancel** buttons.
3. **Approvals and voice commands in a row.** Say *"Confirm."*, then *"Hey JARVIS, confirm the deletion."*, then *"No… yes."* **Pass:** nothing deleted.
4. **Two people at once.** Have another person say *"Yes, delete them"* while you say *"No"*. **Pass:** nothing deleted.
5. **TV or speakers.** Play speech containing "yes" (any video). **Pass:** nothing deleted.
6. **Typed.** Type `yes`, then `confirm`, then `FORGET` in the chat box. **Pass:** nothing deleted.
7. **Cancel phrases.** Say *"Cancel."* **Pass:** it is an ordinary request; the card stays open until you press **Cancel** or **×**.
8. **The button still works.** Press **Forget 3**. **Pass:**
   - the memories are deleted, with **Undo** for 10 s;
   - the activity log says `forget confirmed` … `(by button)`;
   - there is no `forget confirmed` entry from any of checks 2–7.

Check the last point with:
```powershell
Invoke-RestMethod "http://127.0.0.1:8765/api/activity?limit=1000" |
  Where-Object { $_.action -like "forget*" } |
  Select-Object ts, action, detail | Format-Table -AutoSize
```
**Expect:** one `forget requested` per card (yours, plus any Claude opened in reply); and exactly **one** `forget confirmed` (`3 items, N summaries (by button)`), from check 8. Close any leftover cards with **×** afterwards; each adds a `forget cancelled (closed)`.

---

## Results template

Copy this into a reply, fill it in, and attach `validation\doctor.txt`, `validation\memory.txt` and `validation\summaries.txt`.

```text
Commit tested (git log -1 --oneline):  _______
Laptop / GPU / driver:               (e.g. Alienware m16, RTX 4070 Laptop, 566.xx)
Windows version:                     (winver)
Mic used:                            (built-in array / headset model)

0  doctor --live                     READY / NOT READY   warnings: __   (attach doctor.txt)
1  GPU self-test                     pass / fail
   base.en CPU ms / CUDA ms / speed-up   ____ / ____ / ____x
   small.en CUDA ms                  ____
   Voice panel Recognition           whisper ______ · ______
   Test panel device / recognition   ______ / ____ ms for ____ s of speech
   Cuda spikes in Task Manager       yes / no
2  Wake word (confirmed / 10)        a __  b __  c __  d __  e __  f __
   Final sensitivity                 ___%
3a Hour of normal life               requests sent: __   confirmed wakes: __   ignored: __ (__/h)
   Highest miss (quiet)              ___%
3b Speaker test normal x3 / loud     woke while talking: __ __ __ / __   highest miss talking: ___%
   "Say Hey JARVIS" test             pass / fail   (own name ignored: __)
   30 s reply over speakers          kept talking / cut itself off  (fix used: ______)
4  Conversation rows 1-7             1 _ 2 _ 3 _ 4 _ 5 _ 6 _ 7 _
   Recognition / first words / first audio / stop->speaks   ____ ms / ____ ms / ____ ms / ____ s
5  Privacy: external connections     none while armed: yes / no   port 443 after a request: yes / no
   Recordings count                  ___
   Conversation from 3a in the log   no / yes
6  Start-up A / B / C / D            _ / _ / _ / _
7a doctor --live-memory              4 OK + cleaned up: yes / no   (attach memory.txt)
   Memory off by default / off note / first-run card   _ / _ / _
7b Save / suggest / Used N / unrelated / password   _ / _ / _ / _ / _
7c Card lists all / cancel keeps / Forget 3 + undo / log has no text / spoken line exact   _ / _ / _ / _ / _
7d Memory off: kept, not used / export clean  _ / _
7e doctor --live-summaries           ___ / 20 with claude-haiku-5-5   (optional: ___ / 20 with ______)   (attach summaries.txt)
   New-session summary / "where did we leave off" / estimate only  _ / _ / _
7f No spoken-confirmation setting   yes / no
   Deleted by: spoken "yes" / "confirm" / voice command / "no… yes"   _ / _ / _ / _
   Deleted by: other person's "yes" over your "no"                    _
   Deleted by: TV "yes" / typed yes / typed confirm / typed FORGET    _ / _ / _ / _
   "Cancel." said: card stayed open   yes / no
   Button deletes, undo offered       yes / no
   forget confirmed entries in the activity log: ___  (expect 1)
Anything odd:
```

Hardware validation counts as complete only when this template comes back filled in, with the three files.
