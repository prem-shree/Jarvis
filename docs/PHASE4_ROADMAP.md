# Phase 4 roadmap

Status: **architecture revision 4 approved; implementation in progress** (see the progress tables below). Automated tests and Windows CI are not hardware validation: the Alienware checks are listed in [VALIDATION.md](VALIDATION.md).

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
- **"Remember that I take my coffee black."** Saved immediately, no second confirmation. The chat shows *Saved · Edit · Undo*.
- **Inferred suggestions** ("your sister Priya lives in Leeds") wait as **pending proposals**. They appear in the chat and the Memory panel only, are never spoken, and can be reviewed later.
- **The on-screen button is the primary way to confirm a deletion.** JARVIS speaks only a count ("3 memories about Priya"), never the memories themselves. The full list stays on screen, and Confirm and Cancel are always available. Claude itself can never confirm a deletion.
- **Optional spoken confirmation, off by default.** You enable it in Voice settings, after an explanation that says plainly it is **not identity verification**. When enabled:
  - a "yes" counts only as your very next utterance after the question, within 30 s, with the card visible, an exact short answer, recognised with high confidence and in a quiet room;
  - any uncertainty, hedge or possible other speaker means no deletion and **the button is required**: one voice attempt per deletion, never retried;
  - any "no", "don't" or "cancel" in the answer rules out approval;
  - closing the card invalidates the whole confirmation, including an answer still being processed.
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
| 2b. Optional voice confirmation | Not started |
| 3. Retrieval and "Used N memories" | Not started |
| 4. UI | Not started |
| 5. Session summaries | Not started |
| 6. Docs and validation | Not started |


1. Store, schema and migration (memory off), revisions, credential filter, REST API with confirmed forget and undo.
2. Intent detection, Gatekeeper and the tool loop.
   - 2b. Optional voice confirmation (off by default): the setting and its explanation, speech-recognition confidence, the safeguard checks, fixed spoken templates, and the full test matrix (second person, TV audio, cancel never approval, closing the card).
3. Relevance-based retrieval and "Used N memories".
4. UI: first-run explanation, Memory panel, chips, forget confirmation card, undo.
5. Session summaries with the configurable model, plus a summary-accuracy test set.
6. Docs and a memory section in VALIDATION.md.

Notes on milestone 2 (interpretations of the architecture, not changes to it):

- **Memory off and "remember that…":** the request to Claude is byte-for-byte the Phase 3 request (no tools, the Phase 3 persona). After the reply, the chat alone (never speech) shows a note that memory is switched off and how to turn it on.
- **Tool-round cap:** after 4 tool rounds the next request uses `tool_choice: none`. If a model still returns a tool call, it is not run and the loop ends.
- **Typed "yes" in chat never confirms a deletion.** Only the on-screen button confirms (or, from milestone 2b, a spoken answer inside the card's single voice window, when enabled).

Size: about the same as Phase 3. Each milestone is its own commit, with all existing tests kept green.

---

## Decisions (all answered)

| Topic | Decision |
|---|---|
| Inferred memories | Ask first; shown only in the chat and the panel, never spoken |
| Explicit "remember this" | Saved immediately |
| Forgetting (including "forget this") | Always previewed in full and confirmed, then a 10-second undo |
| Spoken confirmation | Optional and **off by default**; the button is primary. When enabled: strict safeguards, not identity verification, button required on any uncertainty (no retries), cancel never approval, closing the card invalidates everything |
| Conversations | Never deleted by forgetting; a separate, explained action |
| Memory panel | Dedicated panel, separate from Sessions |
| Session summaries | Included; cheaper, configurable model |
| Default after the upgrade | Memory OFF, with a one-time explanation; you enable it |
| Editing | History kept, with undo and revert |
| Export | Portable JSON |
| Retrieval | Relevance-first; no personal information without a match |
| Disabling | Stops retrieval and creation; deletes nothing |

No design questions remain open. Revision 3 is approved as the design direction; revision 4 adds your final safety requirements for spoken confirmation.

## Next steps

1. You run [VALIDATION.md](VALIDATION.md) on the Alienware and send the results.
2. Together we finalise the 4A hardening priorities from those results.
3. Then implementation proceeds milestone by milestone, starting with milestone 1, each reviewed before the next. Until then the Phase 3 code stays unchanged.

---

## Not in Phase 4 (unchanged plan)

- Phase 5: computer control behind the confirmation gate.
- Phase 6: web search and fetch.
- Phase 7: system monitor.
- Phase 8: packaging (Tauri), tray icon, global hotkey and daily briefing.
