import { useEffect, useState } from "react";
import type { LinkState } from "../hooks/useJarvisSocket";

interface Props {
  link: LinkState;
  model: string | null;
}

export function Header({ link, model }: Props) {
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
