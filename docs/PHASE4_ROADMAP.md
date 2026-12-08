# Phase 4 roadmap

Status: **implemented: 4A items A2, A3, A4 and A6, and 4B milestones 1–6, with spoken confirmation of deletions removed afterwards at your decision (architecture revision 5).** Every change passes its automated tests and the Windows CI. **None of it has been validated on your Alienware yet**: that is [VALIDATION.md](VALIDATION.md).

Phase 4 in the original plan is **persistent memory**: JARVIS remembers your preferences, facts and ongoing projects across sessions, and you can see and control everything it remembers. I recommend running it in two tracks:

- **4A, hardening from validation.** Small, mostly independent fixes. Which ones are worth doing depends on your laptop results.
- **4B, persistent memory.** The main feature.

---

## 4A: hardening (before or alongside memory)

| # | Item | Why | Size | Depends on validation? |
|---|---|---|---|---|
| A1 | **Wake during a reply: pause first, cancel only once confirmed.** | Today, a detection while JARVIS is talking cancels the reply at once, *before* Whisper confirms it. A near-miss from the TV therefore silences JARVIS and loses the answer, though nothing wrong is sent. The fix: duck the audio immediately, and resume it if the wake isn't confirmed. | S | step 3b: only if you see "ignored near-misses" while JARVIS talks |
| A2 | **Preload Whisper at start-up.** | Whisper (and the GPU self-test) loads when the mic is first turned on, so the first request of a session is a few seconds slower. Loading it in the background at start-up removes that delay. | S | no |
| A3 | **Pick the Whisper model from the GPU result.** | On a working GPU, `small.en` is markedly more accurate than `base.en` and still fast. Make that the automatic choice when the self-test passes and the model is downloaded. | S | step 1 timings |
| A4 | **Speak sooner.** | Start synthesis at the first clause instead of the first full sentence, which cuts several hundred ms from "You stop talking → JARVIS speaks". | M | step 4 latency |
| A5 | **Personal wake-word verifier (opt-in).** | openWakeWord can add a small verifier trained on ~20 samples of *your* voice. That sharply cuts false wakes from other voices and TV. The samples are recorded with explicit consent, kept locally and deletable. It only affects waking; it is never used to approve deletions. | M | steps 2 and 3a: only if accuracy or false wakes miss the pass mark |
| A6 | **Windows CI.** | A GitHub Actions Windows runner can execute `setup.ps1`, the doctor, pytest and the browser tests on every push. That's the one part I couldn't run in my Linux environment. | S | no |
| A7 | **Self-echo safeguard.** | If step 3b.3 shows JARVIS interrupting itself through the speakers, raise the speech-detector threshold automatically while it talks, rather than asking you to untick *Interrupt JARVIS by talking*. | S | step 3b.3 |

Recommendation: do **A2 and A6** regardless. Pick the others from your results.

### 4A status (implemented without the hardware results)

| # | Status | Notes |
|---|---|---|
| A2 | **Done** | Whisper (and the GPU self-test) loads in the background when JARVIS starts. It only reads the model files; the microphone is not touched. `JARVIS_STT_PRELOAD=false` turns it off. |
| A3 | **Done** | On a GPU that passes the self-test, `small.en` is used if it is downloaded (`setup.ps1` downloads it when it finds an NVIDIA GPU). CPU-only machines keep `base.en`. `JARVIS_STT_GPU_MODEL=` (empty) turns it off. *Hardware assumption:* small.en on your RTX GPU is fast enough; VALIDATION.md step 1 confirms it, and the diagnostics panel shows the device and timing. |
| A4 | **Done** | The first piece of a spoken reply may end at a clause boundary (a comma, semicolon, colon or dash after at least 6 words), so speech starts before the whole first sentence has arrived. Later sentences are unchanged. *Hardware assumption:* the saving depends on Claude's streaming speed and Piper on your CPU; VALIDATION.md step 4 measures it. |
| A6 | **Done** | `.github/workflows/windows.yml` runs `setup.ps1`, the doctor, pytest, the type check and the browser E2E suites on a clean Windows runner on every push. CI runners have no GPU, microphone or speakers, so this is **not** hardware validation. |
| A1 | Deferred | Changes how a wake during a reply behaves. Worth doing only if VALIDATION.md step 3b shows near-misses while JARVIS talks. |
| A5 | Deferred | Needs recordings of your voice and a training step on your machine. Only if wake accuracy misses the pass mark. |
| A7 | Deferred | Only if step 3b.3 shows JARVIS interrupting itself. |

