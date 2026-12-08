import { useEffect, useRef } from "react";
import type { MemoryApi } from "../hooks/useMemory";
import type { VoiceApi } from "../hooks/useVoice";
import { VoiceConfirmSetting } from "./VoiceConfirmSetting";

export function VoiceSettings({ voice, memory, onClose }: { voice: VoiceApi; memory?: MemoryApi; onClose: () => void }) {
  const { prefs, updatePrefs, devices, status } = voice;
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    dialogRef.current?.querySelector<HTMLElement>("select, input, button")?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const voices = status?.tts.voices ?? [];
  const activeVoice = prefs.voice || status?.tts.active_voice || "";
  const wakeModels = status?.wake.models ?? [];
  const wakeOn = prefs.activation === "wake_word";

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal hud-panel" role="dialog" aria-modal="true" aria-labelledby="vs-title" ref={dialogRef}>
        <span className="corner tl" />
        <span className="corner tr" />
        <span className="corner bl" />
        <span className="corner br" />
        <header className="hud-panel__head">
          <h2 id="vs-title">Voice settings</h2>
          <button className="icon-btn icon-btn--visible" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="hud-panel__body settings-grid">
          <fieldset className="wake-settings">
            <legend>Activation</legend>
            <div className="radios" role="radiogroup" aria-label="How a spoken request starts">
              <label>
                <input type="radio" name="vs-activation" checked={prefs.activation === "wake_word"}
                  onChange={() => updatePrefs({ activation: "wake_word" })} />
                Wake word: say “{voice.wakeLabel}”, then your request
              </label>
              <label>
                <input type="radio" name="vs-activation" checked={prefs.activation === "manual"}
                  onChange={() => updatePrefs({ activation: "manual" })} />
                Mic button: everything said while the mic is on is a request
              </label>
            </div>
            {wakeOn && (
              <>
                <div className="settings-grid settings-grid--inner">
                  <label htmlFor="vs-wake">Wake phrase</label>
                  <select id="vs-wake" value={prefs.wake_model} disabled={!wakeModels.length}
                    onChange={(e) => updatePrefs({ wake_model: e.target.value })}>
                    {!wakeModels.length && <option value={prefs.wake_model}>Not installed</option>}
                    {wakeModels.map((m) => (
                      <option key={m.id} value={m.id}>{m.label}{m.builtin ? "" : " (custom)"}</option>
                    ))}
                  </select>

                  <label htmlFor="vs-sens">Sensitivity <output>{Math.round(prefs.wake_sensitivity * 100)}%</output></label>
                  <input id="vs-sens" type="range" min={0.05} max={0.95} step={0.05} value={prefs.wake_sensitivity}
                    onChange={(e) => updatePrefs({ wake_sensitivity: Number(e.target.value) })} />
                  <p className="hint">
                    Higher responds more readily (quiet voice, distant mic); lower ignores more background talk.
                    Similar-sounding words are double-checked by speech recognition before anything is acted on.
                  </p>

                  <label htmlFor="vs-follow">Keep listening after a reply <output>{prefs.followup_s ? `${prefs.followup_s} s` : "off"}</output></label>
                  <input id="vs-follow" type="range" min={0} max={20} step={1} value={prefs.followup_s}
                    onChange={(e) => updatePrefs({ followup_s: Number(e.target.value) })} />
                  <p className="hint">Time to ask a follow-up without saying the wake word again.</p>
                </div>
                <div className="checks">
                  <label>
                    <input type="checkbox" checked={prefs.wake_chime} onChange={(e) => updatePrefs({ wake_chime: e.target.checked })} />
                    Chime when JARVIS wakes
                  </label>
                  <label className="privacy">
                    <input type="checkbox" checked={prefs.wake_autostart} onChange={(e) => updatePrefs({ wake_autostart: e.target.checked })} />
                    Listen for the wake word as soon as JARVIS opens (off by default)
                  </label>
                  {prefs.wake_autostart && (
                    <p className="hint warn">
                      The microphone will open automatically when this page loads (shown as MIC LIVE, and logged).
                      Audio is checked locally for the wake word and discarded.
                    </p>
                  )}
                </div>
                {status && !status.wake.installed && (
                  <p className="voice-error">Wake-word models not installed. Run <code>python scripts/download_models.py</code>.</p>
                )}
              </>
            )}
          </fieldset>

          <label htmlFor="vs-mic">Microphone</label>
          <select id="vs-mic" value={prefs.mic_device_id} onChange={(e) => void voice.selectMic(e.target.value)}>
            <option value="">System default</option>
            {devices.map((d, i) => (
              <option key={d.deviceId || i} value={d.deviceId}>
                {d.label || `Microphone ${i + 1} (turn the mic on once to see names)`}
              </option>
            ))}
          </select>

          <label htmlFor="vs-voice">Voice</label>
          <div className="row">
            <select id="vs-voice" value={activeVoice} disabled={!voices.length} onChange={(e) => updatePrefs({ voice: e.target.value })}>
              {!voices.length && <option value="">No voices installed</option>}
              {voices.map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name} · {v.region || v.language} · {v.quality}
                </option>
              ))}
            </select>
            <button className="btn btn--ghost" onClick={voice.preview} disabled={!voices.length}>
              Preview
            </button>
          </div>

          <label htmlFor="vs-speed">Speaking speed <output>{prefs.speed.toFixed(2)}×</output></label>
          <input id="vs-speed" type="range" min={0.5} max={2} step={0.05} value={prefs.speed}
            onChange={(e) => updatePrefs({ speed: Number(e.target.value) })} />

          <label htmlFor="vs-volume">Volume <output>{Math.round(prefs.volume * 100)}%</output></label>
          <input id="vs-volume" type="range" min={0} max={1} step={0.01} value={prefs.volume}
            onChange={(e) => updatePrefs({ volume: Number(e.target.value) })} />

          <label htmlFor="vs-silence">End-of-speech pause <output>{prefs.end_silence_ms} ms</output></label>
          <input id="vs-silence" type="range" min={300} max={2500} step={50} value={prefs.end_silence_ms}
            onChange={(e) => updatePrefs({ end_silence_ms: Number(e.target.value) })} />
          <p className="hint">How long you can pause before JARVIS treats the sentence as finished. Applies the next time the mic is turned on.</p>

          <div className="checks">
            <label>
              <input type="checkbox" checked={prefs.speak_replies} onChange={(e) => updatePrefs({ speak_replies: e.target.checked })} />
              Speak replies to spoken requests
            </label>
            <label>
              <input type="checkbox" checked={prefs.speak_typed} onChange={(e) => updatePrefs({ speak_typed: e.target.checked })} />
              Also speak replies to typed messages
            </label>
            <label>
              <input type="checkbox" checked={prefs.interrupt_on_speech} onChange={(e) => updatePrefs({ interrupt_on_speech: e.target.checked })} />
              Interrupt JARVIS by talking (off: only the wake word or Stop interrupts; useful with speakers)
            </label>
            <label className="privacy">
              <input type="checkbox" checked={prefs.retain_audio} onChange={(e) => updatePrefs({ retain_audio: e.target.checked })} />
              Keep recordings of what I say (off by default)
            </label>
            {memory && <VoiceConfirmSetting memory={memory} />}
            {prefs.retain_audio && (
              <p className="hint warn">
                Each recognised utterance is saved as a WAV file in <code>data/recordings/</code> on this computer. Turn this off to stop; delete the folder to remove existing files.
              </p>
            )}
          </div>

          {status && !status.stt.installed && (
            <p className="voice-error">Speech recognition model not installed. Run <code>python scripts/download_models.py</code>.</p>
          )}
          <p className="hint">
            Models: <code>{status?.models_dir ?? "models/"}</code>. Everything runs locally.
            {status?.stt.device && ` Speech recognition is running on the ${status.stt.device === "cuda" ? "GPU" : "CPU"}.`}
            {status?.stt.device_note && ` ${status.stt.device_note}`}
          </p>
        </div>
      </div>
    </div>
  );
}
