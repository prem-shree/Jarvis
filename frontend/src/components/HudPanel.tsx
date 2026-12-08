import type { ReactNode } from "react";

interface Props {
  title: string;
  right?: ReactNode;
  className?: string;
  children: ReactNode;
}

/** Bracketed holographic panel frame used across the HUD. */
export function HudPanel({ title, right, className = "", children }: Props) {
  return (
    <section className={`hud-panel ${className}`}>
      <span className="corner tl" />
      <span className="corner tr" />
      <span className="corner bl" />
      <span className="corner br" />
      <header className="hud-panel__head">
        <h2>{title}</h2>
        {right}
      </header>
      <div className="hud-panel__body">{children}</div>
    </section>
  );
}
