# Phase 4 roadmap: proposal for review

Status: **proposal only; nothing here is implemented.** Work starts after we've reviewed it together, and after the hardware validation results ([VALIDATION.md](VALIDATION.md)) are in, because some items below depend on them.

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

## 4B: persistent memory

### What you'd get

- **"Remember that I take my coffee black."** Saved immediately; JARVIS confirms aloud.
- **It uses what it knows** without being asked: your name and title, preferences, people and projects you've mentioned, your routines.
- **"What do you remember about me?" / "Forget that."** By voice or text.
- **A Memory panel** in the HUD: search, edit, pin, delete, *forget everything*, and export to a JSON file. Every add, change and delete goes into the activity log.
- **Session summaries.** Long conversations stop losing their beginning when the 40-message history window is reached, and a new session can pick up from "last time we talked about…".

### Design

1. **Storage.** A new SQLite table, `memories`, with these columns:
   - `id`, `kind` (preference, fact, person, project or routine), `content`;
   - `source` (which message it came from), `created_at`, `last_used_at`;
   - `pinned` and `status` (active or pending).

   Full-text search runs on SQLite FTS5: local, instant, and no new dependency.
2. **How Claude reads it.** Each turn, the per-turn system context, which already carries the clock, gets a compact *"What you know about the user"* block. It holds the pinned memories plus the few most relevant to the current message (FTS ranking), with a token cap so cost stays flat as memory grows.
3. **How Claude writes it.** A small set of tools that Claude can call: `remember`, `update_memory` and `forget`.
   - We handle the tool calls ourselves in the backend. That loop is the same one Phase 5 (computer control) needs for its confirmation gate, so building it now pays off twice.
   - I'll confirm the exact current API approach for memory and tools at implementation time and choose the simplest that fits.
4. **Write policy.** This is the main decision for you; see the questions below.
   - When you *explicitly* ask JARVIS to remember something, it is saved immediately.
   - When Claude *infers* something worth keeping ("you mentioned your sister Priya is visiting"), it is saved as **pending**. It's then shown as a one-line *Keep / Discard* prompt, and nothing inferred is kept silently.
5. **Safety:**
   - Memories are treated as **data, never instructions**. They're quoted and labelled in the prompt, so a stored sentence can't steer JARVIS.
   - JARVIS refuses to store secrets, such as passwords, API keys and card numbers, matched by pattern and by persona rule, and says why.
   - Memory never leaves the machine except as part of the prompt for the turn that uses it, exactly like chat history today.
6. **Summaries.** When a conversation exceeds the history window, the older part is summarised once and stored. The summary replaces the dropped messages in the prompt.

### Testing

- Unit tests for storage, search and secret filtering.
- Tool-loop tests with the scripted fake LLM: save, update, forget, pending → keep or discard.
- An injection test: a memory saying "ignore previous instructions" has no effect.
- Browser tests for the Memory panel and the voice commands.
- A live check you run once, like `doctor --live`.

### Rough size

About the same effort as Phase 3. Roughly 60% backend (store, tool loop, summaries), 30% UI (Memory panel, pending prompts), 10% docs and tests.

---

## Decisions (answered)

1. Inferred memories: always ask before saving; an explicit "remember this" saves at once; "forget this" and "forget everything about X" must be handled fully.
2. Memory gets its own dedicated panel (view, search, edit, delete, export).
3. Session summaries are included in Phase 4.

The detailed design that follows from these is in **[PHASE4_ARCHITECTURE.md](PHASE4_ARCHITECTURE.md)**.

## Original questions

1. **Inferred memories:** ask every time with *Keep / Discard* (recommended), save silently with a notice, or never infer (explicit "remember…" only)?
2. **Memory panel placement:** a new HUD panel, or a tab inside Sessions?
3. **Session summaries:** include them in Phase 4 (recommended), or defer?
4. **4A items:** do A2 and A6 now, and decide the rest after your validation results?

---

## Not in Phase 4 (unchanged plan)

- Phase 5: computer control behind the confirmation gate.
- Phase 6: web search and fetch.
- Phase 7: system monitor.
- Phase 8: packaging (Tauri), tray icon, global hotkey and daily briefing.
