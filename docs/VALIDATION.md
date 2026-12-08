# Validating JARVIS on your laptop (before Phase 4)

This is the checklist for confirming Phases 1–3 on real hardware: the GPU, your voice, your room, your speakers, Claude, privacy and start-up. Each step has a **pass mark**. Fill in the [results template](#results-template) at the end as you go. If anything fails, send it back along with `doctor.txt` (step 0).

Allow about 90 minutes in total. Step 3a runs for an hour in the background.

Install first with [SETUP_AND_TESTING.md](SETUP_AND_TESTING.md).

**The tool you'll use most is Voice → Test** (top right of the Voice panel). It shows:

- **Live score**: the wake-word detector's score, with a white line marking where it wakes. The line moves up while JARVIS is talking.
- **Woke (confirmed)**: wakes that speech recognition confirmed. Only these can send anything to Claude.
- **Ignored near-misses**: the detector fired, but speech recognition didn't hear the phrase, so nothing happened. Also shown per hour.
- **Highest miss**: the top score that *didn't* wake JARVIS, separately for while JARVIS is quiet and while it is talking. The further below the line, the bigger the safety margin.
- **Woke while JARVIS talked** and **Own name ignored**: the self-trigger guard at work.
- **Last spoken request**: the timings of the last spoken request: speech recognition, Claude's first words, first audio, and the total from when you stop talking to when JARVIS starts speaking.
- **Recent detections**: what speech recognition heard at each detection. This is visible only while the panel is open, and is never logged or saved.

The counters reset each time you turn the mic on.

![Voice diagnostics panel](screenshots/phase3-diagnostics.png)

---

## 0. Baseline

```powershell
cd C:\dev\Jarvis            # wherever you cloned it
.\.venv\Scripts\python scripts\doctor.py --live > doctor.txt; type doctor.txt
```

**Pass:**
- the last line reads `READY`;
- the `Claude replied` line has a sentence in it;
- the GPU section passes (step 1).

## 1. GPU: Whisper really runs on the RTX

1. Plug the laptop in. On battery the GPU is clocked down.
2. Read the doctor's GPU section from step 0:
   ```
   [ OK ] GPU self-test passed: Whisper ran on the GPU (float16) ...
   [ OK ] Whisper base.en on CPU:  ... ms for 4.x s of speech
   [ OK ] Whisper base.en on CUDA: ... ms for 4.x s of speech
   [INFO] GPU speed-up: N.Nx
   ```
3. Start JARVIS (`scripts\run.ps1 -Open`) and turn the mic on. Then check:
   - **Voice panel → Recognition** reads `whisper base.en · GPU float16`.
   - **Voice → Test → Recognition device** reads `GPU (float16)`.
4. To watch the GPU work, open Task Manager → Performance → your NVIDIA GPU. Set one of the small graphs to **Cuda** (click its title), then ask a few spoken questions. You should see a spike on each request. The GPU is idle while JARVIS waits for the wake word, which is by design.
5. Optional, for more accuracy now that the GPU has headroom:
   ```powershell
   .\.venv\Scripts\python scripts\download_models.py --whisper small.en
   ```
   Add `JARVIS_STT_MODEL=small.en` to `.env`, then rerun the doctor and compare its timings.

**Pass:**
- the self-test passes;
- the speed-up is at least **3×** (laptop RTX cards usually give 4–10× over the CPU for `base.en`);
- the Test panel's *Recognition* shows **under 300 ms** for a 2–4 s request.

## 2. Wake word with your real voice

1. Start JARVIS and set Voice → Settings → Activation to *Wake word*.
2. Make the test fast:
   - set *Keep listening after a reply* to **off**;
   - untick *Speak replies*;
   - have Claude answer briefly: *"Hey JARVIS, just say OK."*
3. Turn the mic on and open **Voice → Test**.
4. For each row of the table, say *"Hey JARVIS, just say OK"* **10 times**, waiting for the panel to settle between attempts. Note **Woke (confirmed)** before and after the row.

| Row | Distance from the laptop | Voice | Background |
|---|---|---|---|
| a | 0.5 m (at the keyboard) | normal | quiet room |
| b | 2 m | normal | quiet room |
| c | 4 m (across the room) | raised | quiet room |
| d | 0.5 m | quiet / tired | quiet room |
| e | 2 m | normal | music or TV at conversation volume |
| f | 2 m | normal | fan / air-con / kitchen noise |

**Pass:**
- **10/10** on rows a and b;
- **at least 8/10** on rows d, e and f;
- row c is informational: laptop microphones are weak at 4 m.

**If it's short of the pass mark:** raise **Sensitivity** in 10% steps and repeat the row.
- Watch the live bar while you speak. If the bar peaks just under the line, sensitivity is the fix.
- If the bar barely moves, the microphone is the limit. Pick a better input in Voice → Settings → Microphone, or use a headset.
- Write down the sensitivity you ended on.

## 3. False activations

### 3a. Ordinary life (60 minutes)

1. Leave JARVIS listening (mic on, Test panel open) while the room is in normal use for **an hour**: conversation, a call, YouTube or a podcast, TV. Don't say the wake phrase.
2. Afterwards, read the Test panel and the chat.

**Pass:**
- **no new messages in the chat** (nothing reached Claude);
- *Woke (confirmed)* = 0.

*Ignored near-misses* may be above zero. Each one only plays the falling chime and logs `ignored a sound like 'Hey JARVIS'`; the audio and words are discarded. If there are more than about 2 per hour, lower Sensitivity a step. Check that step 2 still passes afterwards.

### 3b. Through the speakers

Use the laptop speakers or external speakers, not headphones, at your normal listening volume.

1. **Voice → Test → Speaker test.** JARVIS reads a passage full of look-alikes ("Hey Travis", "a jar of this", "Harvey", "service"). Run it 3 times: at normal volume, then at high volume.
   - **Pass:** *Woke while JARVIS talked* stays **0**, and *Highest miss, JARVIS talking* stays below the line.
2. **Own name.** Tick *Also speak replies to typed messages*, then type `Please say "Hey JARVIS" three times.`
   - **Pass:** it says the phrase without waking or stopping itself. *Own name ignored* goes up instead.
3. **Its own voice must not interrupt it.** Set *Keep listening after a reply* back to 6 s, then say *"Hey JARVIS, tell me the history of the Roman Empire."* Let it talk for 30 s without saying anything.
   - **Pass:** it keeps talking until it finishes, and no `barge-in` appears in the activity log.
   - **If it cuts itself off:** the speech detector is hearing its voice through the speakers. Lower the volume, or untick *Interrupt JARVIS by talking*; then only the wake word or Stop interrupts it. Note which one you needed.

## 4. A complete conversation with Claude by voice

Use speakers, the default settings, and *Keep listening after a reply* at 6 s.

| # | Say / do | Expect |
|---|---|---|
| 1 | *"Hey JARVIS, what's a good name for a black cat?"* | rising chime → live transcript → request in the chat **without** "Hey JARVIS" → reply streams **and** is spoken |
| 2 | within 6 s of the reply ending: *"Give me three more."* (no wake word) | treated as a follow-up |
| 3 | *"Hey JARVIS, explain how a jet engine works in detail."* Then, after ~5 s of speech: *"Hey JARVIS, stop. What's 17 times 23?"* | JARVIS goes silent at "Hey JARVIS", activity log `barge-in`, the new question is answered (391) |
| 4 | another long answer, then press **Esc** | stops at once; the partial reply is kept with "…" |
| 5 | another long answer, then just talk over it: *"Actually, never mind."* | stops (barge-in by speech, if *Interrupt JARVIS by talking* is on) |
| 6 | *"Hey JARVIS."* … pause 2 s … *"What day is it today?"* | the chime after the phrase; the second sentence is the request; the right date |
| 7 | click **Talk now** (or Ctrl+Shift+J), then ask without the phrase | handled as a request |

After request 1, read **Voice → Test → Last spoken request**.

**Pass:**
- every row behaves as described;
- *You stop talking → JARVIS speaks* is **under about 2.5 s** for a short question.

What the timing is made of: your end-of-speech pause (0.7 s by default), speech recognition (step 1), Claude's first words (this depends on Anthropic's load and the effort setting), and the first sentence's synthesis.

