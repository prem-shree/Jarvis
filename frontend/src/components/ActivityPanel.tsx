import type { ActivityEntry } from "../lib/types";
import { HudPanel } from "./HudPanel";

export function ActivityPanel({ entries }: { entries: ActivityEntry[] }) {
  return (
    <HudPanel title="Activity Log" className="activity">
      {entries.length === 0 ? (
        <p className="empty">Nothing logged yet.</p>
      ) : (
        <ol className="activity-list">
          {entries.map((e) => (
            <li key={e.id} className={`activity--${e.status}`}>
              <time>{new Date(e.ts).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })}</time>
              <span className="activity__cat">{e.category}</span>
              <span className="activity__text">
                {e.action}
                {e.detail && <em> — {e.detail}</em>}
              </span>
            </li>
          ))}
        </ol>
      )}
    </HudPanel>
  );
}