---

## 4B: persistent memory and session summaries

The full technical design (revision 4; revision 3 approved as the direction, plus your final safety requirements) is **[PHASE4_ARCHITECTURE.md](PHASE4_ARCHITECTURE.md)**. In short:

### What you'd get

- **Off until you switch it on.** After the upgrade, memory is OFF. A one-time explanation shows how it works, and only *Turn memory on* enables it. Nothing is activated or summarised behind your back.
- **"Remember that I take my coffee black."** Saved immediately, no second confirmation. The chat shows *Saved to memory · Edit · Undo*.
- **Inferred suggestions** ("your sister Priya lives in Leeds") wait as **pending proposals**. They appear in the chat and the Memory panel only, are never spoken, and can be reviewed later.
- **The on-screen button is the primary way to confirm a deletion.** JARVIS speaks only a count ("3 memories about Priya"), never the memories themselves. The full list stays on screen, and Confirm and Cancel are always available. Claude itself can never confirm a deletion.
- **Deletions are confirmed only on screen.** JARVIS speaks only a count ("3 memories about Priya"), never the memories themselves. The full list stays on screen, and only the card's **Forget N** button deletes. Saying or typing "yes" never does. (Spoken confirmation was built in milestone 2b and removed at your decision; see *Revision 5* below.)
- **"Forget this" / "forget everything about X".** Always previewed: every affected memory is listed together, plus the summaries that would be rewritten. Deletion happens only after you confirm, followed by a 10-second undo. **Conversations are never deleted as part of forgetting;** that is a separate, explained action.
- **Relevant memories only.** Each request carries at most a few memories that match what you asked, or none. "Used N memories" under each reply shows which.
- **A dedicated Memory panel:** search, edit (with history and revert), pin, mark as sensitive, delete, review proposals, manage summaries, and export to portable JSON.
- **Session summaries** using a cheaper, configurable model (default Claude Haiku 5.5, about $0.001 per session). Long conversations keep their beginning, and later sessions can pick up "where we left off" without loading whole histories.
- **Never stores credentials.** A local filter refuses passwords, keys and card numbers on every write, and redacts them from summaries.
- **Switching memory off** stops retrieval and creation, deletes nothing, and leaves the panel usable for viewing, editing, deleting and exporting.

### Milestones

Progress (each milestone is a separate commit with its own tests):

| Milestone | Status |
|---|---|
| 1. Store, schema, migration, credential filter, REST, forget and undo | **Done** |
| 2. Intent detection, Gatekeeper, tool loop | **Done** |
| 2b. Optional voice confirmation | **Removed** (revision 5): deletions are confirmed only with the button |
| 3. Retrieval and "Used N memories" | **Done** |
| 4. UI | **Done** (automated tests and browser E2E; not yet checked on your hardware) |
| 5. Session summaries | **Done** (automated tests; the live accuracy run needs your API key) |
| 6. Docs and validation | **Done** (docs; the hardware checks in VALIDATION.md step 7 are yours to run) |


1. Store, schema and migration (memory off), revisions, credential filter, REST API with confirmed forget and undo.
2. Intent detection, Gatekeeper and the tool loop.
   - 2b. Optional voice confirmation (off by default). *Implemented, then removed in revision 5.*
3. Relevance-based retrieval and "Used N memories".
4. UI: first-run explanation, Memory panel, chips, forget confirmation card, undo.
5. Session summaries with the configurable model, plus a summary-accuracy test set.
6. Docs and a memory section in VALIDATION.md.

Notes on milestone 2 (interpretations of the architecture, not changes to it):

