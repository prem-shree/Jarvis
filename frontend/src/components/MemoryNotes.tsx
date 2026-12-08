import { useState } from "react";
import type { MemoryApi } from "../hooks/useMemory";
import { memoryApi } from "../lib/api";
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
                <SavedText memory={memory} id={n.memory.id} label={n.kind === "saved" ? "Saved to memory" : "Memory updated"}
                  content={n.memory.content} editable={!n.undone} />
                {n.undone ? <span className="tag">undone</span> : n.undoId && (
                  <button className="btn btn--ghost" onClick={() => memory.runUndo(n.undoId!)}>Undo</button>
                )}
              </div>
            );
          case "proposed":
            return <Proposal key={n.id} memory={memory} note={n} />;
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

/** "Saved to memory: … · Edit": edits go through the same API as the panel (kept in the memory's history, with undo). */
function SavedText({ memory, id, label, content, editable }: {
  memory: MemoryApi; id: number; label: string; content: string; editable: boolean;
}) {
  const [text, setText] = useState(content);
  const [draft, setDraft] = useState<string | null>(null);
  if (draft !== null) {
    const save = async () => {
      try {
        const r = await memoryApi.edit(id, { content: draft });
        setText(r.memory.content);
        if (r.undo_id) memory.handleEvent({ type: "memory_undo", undo_id: r.undo_id, label: "Updated", expires_in: 10 });
        setDraft(null);
      } catch (err) {
        memory.setError(err instanceof Error ? err.message : String(err));
      }
    };
    return (
      <span className="mem-note__edit">
        <input aria-label="Edit memory" value={draft} maxLength={500} onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => { if (e.key === "Enter") void save(); if (e.key === "Escape") setDraft(null); }} autoFocus />
        <button className="btn btn--primary" disabled={!draft.trim()} onClick={() => void save()}>Save</button>
        <button className="btn btn--ghost" onClick={() => setDraft(null)}>Cancel</button>
      </span>
    );
  }
  return (
    <>
      <span>{label}: <q>{text}</q></span>
      {editable && <button className="btn btn--ghost" onClick={() => setDraft(text)}>Edit</button>}
    </>
  );
}

type ProposedNote = Extract<MemoryApi["notes"][number], { kind: "proposed" }>;

/** A suggestion in the chat: Keep, Edit (then keep with your wording) or Discard. Never spoken. */
function Proposal({ memory, note: n }: { memory: MemoryApi; note: ProposedNote }) {
  const [draft, setDraft] = useState<string | null>(null);
  const keepEdited = () => { if (draft?.trim()) { void memory.keepProposal(n.id, n.memory, draft.trim()); setDraft(null); } };
  return (
    <div className="mem-note mem-note--proposed">
      <span className="mem-note__icon" aria-hidden="true">◇</span>
      {draft !== null ? (
        <span className="mem-note__edit">
          <input aria-label="Edit suggestion" value={draft} maxLength={500} onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") keepEdited(); if (e.key === "Escape") setDraft(null); }} autoFocus />
          <button className="btn btn--primary" disabled={!draft.trim()} onClick={keepEdited}>Keep</button>
          <button className="btn btn--ghost" onClick={() => setDraft(null)}>Cancel</button>
        </span>
      ) : (
        <>
          <span>
            {n.memory.replaces ? "Update memory?" : "Remember this?"} <q>{n.memory.content}</q>
            {n.memory.replaces && <small> (replaces <q>{n.memory.replaces.content}</q>)</small>}
          </span>
          {n.resolved ? <span className="tag">{n.resolved}</span> : (
            <>
              <button className="btn btn--ghost" onClick={() => memory.keepProposal(n.id, n.memory)}>Keep</button>
              <button className="btn btn--ghost" onClick={() => setDraft(n.memory.content)}>Edit</button>
              <button className="btn btn--ghost" onClick={() => memory.discardProposal(n.id, n.memory)}>Discard</button>
            </>
          )}
        </>
      )}
    </div>
  );
}