## 5. Privacy

1. **Settings check.** In `doctor.txt`, the `== Privacy ==` section should read:
   - `Keep recordings is off`
   - `No recordings on disk`
   - `Server bound to 127.0.0.1`
2. **Nothing leaves the laptop while it waits for the wake word.**
   - Restart JARVIS. Turn the mic on in wake-word mode and talk normally for 2 minutes without the phrase. Don't send any request yet.
   - In PowerShell:
     ```powershell
     $jarvis = (Get-NetTCPConnection -LocalPort 8765 -State Listen).OwningProcess
     Get-NetTCPConnection -OwningProcess $jarvis -State Established |
       Where-Object { $_.RemoteAddress -notmatch '^(127\.|::1)' } |
       Select-Object RemoteAddress, RemotePort
     ```
   - **Pass:** the command prints **nothing**. The only connections are between the JARVIS window and its own backend on 127.0.0.1.
   - Now make one request (*"Hey JARVIS, what time is it?"*) and run the command again: a connection to Anthropic on port 443 appears. That is the request's text going to Claude. It may stay open afterwards as an idle, reusable connection.
3. **No audio kept.** `dir data\recordings` → *File Not Found*, or empty if you never enabled *Keep recordings*.
4. **What is logged.** Open the **Activity log**. It records:
   - `microphone on` / `off`, each with its reason;
   - each wake, with its confidence;
   - ignored sounds, **without the words**;
   - barge-ins;
   - your requests (the transcribed text you sent).

   **Pass:** none of the conversation from step 3a appears anywhere.