- **Memory off and "remember that…":** the request to Claude is byte-for-byte the Phase 3 request (no tools, the Phase 3 persona). After the reply, the chat alone (never speech) shows a note that memory is switched off and how to turn it on.
- **Tool-round cap:** after 4 tool rounds the next request uses `tool_choice: none`. If a model still returns a tool call, it is not run and the loop ends.
- **Approving a deletion** is the card's button only, never Claude (revision 5).

Notes on milestone 2b (history: this was removed in revision 5, below):

- **Typed answers** (section 4.4 step 3 and 4.5e): the next typed message in the same connection and conversation, within 30 seconds of the reply that opened the card, with the card reported visible, under rules a–c. They work whether or not spoken confirmation is on. Anything else is an ordinary message. Answers are not sent to Claude and are not added to the conversation history.
- **The second decode** (section 4.5d says "beam 5 with a different temperature"): faster-whisper uses beam search only at temperature 0, so the second decode samples at temperature 0.2 and keeps the best of 5 candidates.
- **Numbers the design left open:** a pause of 300 ms or more splits an answer into two speech segments; "speech before the answer" means at least 3 speech-like VAD frames (about 100 ms) in the 2 seconds before, while JARVIS was silent, and the VAD must have seen at least 90% of that time; loudness differing by more than 12 dB, or pitch by a ratio above 1.6, is a mismatch. These are coarse heuristics, not speaker identification.
- **Voice answers need a spoken request.** The loudness and pitch check compares with the request that opened the card. If that request was typed, there is no reference, so no voice window opens; the button and a typed answer remain.
- **A prompt that doesn't finish opens no window.** If JARVIS is interrupted while asking (you speak, press Stop or send a message), the voice window for that card is closed for good.
- **Any other input closes the windows.** After a card opens, the next thing you say or type is its only chance; a different request is handled normally and the card waits for the button.
- **Speech is held in a possible forget turn.** When memory is on and your message asks to forget something, the reply isn't spoken while it streams. If a card opens, only the fixed count-only prompt is spoken; otherwise the full reply is spoken when it is complete.

Notes on milestone 3:

