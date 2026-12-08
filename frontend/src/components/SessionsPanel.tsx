import type { Conversation } from "../lib/types";
import { HudPanel } from "./HudPanel";

interface Props {
  conversations: Conversation[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onNew: () => void;
  onDelete: (c: Conversation) => void;
}

export function SessionsPanel({ conversations, activeId, onSelect, onNew, onDelete }: Props) {
  return (
    <HudPanel
      title="Sessions"
      className="sessions"
      right={
        <button className="btn btn--ghost" onClick={onNew} title="Start a new session (Ctrl+Shift+N)">
          + New
        </button>
      }
    >
      {conversations.length === 0 ? (
        <p className="empty">No sessions yet.</p>
      ) : (
        <ul className="session-list">
          {conversations.map((c) => (
            <li key={c.id} className={c.id === activeId ? "active" : ""}>
              <button className="session-list__item" onClick={() => onSelect(c.id)} title={c.title}>
                <span className="session-list__title">{c.title}</span>
                <span className="session-list__time">{new Date(c.updated_at).toLocaleString([], { dateStyle: "short", timeStyle: "short" })}</span>
              </button>
              <button className="icon-btn" aria-label={`Delete session ${c.title}`} title="Delete" onClick={() => onDelete(c)}>
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
    </HudPanel>
  );
}
