import type { MessageMeta } from "../lib/types";
import { HudPanel } from "./HudPanel";

interface Props {
  rttMs: number | null;
  last: MessageMeta | null;
  sessionTokens: { input: number; output: number };
  uptimeS: number | null;
  effort: string | null;
}

function fmtMs(ms: number | null | undefined) {
  if (ms == null) return "—";
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

function fmtUptime(s: number | null) {
  if (s == null) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  return h ? `${h}h ${m}m` : `${m}m ${s % 60}s`;
}

export function TelemetryPanel({ rttMs, last, sessionTokens, uptimeS, effort }: Props) {
  const rows: [string, string][] = [
    ["Backend link", fmtMs(rttMs)],
    ["Backend uptime", fmtUptime(uptimeS)],
    ["Reasoning effort", effort ?? "—"],
    ["First token", fmtMs(last?.first_token_ms)],
    ["Last reply", fmtMs(last?.latency_ms)],
    ["Tokens (session)", `${sessionTokens.input.toLocaleString()} in · ${sessionTokens.output.toLocaleString()} out`],
  ];
  return (
    <HudPanel title="Telemetry" className="telemetry">
      <dl className="kv">
        {rows.map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
      <p className="note">CPU · GPU · RAM · thermals arrive with the system monitor (Phase 7).</p>
    </HudPanel>
  );
}