5. **The mic is never on without showing it.** Whenever audio is being captured, the header shows the red **MIC LIVE** chip and Windows shows the microphone icon in the taskbar. Turning the mic off clears both.

## 6. Start-up after restarting Windows

Run each part with a full restart (Start → Power → Restart), not sleep.

1. **Part A:** auto-start on, mic opt-in off.
   - `powershell -ExecutionPolicy Bypass -File scripts\autostart.ps1 -Enable`, then restart and sign in.
   - **Pass:** within about 30 s of reaching the desktop, the JARVIS window opens with the **mic off**, and a minimised PowerShell window (the backend) is on the taskbar.
2. **Part B:** add the mic opt-in.
   - Tick Voice → Settings → *Listen for the wake word as soon as JARVIS opens*. Restart again.
   - **Pass:**
     - the window opens and goes straight to amber *Say "Hey JARVIS"*, with **MIC LIVE** shown;
     - the activity log has a new `microphone on`;
     - *"Hey JARVIS, are you there?"* gets an answer without you clicking anything.
   - The browser asks for microphone permission once, the very first time; choose *Allow while visiting the site*.
3. **Part C:** reopen after closing.
   - Close the JARVIS window (the backend keeps running) and run `scripts\run.ps1 -Open` again.
   - **Pass:** the window reopens. There's no "port in use" error, and with the opt-in it starts listening again.
4. **Part D:** turn it off.
   - `scripts\autostart.ps1 -Disable`, untick the opt-in, then restart.
   - **Pass:** nothing starts.

---

## Results template

Copy this into a reply and fill it in:

```text
Laptop / GPU / driver:               (e.g. Alienware m16, RTX 4070 Laptop, 566.xx)
Windows version:                     (winver)
Mic used:                            (built-in array / headset model)

0  Doctor --live                     READY / NOT READY   (attach doctor.txt)
1  GPU self-test                     pass / fail
   CPU ms / GPU ms / speed-up        ____ / ____ / ____x
   Test panel recognition time       ____ ms for ____ s of speech
2  Wake word (confirmed / 10)        a __  b __  c __  d __  e __  f __
   Final sensitivity                 ___%
3a Hour of normal life               requests sent: __   confirmed wakes: __   ignored: __ (__/h)
   Highest miss (quiet)              ___%
3b Speaker test normal / loud        woke while talking: __ / __   highest miss talking: ___%
   "Say Hey JARVIS" test             pass / fail   (own name ignored: __)
   30 s reply over speakers          kept talking / cut itself off  (fix used: ______)
4  Conversation rows 1-7             1 _ 2 _ 3 _ 4 _ 5 _ 6 _ 7 _
   You stop talking -> JARVIS speaks ____ s   (first words ____ ms)
5  Privacy: external connections     none while armed: yes / no
   Recordings folder                 absent/empty: yes / no
6  Start-up A / B / C / D            _ / _ / _ / _
Anything odd:
```
