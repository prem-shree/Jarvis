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

export function VoicePanel({ voice, onOpenSettings }: { voice: VoiceApi; onOpenSettings: () => void }) {
  const live = voice.micState === "listening" || voice.micState === "loading" || voice.micState === "paused";
  const stt = voice.status?.stt;
  const activeVoice = voice.status?.tts.voices.find((v) => v.id === voice.status?.tts.active_voice);
  const state = voice.speaking ? "speaking" : voice.userSpeaking ? "hearing" : voice.micState;

  return (
    <HudPanel
      title="Voice"
      className="voice"
      right={
        <button className="btn btn--ghost" onClick={onOpenSettings} aria-label="Voice settings">
          Settings
        </button>
      }
    >
      <div className={`mic-status mic-status--${state}`} role="status" aria-live="polite">
        <span className="mic-status__dot" />
        <span className="mic-status__label">
          {voice.speaking ? "JARVIS speaking" : voice.userSpeaking ? "Hearing you" : MIC_LABEL[voice.micState]}
        </span>
        {live && <span className="mic-status__live">LIVE</span>}
      </div>
      <LevelMeter level={live ? voice.micLevel : voice.outLevel} />
      <dl className="kv kv--compact">
        <div>
          <dt>Input</dt>
          <dd title={voice.deviceLabel}>{live && voice.deviceLabel ? voice.deviceLabel : "—"}</dd>
        </div>
        <div>
          <dt>Recognition</dt>
          <dd>{stt ? (stt.installed ? `whisper ${stt.model}` : "not installed") : "—"}</dd>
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