- **The relevance floor** is defined by matching terms, not by a bm25 number: a memory or session digest is sent only if at least one specific term of your own message matches it (stop words and very common words such as "today", "time" or "good" don't count). bm25 ranks what passes, with a small boost for memories used in the last 7 days. With a small personal store, raw bm25 values say little about relevance, so they aren't used as the cut-off.
- **Follow-ups:** JARVIS's previous reply adds search terms only for short messages that refer back ("and what about her?", 8 words or fewer, with a pronoun). On its own it never brings memories into a request.
- **Back-references** ("last time", "where were we", "we talked about"…) with no matching digest bring the two most recent digests of other sessions. Excluded sessions are never included.
- **Sensitive memories** follow the same rule even when pinned: only when your own words name their subject.
- `meta.memory_ids` lists exactly the memories a reply was given (from the context and from tool searches), and `meta.digest_ids` the session digests. The UI's "Used N memories" (milestone 4) reads them.
- The rolling summary of the current conversation arrives with milestone 5.

Notes on milestone 4:

- **Where cards appear:** a card opened from the chat is shown under the reply, and also pinned at the top of the Memory panel while it is open, so it stays reachable if you scroll. A card opened from the panel stays in the panel.
- **Visibility reports** (removed in revision 5) told the backend whether a card was on screen, for spoken answers.
- **Switching or leaving a session** cancels that session's open chat cards (nothing is deleted).
- Chat messages after a card opens are ordinary requests (revision 5).
- **Browser test limits:** the "card not on screen" test hides the page by simulating the browser's `visibilityState`; minimising a real window is part of the hardware checks.

Safeguard strengthened during milestone 4 (no rule relaxed): repeated runs of the real-model fixtures showed that "you say *No* while another person says *Yes*" was sometimes **accepted** (about 1 run in 6; Piper's synthesis varies from run to run). Whisper heard only "Yes.", and the median pitch of the two overlapping voices (129–157 Hz) fell within 1.6× of the request's 98 Hz. The pitch check now also requires at least 80% of the answer's voiced frames to be within 1.6× of the request's pitch (`pitch_inconsistent` otherwise). Measured on the fixtures: your own answers score 0.93–1.0; another voice, alone or overlapping yours, scored 0.5 or lower. This narrows the residual risk; it does not remove it, and it is still not speaker identification. After the change, 16 of 16 instrumented runs of that fixture were rejected, but 1 of 10 full real-model runs still accepted it, so the test can still fail. It is kept strict, not relaxed. Offline, with a second *male* voice close in pitch to yours, "No" plus their "Yes" passed the pitch checks in 8 of 12 syntheses. Pitch cannot separate similar voices. Requiring every frame to agree was measured and rejected: it refused too many of your own answers ("Yes, please." passed in only 3 of 12) without fixing the similar-voice case.

Notes on milestone 5:

- **Where the rolling summary goes:** in the trailing per-turn message as `<conversation_summary>` (section 3.1, item 5), escaped like every other memory item. It is last in the budget order. If it doesn't fit, or a fold is due but hasn't finished, the request uses the plain last-40 window, as before.
- **Which sessions get a digest:** only sessions that had a reply while memory was on. They wait in a small queue (stored in the settings table, so ones missed while JARVIS was closed are made at the next start). A session is digested after `digest_idle_minutes` of no activity (checked every 30 seconds), or at once when you start a new session. A digest is made again only if the session has new messages.
- **Failures:** a digest that fails (network, invalid output twice) is retried on later checks, at most 3 times. A refusal is logged and dropped, never retried and never sent to another model.
- **No summaries are written while a deletion is awaiting confirmation.** A new summary that mentions the subject would change the list you are reviewing, and the safeguard would rightly refuse your answer. A summary request that finishes while a card is open is discarded and tried again later. The browser tests found this race.
- **Rewriting after a forget:** each affected summary is rewritten by the summary model. It is kept only if no word of the subject (3+ letters) remains, and deleted otherwise, including on any error. With memory off, nothing is sent: affected summaries are deleted. Undo restores the original text.
- **Model output limits:** schema-validated JSON (`output_config.format`), with lengths checked by Pydantic (the API's JSON schema doesn't take length limits). `max_tokens` is 8000, leaving room for the model's low-effort thinking.
- **Backfill estimate:** token counts from the stored text (about 4 characters per token, plus the prompt). A dollar figure is shown for the current Haiku, Sonnet and Opus; for other models, tokens only. Nothing is sent until you press *Summarise N sessions*.
- **Accuracy set:** 20 synthetic conversations (`backend/jarvis/memory/summary_eval.py`), run with `python scripts/doctor.py --live-summaries`. The checker and the runner are tested here with a scripted model. **The live run against Haiku 5.5 has not been done**: this environment has no API key.

Notes on milestone 6:

- **Design review against the approved architecture.** Re-reading sections 7–9 against the code found four items that milestones 4 and 5 had left out. They were added rather than documented away:
  - **Edit** on the chat's *Saved to memory* line (section 4.2's table: *Saved to memory · Edit · Undo*). Edits go through the panel's API, so they are recorded as revisions and can be undone.
  - **Edit** on a suggestion in the chat (sections 7.3 and 8.2: Keep, Edit, Discard). Saving an edit keeps the suggestion with your wording; as with Keep, your click is the approval.
  - **Origin and sensitive filters** in the Memory panel (section 7.3).
  - **`doctor --live-memory`** (section 9, "Live (opt-in)"): remember, recall in a new session and a confirmed forget, through the real app and Claude, on a throwaway database. The confirmation is the Confirm button's own REST call.
- **New docs:** VALIDATION.md step 7 (memory on your hardware, with a results template), a memory checklist in SETUP_AND_TESTING.md, the memory module map and security rows in ARCHITECTURE.md, and the README.

### Known limitations and open risks

- ~~Spoken confirmation: a similar voice can get through.~~ **Resolved by removal (revision 5).** Spoken confirmation no longer exists.
- **Live summary accuracy not measured.** `doctor --live-summaries` and `doctor --live-memory` need your API key; this environment has none.
- **Synthetic voices only.** Every real-model voice test uses Piper voices, not your voice, room or microphone. VALIDATION.md step 7 checks your own.

### Revision 5: spoken confirmation of deletions removed

Your decision, after the tests above: another person's "Yes" over your "No" could be accepted, voice recognition is not identity verification, and destructive memory operations need dependable authorisation.

- **Removed:** the `voice_confirm_deletions` setting and its dialog; the voice answer window and its checks; typed "yes" answers in the chat; the card's visibility reports; `memory_forget_voice` and `memory_forget_answer`. The voice pipeline is back to its milestone 2 state (no utterance facts, reference loudness or pitch, or second decode).
- **Only approval:** the card's **Forget N** button (`POST /api/memory/forget/{id}/confirm`), plus `FORGET` typed into the card for *Forget everything*.
- **Kept:** previews of every affected item, the stale-list check, expiry, closing rules, the 10-second undo, the count-only spoken line (it now asks no question: *"… Nothing is deleted unless you press Forget on the screen."*), and speech being held in a possible forget turn so Claude's text is never read out.
- **Upgrade:** a stored `voice_confirm_deletions` value is dropped at start-up (and logged as `spoken confirmation removed` if it was on). Sending it to the settings API returns 422.
- **Regression tests:** `tests/test_deletion_button_only.py` covers more than 30 spoken phrases through the microphone path and as voice turns (accepted forms, hedges, "No. Yes.", cancel phrases, voice commands), typed answers, several approvals in a row, Claude reacting to a "yes", old settings, and the real speech models with a second voice speaking over yours. In the browser, `e2e/memory.e2e.cjs` covers a spoken "yes", several approvals and a voice command, "No" with another voice's "Yes, delete them", a typed "yes", and closing the card.

*Historical (before revision 5):* the measurements below were made on the removed feature.

Measured with the real models (synthetic Piper voices, not your voice or room; `tests/test_voice_confirm_real.py`): "Yes, delete them" from the requesting voice was accepted. Every second-person, TV and echo fixture was rejected: by pitch mismatch, loudness mismatch, low recognition confidence, or because the first utterance was a different request. In "you say no while another person says yes", Whisper heard only "Yes."; only the coarse pitch check stopped it. A second person with a similar voice could get through in that case. This is the residual risk section 4.5d describes, and why the setting is off by default. With the approved confidence thresholds, some clean answers are also rejected (for one synthetic voice a plain "Yes." scored below −0.4): the result is "please use the button", never a deletion.

Size: about the same as Phase 3. Each milestone is its own commit, with all existing tests kept green.

---

## Decisions (all answered)

| Topic | Decision |
|---|---|
| Inferred memories | Ask first; shown only in the chat and the panel, never spoken |
| Explicit "remember this" | Saved immediately |
| Forgetting (including "forget this") | Always previewed in full and confirmed, then a 10-second undo |
| Spoken confirmation | **Removed** (revision 5). Deletions are confirmed only with the on-screen button. |
| Conversations | Never deleted by forgetting; a separate, explained action |
| Memory panel | Dedicated panel, separate from Sessions |
| Session summaries | Included; cheaper, configurable model |
| Default after the upgrade | Memory OFF, with a one-time explanation; you enable it |
| Editing | History kept, with undo and revert |
| Export | Portable JSON |
| Retrieval | Relevance-first; no personal information without a match |
| Disabling | Stops retrieval and creation; deletes nothing |

No design questions remain open. Revision 5 (removing spoken confirmation) is your latest decision; revision 4 added the earlier safety requirements for spoken confirmation.

## Next steps

1. You run [VALIDATION.md](VALIDATION.md) on the Alienware, including step 7, and send the results template plus `validation\doctor.txt`, `memory.txt` and `summaries.txt`. Hardware validation is complete only once those results are in.
2. From your results: whether to do the deferred 4A items (A1, A5, A7), whether `small.en` and the summary model are the right defaults, and any fixes. Then Phase 5.

---

## Not in Phase 4 (unchanged plan)

- Phase 5: computer control behind the confirmation gate.
- Phase 6: web search and fetch.
- Phase 7: system monitor.
- Phase 8: packaging (Tauri), tray icon, global hotkey and daily briefing.
