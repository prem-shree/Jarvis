import { useEffect, useRef } from "react";
import type { VoiceApi } from "../hooks/useVoice";
import { HudPanel } from "./HudPanel";

const MIC_LABEL: Record<VoiceApi["micState"], string> = {
  off: "Microphone off",
  requesting: "Waiting for permission…",
  loading: "Starting speech engine…",
  listening: "Listening",
  paused: "Paused: reconnecting",
  error: "Microphone error",
};

function LevelMeter({ level }: { level: () => number }) {
  const ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      if (ref.current) ref.current.style.transform = `scaleX(${Math.min(1, level() * 1.6)})`;
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [level]);
  return (
    <div className="meter" aria-hidden="true">
      <div ref={ref} className="meter__fill" />
    </div>
  );
}

export function VoicePanel({ voice, onOpenSettings, onOpenDiagnostics }: {
  voice: VoiceApi;
  onOpenSettings: () => void;
  onOpenDiagnostics: () => void;
}) {
  const live = voice.micState === "listening" || voice.micState === "loading" || voice.micState === "paused";
  const stt = voice.status?.stt;
  const activeVoice = voice.status?.tts.voices.find((v) => v.id === voice.status?.tts.active_voice);
  const wakeMode = voice.micState === "listening" && voice.mode === "wake";
  const armed = wakeMode && voice.phase === "armed";
  const state = voice.speaking ? "speaking" : voice.userSpeaking ? "hearing" : armed ? "armed" : voice.micState;
  const label = voice.speaking
    ? "JARVIS speaking"
    : voice.userSpeaking
      ? "Hearing you"
      : armed
        ? `Waiting for “${voice.wakeLabel}”`
        : wakeMode
          ? "Listening for your request"
          : MIC_LABEL[voice.micState];
  const device = stt?.device === "cuda" ? ` · GPU ${stt.compute_type ?? ""}`.trimEnd() : stt?.device ? " · CPU" : "";

  return (
    <HudPanel
      title="Voice"
      className="voice"
      right={
        <span className="row">
          <button className="btn btn--ghost" onClick={onOpenDiagnostics} aria-label="Voice diagnostics">
            Test
          </button>
          <button className="btn btn--ghost" onClick={onOpenSettings} aria-label="Voice settings">
            Settings
          </button>
        </span>
      }
    >
      <div className={`mic-status mic-status--${state}`} role="status" aria-live="polite">
        <span className="mic-status__dot" />
        <span className="mic-status__label">{label}</span>
        {live && <span className="mic-status__live">LIVE</span>}
      </div>
      {armed && (
        <div className="wake-row">
          <button className="btn btn--ghost" onClick={voice.talkNow} title="Take a request now, without the wake word (Ctrl+Shift+J)">
            Talk now
          </button>
          <span className="hint">Audio is checked on this computer for the wake word, then discarded.</span>
        </div>
      )}
      {voice.needsGesture && (
        <p className="voice-notice" role="alert">
          The microphone is open but your browser needs a click first: click anywhere or press a key to start listening.
        </p>
      )}
      <LevelMeter level={live ? voice.micLevel : voice.outLevel} />
      <dl className="kv kv--compact">
        <div>
          <dt>Input</dt>
          <dd title={voice.deviceLabel}>{live && voice.deviceLabel ? voice.deviceLabel : "—"}</dd>
        </div>
        <div>
          <dt>Activation</dt>
          <dd>{voice.prefs.activation === "wake_word" ? `Wake word · ${voice.wakeLabel}` : "Mic button"}</dd>
        </div>
        <div>
          <dt>Recognition</dt>
          <dd title={stt?.device_note ?? undefined}>
            {stt ? (stt.installed ? `whisper ${stt.model}${device}` : "not installed") : "—"}
          </dd>
        </div>
        <div>
          <dt>Voice</dt>
          <dd>{activeVoice ? `${activeVoice.name} (${activeVoice.region || activeVoice.language})` : voice.status ? "none installed" : "—"}</dd>
        </div>
        <div>
          <dt>Speed · Volume</dt>
          <dd>{voice.prefs.speed.toFixed(2)}× · {Math.round(voice.prefs.volume * 100)}%</dd>
        </div>
      </dl>
      {voice.micError && <p className="voice-error" role="alert">{voice.micError}</p>}
      {voice.notice && (
        <p className="voice-notice">
          {voice.notice}{" "}
          <button className="link-btn" onClick={voice.dismissNotice}>Dismiss</button>
        </p>
      )}
      <p className="note">
        Speech is processed on this computer.{" "}
        {voice.prefs.retain_audio ? <strong className="warn">Audio retention is ON.</strong> : "No audio is kept."}
      </p>
    </HudPanel>
  );
}
