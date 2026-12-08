import type { MemoryApi } from "../hooks/useMemory";
import { ForgetCard } from "./ForgetCard";

/** Memory lines in the chat: saved / updated (with Undo), suggestions, notices, card answers and chat cards. */
export function MemoryNotes({ memory }: { memory: MemoryApi }) {
  const chatCards = Object.values(memory.cards).filter((c) => c.preview.origin === "chat");
  return (
    <>
      {memory.notes.map((n) => {
        switch (n.kind) {
          case "saved":
          case "updated":
            return (
              <div key={n.id} className={`mem-note mem-note--${n.kind}`} role="status">
                <span className="mem-note__icon" aria-hidden="true">◆</span>
                <span>{n.kind === "saved" ? "Saved to memory" : "Memory updated"}: <q>{n.memory.content}</q></span>
                {n.undone ? <span className="tag">undone</span> : n.undoId && (
                  <button className="btn btn--ghost" onClick={() => memory.runUndo(n.undoId!)}>Undo</button>
                )}
              </div>
            );
          case "proposed":
            return (
              <div key={n.id} className="mem-note mem-note--proposed">
                <span className="mem-note__icon" aria-hidden="true">◇</span>
                <span>
                  {n.memory.replaces ? "Update memory?" : "Remember this?"} <q>{n.memory.content}</q>
                  {n.memory.replaces && <small> (replaces <q>{n.memory.replaces.content}</q>)</small>}
                </span>
                {n.resolved ? <span className="tag">{n.resolved}</span> : (
                  <>
                    <button className="btn btn--ghost" onClick={() => memory.keepProposal(n.id, n.memory)}>Keep</button>
                    <button className="btn btn--ghost" onClick={() => memory.discardProposal(n.id, n.memory)}>Discard</button>
                  </>
                )}
              </div>
            );
          case "notice":
            return <div key={n.id} className="mem-note mem-note--notice" role="status">{n.text}</div>;
          case "answer":
            return (
              <div key={n.id} className="mem-note mem-note--answer" role="status">
                {n.heard && <span className="mem-note__heard">{n.via === "voice" ? "Heard" : "You"}: “{n.heard}”</span>}
                <span>{n.text}</span>
              </div>
            );
        }
      })}
      {chatCards.map((c) => <ForgetCard key={c.preview.request_id} card={c} memory={memory} where="chat" />)}
    </>
  );
}

export function UndoBar({ memory }: { memory: MemoryApi }) {
  const u = memory.undo;
  if (!u) return null;
  return (
    <div className="undo-bar" role="status">
      <span>{u.label}</span>
      <button className="btn btn--primary" onClick={() => memory.runUndo(u.undoId)}>Undo</button>
    </div>
  );
}
