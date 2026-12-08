import { useState } from "react";
import type { ForgetCardState, MemoryApi } from "../hooks/useMemory";
import type { ForgetPreviewItem } from "../lib/types";

function when(iso: string) {
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleDateString([], { day: "numeric", month: "short" });
}

function Item({ m }: { m: ForgetPreviewItem }) {
  return (
    <li>
      <span className="forget-card__text">{m.content}</span>
      <small>
        {" "}({m.kind}{m.subject ? ` · ${m.subject}` : ""}{m.sensitive ? " · sensitive" : ""}
        {m.status === "pending" ? " · suggestion" : ""}{m.created_at ? ` · saved ${when(m.created_at)}` : ""})
      </small>
    </li>
  );
}

/**
 * A deletion confirmation card. Its Confirm button (primary) is the only way
 * to approve a deletion: nothing spoken or typed in the chat can. Confirm and
 * Cancel are always there while it is open.
 */
export function ForgetCard({ card, memory, where }: { card: ForgetCardState; memory: MemoryApi; where: string }) {
  const p = card.preview;
  const [typed, setTyped] = useState("");
  const open = card.status === "open" || card.status === "working";
  const n = p.memories.length + p.pending.length;

  const title = p.everything
    ? "Forget everything?"
    : `Forget ${n} ${n === 1 ? "memory" : "memories"}${p.about ? ` about “${p.about}”` : ""}?`;

  return (
    <div className={`forget-card forget-card--${card.status}`} role="alertdialog" aria-label={title}
      data-request={p.request_id} data-where={where}>
      <header>
        <strong>{title}</strong>
        <button className="icon-btn icon-btn--visible" aria-label="Close (nothing is deleted)" title="Close: nothing is deleted"
          onClick={() => (open ? memory.cancelCard(p.request_id) : memory.dismissCard(p.request_id))}>×</button>
      </header>
      {p.everything ? (
        <p>
          This deletes all {p.memories.length} memories, {p.pending.length} suggestions and {p.summaries.length} session
          summaries, with their edit history. It can't be undone. Conversations are kept.
        </p>
      ) : (
        <ul className="forget-card__list">
          {p.memories.map((m) => <Item key={m.id} m={m} />)}
          {p.pending.map((m) => <Item key={`p${m.id}`} m={m} />)}
        </ul>
      )}
      {!p.everything && (p.pending.length > 0 || p.summaries.length > 0) && (
        <p className="hint">
          Also affected:{p.pending.length ? ` ${p.pending.length} pending suggestion${p.pending.length === 1 ? "" : "s"} will be discarded.` : ""}
          {p.summaries.length ? ` ${p.summaries.length} session summar${p.summaries.length === 1 ? "y" : "ies"} will be rewritten or removed.` : ""}
        </p>
      )}
      <p className="hint">Conversations are <strong>not</strong> deleted.</p>
      {open && <p className="hint">Nothing is deleted unless you press the button below. Saying or typing “yes” doesn't confirm.</p>}
      {card.message && <p className={`forget-card__msg ${open ? "" : "forget-card__msg--final"}`}>{card.message}</p>}
      {open ? (
        <div className="forget-card__actions">
          {p.requires_typed && (
            <input aria-label={`Type ${p.requires_typed} to confirm`} placeholder={`Type ${p.requires_typed}`}
              value={typed} onChange={(e) => setTyped(e.target.value)} />
          )}
          <button className="btn btn--danger btn--primary" disabled={card.status === "working" || (!!p.requires_typed && typed !== p.requires_typed)}
            onClick={() => memory.confirmCard(p.request_id, p.requires_typed ? typed : undefined)}>
            {p.everything ? "Forget everything" : `Forget ${n}`}
          </button>
          <button className="btn" onClick={() => memory.cancelCard(p.request_id)}>Cancel</button>
        </div>
      ) : (
        <div className="forget-card__actions">
          <button className="btn btn--ghost" onClick={() => memory.dismissCard(p.request_id)}>Dismiss</button>
        </div>
      )}
    </div>
  );
}
