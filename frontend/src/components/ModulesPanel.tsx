import { HudPanel } from "./HudPanel";

const MODULES: { name: string; phase: number; online?: boolean }[] = [
  { name: "AI reasoning core", phase: 1, online: true },
  { name: "Conversation store", phase: 1, online: true },
  { name: "Activity log", phase: 1, online: true },
  { name: "Voice I/O", phase: 2 },
  { name: "Wake word", phase: 3 },
  { name: "Long-term memory", phase: 4 },
  { name: "Computer control", phase: 5 },
  { name: "Web research", phase: 6 },
  { name: "System monitor", phase: 7 },
];

export function ModulesPanel({ llmReady }: { llmReady: boolean | null }) {
  return (
    <HudPanel title="Subsystems" className="modules">
      <ul className="module-list">
        {MODULES.map((m) => {
          const warn = m.phase === 1 && m.name.startsWith("AI") && llmReady === false;
          const cls = warn ? "warn" : m.online ? "on" : "off";
          return (
            <li key={m.name} className={`module--${cls}`}>
              <span className="dot" />
              <span>{m.name}</span>
              <span className="module__tag">{warn ? "NO API KEY" : m.online ? "ONLINE" : `PHASE ${m.phase}`}</span>
            </li>
          );
        })}
      </ul>
    </HudPanel>
  );
}
