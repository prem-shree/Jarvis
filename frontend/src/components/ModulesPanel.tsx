import { HudPanel } from "./HudPanel";

const MODULES: { name: string; phase: number; online?: boolean }[] = [
  { name: "AI reasoning core", phase: 1, online: true },
  { name: "Conversation store", phase: 1, online: true },
  { name: "Activity log", phase: 1, online: true },
  { name: "Speech recognition", phase: 2, online: true },
  { name: "Speech synthesis", phase: 2, online: true },
  { name: "Wake word", phase: 3, online: true },
  { name: "Long-term memory", phase: 4, online: true },
  { name: "Computer control", phase: 5 },
  { name: "Web research", phase: 6 },
  { name: "System monitor", phase: 7 },
];

interface Props {
  llmReady: boolean | null;
  sttReady: boolean | null;
  ttsReady: boolean | null;
  wakeReady?: boolean | null;
  wakeOn?: boolean;
  sttDevice?: string | null;
  /** null: unknown; otherwise whether memory is on and how many memories are stored. */
  memory?: { enabled: boolean; count: number } | null;
  onOpenMemory?: () => void;
}

export function ModulesPanel({ llmReady, sttReady, ttsReady, wakeReady = null, wakeOn = true, sttDevice = null, memory = null, onOpenMemory }: Props) {
  return (
    <HudPanel title="Subsystems" className="modules">
      <ul className="module-list">
        {MODULES.map((m) => {
          const missing =
            (m.name.startsWith("AI") && llmReady === false) ||
            (m.name === "Speech recognition" && sttReady === false) ||
            (m.name === "Speech synthesis" && ttsReady === false) ||
            (m.name === "Wake word" && wakeOn && wakeReady === false);
          const warn = missing;
          const isMemory = m.name === "Long-term memory";
          const disabled = (m.name === "Wake word" && !wakeOn) || (isMemory && !!memory && !memory.enabled);
          const cls = warn ? "warn" : disabled ? "off" : m.online ? "on" : "off";
          let tag = warn ? (m.name.startsWith("AI") ? "NO API KEY" : "NO MODEL") : m.online ? "ONLINE" : `PHASE ${m.phase}`;
          if (!warn && disabled) tag = "OFF";
          if (!warn && m.name === "Speech recognition" && sttDevice) tag = sttDevice === "cuda" ? "ONLINE · GPU" : "ONLINE · CPU";
          if (isMemory && memory) tag = memory.enabled ? `ON · ${memory.count}` : "OFF";
          return (
            <li key={m.name} className={`module--${cls}`} data-module={isMemory ? "memory" : undefined}>
              <span className="dot" />
              {isMemory && onOpenMemory ? <button className="linklike" onClick={onOpenMemory}>{m.name}</button> : <span>{m.name}</span>}
              <span className="module__tag">{tag}</span>
            </li>
          );
        })}
      </ul>
    </HudPanel>
  );
}
