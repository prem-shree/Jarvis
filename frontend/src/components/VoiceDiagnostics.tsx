import { useEffect, useRef } from "react";
import type { VoiceApi } from "../hooks/useVoice";

/** Read through the speakers by "Speaker test": sounds close to the wake
 *  phrase, but not the phrase itself (JARVIS ignores itself saying that). */
export const SPEAKER_TEST_TEXT =
  "Speaker test. Hey Travis, have you seen Harvey? There is a jar of this on the shelf, " +
  "and jars of jam in the cupboard. The service starts at nine. Hey there, okay, play some music. " +
  "End of the speaker test.";

const ms = (v?: number) => (v === undefined ? "—" : v >= 1000 ? `${(v / 1000).toFixed(2)} s` : `${v} ms`);
const pct = (v: number) => `${Math.round(v * 100)}%`;

function ScoreMeter({ score, threshold }: { score: number; threshold: number }) {
  return (
    <div className="score-meter" role="meter" aria-label="Wake-word score" aria-valuemin={0} aria-valuemax={1}
      aria-valuenow={score}>
      <div className={`score-meter__fill${score >= threshold ? " score-meter__fill--hit" : ""}`}
        style={{ transform: `scaleX(${Math.min(1, score)})` }} />
      <div className="score-meter__mark" style={{ left: `${threshold * 100}%` }} title={`Wakes at ${pct(threshold)}`} />
    </div>
  );
}

export function VoiceDiagnostics({ voice, onClose }: { voice: VoiceApi; onClose: () => void }) {
  const { monitor, latency, setMonitoring } = voice;
  const dialogRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setMonitoring(true);
    return () => setMonitoring(false);
  }, [setMonitoring]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    dialogRef.current?.querySelector<HTMLElement>("button")?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const wakeLive = voice.micState === "listening" && voice.mode === "wake";
  const st = monitor.stats;
  const hours = st ? st.listened_s / 3600 : 0;
  const perHour = (n: number) => (hours >= 1 / 60 ? `${(n / hours).toFixed(1)} per hour` : "—");
  const stt = voice.status?.stt;

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal hud-panel diag" role="dialog" aria-modal="true" aria-labelledby="vd-title" ref={dialogRef}>
        <span className="corner tl" />
        <span className="corner tr" />
        <span className="corner bl" />
        <span className="corner br" />
        <header className="hud-panel__head">
          <h2 id="vd-title">Voice diagnostics</h2>
          <button className="icon-btn icon-btn--visible" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="hud-panel__body">
          <section aria-labelledby="vd-wake">
            <h3 id="vd-wake">Wake word</h3>
            {!wakeLive ? (
              <p className="hint">
                {voice.prefs.activation === "wake_word"
                  ? "Turn the microphone on to test the wake word."
                  : "Activation is set to Mic button. Choose Wake word in Voice settings to test it."}
              </p>
            ) : (
              <>
                <p className="hint">
                  Live detector score for “{voice.wakeLabel}”. It wakes when the bar crosses the line
                  {monitor.playing ? " (raised while JARVIS is talking)" : ""}.
                </p>
                <ScoreMeter score={monitor.score} threshold={monitor.threshold} />
                <dl className="kv kv--compact diag-grid">
                  <div><dt>Listening for</dt><dd>{st ? `${Math.floor(st.listened_s / 60)} min ${Math.round(st.listened_s % 60)} s` : "—"}</dd></div>
                  <div><dt>Woke (confirmed)</dt><dd data-testid="diag-confirmed">{st?.confirmed ?? 0}</dd></div>
                  <div><dt>Ignored near-misses</dt><dd data-testid="diag-rejected">{st?.rejected ?? 0} · {perHour(st?.rejected ?? 0)}</dd></div>
                  <div><dt>Talk now / hotkey</dt><dd>{st?.manual ?? 0}</dd></div>
                  <div><dt>Highest miss, JARVIS quiet</dt><dd>{st ? pct(st.max_idle) : "—"}</dd></div>
                  <div><dt>Highest miss, JARVIS talking</dt><dd data-testid="diag-max-playback">{st ? pct(st.max_playback) : "—"}</dd></div>
                  <div><dt>Woke while JARVIS talked</dt><dd data-testid="diag-during-playback">{st?.during_playback ?? 0}</dd></div>
                  <div><dt>Own name ignored</dt><dd>{st?.suppressed_self ?? 0}</dd></div>
                </dl>
                {monitor.checks.length > 0 && (
                  <ul className="diag-checks" aria-label="Recent detections">
                    {monitor.checks.map((c) => (
                      <li key={c.at} className={c.confirmed ? "ok" : "no"}>
                        <span>{c.confirmed ? "✓ woke" : "✗ ignored"}</span> heard “{c.heard || "…"}”
                      </li>
                    ))}
                  </ul>
                )}
                <p className="hint">
                  “Highest miss” is the top score that did not wake JARVIS: the further below the line, the
                  safer from false wake-ups. What speech recognition heard is shown only in this panel while it is open; it is not logged or saved.
                </p>
                <div className="row">
                  <button className="btn btn--ghost" onClick={() => voice.speakTest(SPEAKER_TEST_TEXT)}>
                    Speaker test
                  </button>
                  <span className="hint">
                    JARVIS reads look-alike phrases aloud. Pass: “Woke while JARVIS talked” stays 0.
                  </span>
                </div>
              </>
            )}
          </section>

          <section aria-labelledby="vd-lat">
            <h3 id="vd-lat">Last spoken request</h3>
            <dl className="kv kv--compact diag-grid">
              <div><dt>Recognition</dt><dd data-testid="diag-stt">{ms(latency.stt_ms)}{latency.audio_ms ? ` (${ms(latency.audio_ms)} audio)` : ""}</dd></div>
              <div><dt>Claude: first words</dt><dd data-testid="diag-first-token">{ms(latency.first_token_ms)}</dd></div>
              <div><dt>First audio sent</dt><dd>{ms(latency.first_audio_ms)}</dd></div>
              <div><dt>You stop talking → JARVIS speaks</dt><dd data-testid="diag-total">{ms(latency.total_ms)}</dd></div>
              <div><dt>Recognition device</dt><dd>{stt?.device ? `${stt.device === "cuda" ? "GPU" : "CPU"} (${stt.compute_type})` : "loading in the background"}</dd></div>
            </dl>
          </section>
        </div>
      </div>
    </div>
  );
}
