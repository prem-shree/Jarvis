import { HudPanel } from "./HudPanel";

const MODULES: { name: string; phase: number; online?: boolean }[] = [
  { name: "AI reasoning core", phase: 1, online: true },
  { name: "Conversation store", phase: 1, online: true },
  { name: "Activity log", phase: 1, online: true },
  { name: "Speech recognition", phase: 2, online: true },
  { name: "Speech synthesis", phase: 2, online: true },
  { name: "Wake word", phase: 3 },
  { name: "Long-term memory", phase: 4 },
  { name: "Computer control", phase: 5 },
  { name: "Web research", phase: 6 },
  { name: "System monitor", phase: 7 },
];

interface Props {
  llmReady: boolean | null;
  sttReady: boolean | null;
  ttsReady: boolean | null;
}

export function ModulesPanel({ llmReady, sttReady, ttsReady }: Props) {
  return (
    <HudPanel title="Subsystems" className="modules">
      <ul className="module-list">
        {MODULES.map((m) => {
          const missing =
            (m.name.startsWith("AI") && llmReady === false) ||
            (m.name === "Speech recognition" && sttReady === false) ||
            (m.name === "Speech synthesis" && ttsReady === false);
          const warn = missing;
          const cls = warn ? "warn" : m.online ? "on" : "off";
          return (
            <li key={m.name} className={`module--${cls}`}>
              <span className="dot" />
              <span>{m.name}</span>
              <span className="module__tag">{warn ? (m.name.startsWith("AI") ? "NO API KEY" : "NO MODEL") : m.online ? "ONLINE" : `PHASE ${m.phase}`}</span>
            </li>
          );
        })}
      </ul>
    </HudPanel>
  );
}
