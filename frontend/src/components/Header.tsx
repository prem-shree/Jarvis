import { useEffect, useState } from "react";
import type { LinkState } from "../hooks/useJarvisSocket";
import type { MicState } from "../hooks/useVoice";

interface Props {
  link: LinkState;
  model: string | null;
  micState: MicState;
  onToggleMic: () => void;
  memoryOn?: boolean | null;
  onOpenMemory?: () => void;
}

export function Header({ link, model, micState, onToggleMic, memoryOn = null, onOpenMemory }: Props) {
  const micOpen = micState !== "off" && micState !== "error";
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const id = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(id);
  }, []);

  return (
    <header className="topbar">
      <div className="brand">
        <span className="brand__mark">J.A.R.V.I.S.</span>
        <span className="brand__sub">Just A Rather Very Intelligent System</span>
      </div>
      <div className="topbar__meta">
        {model && <span className="chip">{model}</span>}
        {onOpenMemory && (
          <button className={`chip memory-chip ${memoryOn ? "memory-chip--on" : ""}`} onClick={onOpenMemory}
            title="Memory panel (Ctrl+Shift+Y)">
            <span className="dot" />
            {memoryOn ? "Memory on" : "Memory off"}
          </button>
        )}
        <button
          className={`chip mic-chip ${micOpen ? "mic-chip--live" : ""}`}
          onClick={onToggleMic}
          aria-pressed={micOpen}
          title={micOpen ? "Microphone is ON: click to turn it off" : "Microphone is off: click to turn it on"}
        >
          <span className="dot" />
          {micOpen ? (micState === "paused" ? "Mic paused" : "Mic live") : "Mic off"}
        </button>
        <span className={`chip link link--${link}`}>
          <span className="dot" />
          {link === "online" ? "Link established" : link === "connecting" ? "Connecting…" : "Backend offline"}
        </span>
        <time className="clock" dateTime={now.toISOString()}>
          <span>{now.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</span>
          <small>{now.toLocaleDateString([], { weekday: "short", day: "2-digit", month: "short", year: "numeric" })}</small>
        </time>
      </div>
    </header>
  );
}
