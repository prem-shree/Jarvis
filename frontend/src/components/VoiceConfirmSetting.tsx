import { useState } from "react";
import type { MemoryApi } from "../hooks/useMemory";

/**
 * "Allow spoken confirmation of deletions": off by default. Ticking it opens
 * this explanation; only its Enable button turns the setting on.
 */
export function VoiceConfirmSetting({ memory }: { memory: MemoryApi }) {
  const [asking, setAsking] = useState(false);
  const on = memory.prefs.voice_confirm_deletions;
  return (
    <>
      <label className="privacy">
        <input type="checkbox" checked={on} aria-label="Allow spoken confirmation of deletions"
          onChange={(e) => (e.target.checked ? setAsking(true) : void memory.updatePrefs({ voice_confirm_deletions: false }))} />
        Allow spoken confirmation of deletions (off by default)
      </label>
      {asking && (
        <div className="explain-dialog" role="dialog" aria-modal="true" aria-labelledby="vc-title">
          <h3 id="vc-title">Spoken confirmation of deletions</h3>
          <p>Spoken confirmation lets you answer “yes” or “no” when JARVIS asks to delete memories.</p>
          <p><strong>It is not identity verification.</strong> Speech recognition can't establish who is speaking. Someone else in the
            room, or audio from a TV or call, could in rare cases be heard as your answer.</p>
          <p>JARVIS accepts only a short, clear answer, straight after its question, with the list visible. If anything is
            uncertain, it asks you to use the button instead.</p>
          <p>The on-screen Confirm button is always the most reliable way to approve a deletion.</p>
          <div className="row">
            <button className="btn btn--primary" onClick={async () => {
              await memory.updatePrefs({ voice_confirm_deletions: true, voice_confirm_acknowledged: true });
              setAsking(false);
            }}>Enable</button>
            <button className="btn" onClick={() => setAsking(false)}>Keep button only</button>
          </div>
        </div>
      )}
    </>
  );
}
