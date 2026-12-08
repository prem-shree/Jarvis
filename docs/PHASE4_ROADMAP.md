# Phase 4 roadmap

Status: **design agreed; nothing is implemented.** Implementation waits for the hardware validation results ([VALIDATION.md](VALIDATION.md)) and your go-ahead.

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
| A5 | **Personal wake-word verifier (opt-in).** | openWakeWord can add a small verifier trained on ~20 samples of *your* voice. That sharply cuts false wakes from other voices and TV. The samples are recorded with explicit consent, kept locally and deletable. | M | steps 2 and 3a: only if accuracy or false wakes miss the pass mark |
| A6 | **Windows CI.** | A GitHub Actions Windows runner can execute `setup.ps1`, the doctor, pytest and the browser tests on every push. That's the one part I couldn't run in my Linux environment. | S | no |
| A7 | **Self-echo safeguard.** | If step 3b.3 shows JARVIS interrupting itself through the speakers, raise the speech-detector threshold automatically while it talks, rather than asking you to untick *Interrupt JARVIS by talking*. | S | step 3b.3 |

Recommendation: do **A2 and A6** regardless. Pick the others from your results.

---

## 4B: persistent memory and session summaries

The full technical design (revision 2, incorporating all your decisions) is **[PHASE4_ARCHITECTURE.md](PHASE4_ARCHITECTURE.md)**. In short:

### What you'd get

- **Off until you switch it on.** After the upgrade, memory is OFF. A one-time explanation shows how it works, and only *Turn memory on* enables it. Nothing is activated or summarised behind your back.
- **"Remember that I take my coffee black."** Saved immediately, no second confirmation. The chat shows *Saved · Edit · Undo*.
- **Inferred suggestions** ("your sister Priya lives in Leeds") wait as **pending proposals**. They appear in the chat and the Memory panel only, are never spoken, and can be reviewed later.
- **Spoken confirmation of deletions, with strict safeguards.**
  - JARVIS speaks only a count ("3 memories about Priya"), never the memories themselves.
  - The full list stays on screen, and Confirm and Cancel are always available.
  - A "yes" counts only as your very next utterance after the question, within 30 s, with the card visible, recognised with high confidence and in a quiet room.
  - Anything hedged, uncertain or possibly from someone else means no deletion: JARVIS asks once more, then falls back to the button.
  - Claude itself can never confirm a deletion.
  - Voice confirmation can be switched off entirely.
- **"Forget this" / "forget everything about X".** Always previewed: every affected memory is listed together, plus the summaries that would be rewritten. Deletion happens only after you confirm, followed by a 10-second undo. **Conversations are never deleted as part of forgetting;** that is a separate, explained action.
- **Relevant memories only.** Each request carries at most a few memories that match what you asked, or none. "Used N memories" under each reply shows which.
- **A dedicated Memory panel:** search, edit (with history and revert), pin, mark as sensitive, delete, review proposals, manage summaries, and export to portable JSON.
- **Session summaries** using a cheaper, configurable model (default Claude Haiku 5.5, about $0.001 per session). Long conversations keep their beginning, and later sessions can pick up "where we left off" without loading whole histories.
- **Never stores credentials.** A local filter refuses passwords, keys and card numbers on every write, and redacts them from summaries.
- **Switching memory off** stops retrieval and creation, deletes nothing, and leaves the panel usable for viewing, editing, deleting and exporting.

### Milestones

1. Store, schema and migration (memory off), revisions, credential filter, REST API with confirmed forget and undo.
2. Intent detection, Gatekeeper and the tool loop.
   - 2b. Voice confirmation: speech-recognition confidence, the safeguard checks, fixed spoken templates, and their full test matrix.
3. Relevance-based retrieval and "Used N memories".
4. UI: first-run explanation, Memory panel, chips, forget confirmation card, undo.
5. Session summaries with the configurable model, plus a summary-accuracy test set.
6. Docs and a memory section in VALIDATION.md.

Size: about the same as Phase 3. Each milestone is its own commit, with all existing tests kept green.

---

## Decisions (all answered)

| Topic | Decision |
|---|---|
| Inferred memories | Ask first; shown only in the chat and the panel, never spoken |
| Explicit "remember this" | Saved immediately |
| Forgetting (including "forget this") | Always previewed in full and confirmed, then a 10-second undo |
| Spoken confirmation | Allowed, with strict safeguards: summary-only speech, list on screen, direct answers only, rejected when uncertain, buttons always available |
| Conversations | Never deleted by forgetting; a separate, explained action |
| Memory panel | Dedicated panel, separate from Sessions |
| Session summaries | Included; cheaper, configurable model |
| Default after the upgrade | Memory OFF, with a one-time explanation; you enable it |
| Editing | History kept, with undo and revert |
| Export | Portable JSON |
| Retrieval | Relevance-first; no personal information without a match |
| Disabling | Stops retrieval and creation; deletes nothing |

No design questions remain open. PHASE4_ARCHITECTURE.md revision 3 is the final version for your approval.

## Next steps

1. You run [VALIDATION.md](VALIDATION.md) and send the results.
2. Together we decide which 4A items the results call for, and whether to proceed with Phase 4.
3. Only then does implementation start, beginning with milestone 1.

---

## Not in Phase 4 (unchanged plan)

- Phase 5: computer control behind the confirmation gate.
- Phase 6: web search and fetch.
- Phase 7: system monitor.
- Phase 8: packaging (Tauri), tray icon, global hotkey and daily briefing.
