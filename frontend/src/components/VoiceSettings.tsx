import { useEffect, useRef } from "react";
import type { VoiceApi } from "../hooks/useVoice";

export function VoiceSettings({ voice, onClose }: { voice: VoiceApi; onClose: () => void }) {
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
            <label className="privacy">
              <input type="checkbox" checked={prefs.retain_audio} onChange={(e) => updatePrefs({ retain_audio: e.target.checked })} />
              Keep recordings of what I say (off by default)
            </label>
            {prefs.retain_audio && (
              <p className="hint warn">
                Each recognised utterance is saved as a WAV file in <code>data/recordings/</code> on this computer. Turn this off to stop; delete the folder to remove existing files.
              </p>
            )}
          </div>

          {status && !status.stt.installed && (
            <p className="voice-error">Speech recognition model not installed. Run <code>python scripts/download_models.py</code>.</p>
          )}
          <p className="hint">Models: <code>{status?.models_dir ?? "models/"}</code>. Everything runs locally.</p>
        </div>
      </div>
    </div>
  );
}
