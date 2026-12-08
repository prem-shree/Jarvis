import { useCallback, useEffect, useRef, useState } from "react";
import type { MemoryApi } from "../hooks/useMemory";
import { memoryApi } from "../lib/api";
import type { BackfillEstimate, MemoryItem, MemoryKind, MemoryRevision, SessionSummary } from "../lib/types";
import { ForgetCard } from "./ForgetCard";

const KINDS: MemoryKind[] = ["profile", "preference", "person", "project", "routine", "fact"];
type Tab = "memories" | "pending" | "summaries";

export function MemoryIntro({ memory, onClose }: { memory: MemoryApi; onClose?: () => void }) {
  return (
    <div className="mem-intro" role="region" aria-label="About memory">
      <h3>Long-term memory is off</h3>
      <ul>
        <li><strong>What is stored, and where:</strong> short statements about you (preferences, people, projects), kept on this computer in <code>data/jarvis.db</code>.</li>
        <li><strong>What is sent to Claude:</strong> only the memories relevant to each message. Under each reply, “Used N memories” shows exactly which.</li>
        <li><strong>Saving:</strong> when you say “remember …” it is saved at once (with Undo). Things JARVIS notices on its own are only suggestions until you keep them.</li>
        <li><strong>Deleting always asks first:</strong> you see the full list and confirm. You get 10 seconds to undo.</li>
        <li><strong>Never stored:</strong> passwords, PINs, keys, card numbers or other credentials.</li>
        <li><strong>Your control:</strong> view, edit, export or delete everything here. Turning memory off stops it at once and deletes nothing.</li>
      </ul>
      <div className="row">
        <button className="btn btn--primary" onClick={() => memory.updatePrefs({ enabled: true, intro_seen: true })}>Turn memory on</button>
        <button className="btn" onClick={() => { void memory.updatePrefs({ intro_seen: true }); onClose?.(); }}>Not now</button>
      </div>
    </div>
  );
}

function History({ m, memory }: { m: MemoryItem; memory: MemoryApi }) {
  const [revs, setRevs] = useState<MemoryRevision[] | null>(null);
  const load = useCallback(() => memoryApi.revisions(m.id).then(setRevs).catch(() => setRevs([])), [m.id]);
  useEffect(() => { void load(); }, [load, m.updated_at]);
  if (!revs) return <p className="hint">Loading history…</p>;
  if (!revs.length) return <p className="hint">No earlier versions.</p>;
  return (
    <div className="mem-history">
      <ul>
        {revs.map((r) => (
          <li key={r.id}>
            <span>{r.content}</span> <small>({new Date(r.changed_at).toLocaleString()})</small>
            <button className="btn btn--ghost" onClick={async () => {
              const res = await memoryApi.revert(m.id, r.id);
              if (res.undo_id) memory.handleEvent({ type: "memory_undo", undo_id: res.undo_id, label: "Reverted", expires_in: 10 });
            }}>Revert</button>
          </li>
        ))}
      </ul>
      <button className="btn btn--ghost" onClick={async () => { await memoryApi.deleteHistory(m.id); await load(); }}>
        Delete history
      </button>
    </div>
  );
}

function Row({ m, memory, selected, onSelect }: { m: MemoryItem; memory: MemoryApi; selected: boolean; onSelect: (on: boolean) => void }) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(m.content);
  const [subject, setSubject] = useState(m.subject);
  const [kind, setKind] = useState<MemoryKind>(m.kind);
  const [showHistory, setShowHistory] = useState(false);
  const pending = m.status === "pending";

  const save = async () => {
    try {
      const r = await memoryApi.edit(m.id, { content: draft, subject, kind, ...(pending ? { status: "active" as const } : {}) });
      if (r.undo_id) memory.handleEvent({ type: "memory_undo", undo_id: r.undo_id, label: "Updated", expires_in: 10 });
      setEditing(false);
    } catch (err) {
      memory.setError(err instanceof Error ? err.message : String(err));
    }
  };
  const flag = async (patch: { pinned?: boolean; sensitive?: boolean }) => {
    try {
      await memoryApi.edit(m.id, patch);
    } catch (err) {
      memory.setError(err instanceof Error ? err.message : String(err));
    }
  };

  return (
    <li className={`mem-row ${m.sensitive ? "mem-row--sensitive" : ""}`} data-id={m.id}>
      {!pending && <input type="checkbox" aria-label="Select" checked={selected} onChange={(e) => onSelect(e.target.checked)} />}
      <div className="mem-row__main">
        {editing ? (
          <div className="mem-edit">
            <textarea aria-label="Memory text" value={draft} maxLength={500} onChange={(e) => setDraft(e.target.value)} />
            <div className="row">
              <input aria-label="Subject" placeholder="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} />
              <select aria-label="Kind" value={kind} onChange={(e) => setKind(e.target.value as MemoryKind)}>
                {KINDS.map((k) => <option key={k}>{k}</option>)}
              </select>
              <button className="btn btn--primary" onClick={save}>{pending ? "Save and keep" : "Save"}</button>
              <button className="btn btn--ghost" onClick={() => setEditing(false)}>Cancel</button>
            </div>
          </div>
        ) : (
          <p className="mem-row__text">{m.content}</p>
        )}
        <small className="mem-row__meta">
          {m.kind}{m.subject ? ` · ${m.subject}` : ""} · {m.origin}
          {m.pinned ? " · pinned" : ""}{m.sensitive ? " · sensitive" : ""}
          {m.use_count ? ` · used ${m.use_count}×` : ""}
          {pending && m.expires_at ? ` · expires ${new Date(m.expires_at).toLocaleDateString()}` : ""}
          {m.replaces_id ? ` · replaces #${m.replaces_id}` : ""}
        </small>
        {showHistory && <History m={m} memory={memory} />}
      </div>
      <div className="mem-row__actions">
        {pending ? (
          <>
            <button className="btn btn--ghost" onClick={async () => { try { await memoryApi.edit(m.id, { status: "active" }); } catch (err) { memory.setError(String((err as Error).message)); } }}
              disabled={!memory.prefs.enabled} title={memory.prefs.enabled ? "" : "Turn memory on to keep suggestions"}>Keep</button>
            <button className="btn btn--ghost" onClick={() => setEditing(true)}>Edit</button>
            <button className="btn btn--ghost" onClick={async () => {
              const r = await memoryApi.discard(m.id);
              memory.handleEvent({ type: "memory_undo", undo_id: r.undo_id, label: "Suggestion discarded", expires_in: 10 });
            }}>Discard</button>
          </>
        ) : (
          <>
            <button className="btn btn--ghost" onClick={() => setEditing(true)}>Edit</button>
            <button className="btn btn--ghost" aria-pressed={m.pinned} onClick={() => flag({ pinned: !m.pinned })}
              title="Pinned memories are given with every message">{m.pinned ? "Unpin" : "Pin"}</button>
            <button className="btn btn--ghost" aria-pressed={m.sensitive} onClick={() => flag({ sensitive: !m.sensitive })}
              title="Sensitive memories are used only when you name their subject">{m.sensitive ? "Not sensitive" : "Sensitive"}</button>
            <button className="btn btn--ghost" onClick={() => setShowHistory((v) => !v)}>History</button>
            <button className="btn btn--ghost btn--danger" onClick={() => memory.requestForget({ ids: [m.id] })}>Delete</button>
          </>
        )}
      </div>
    </li>
  );
}

function AddForm({ memory }: { memory: MemoryApi }) {
  const [content, setContent] = useState("");
  const [subject, setSubject] = useState("");
  const [kind, setKind] = useState<MemoryKind>("fact");
  const [sensitive, setSensitive] = useState(false);
  const add = async () => {
    try {
      await memoryApi.add({ content, subject, kind, sensitive, pinned: false });
      setContent("");
      setSubject("");
      memory.setError(null);
    } catch (err) {
      memory.setError(err instanceof Error ? err.message : String(err));
    }
  };
  return (
    <div className="mem-add">
      <input aria-label="New memory" placeholder={memory.prefs.enabled ? "Add a memory, e.g. “Takes coffee black.”" : "Turn memory on to add memories"}
        value={content} maxLength={500} disabled={!memory.prefs.enabled} onChange={(e) => setContent(e.target.value)}
        onKeyDown={(e) => e.key === "Enter" && content.trim() && void add()} />
      <input aria-label="Subject" placeholder="Subject" value={subject} disabled={!memory.prefs.enabled} onChange={(e) => setSubject(e.target.value)} />
      <select aria-label="Kind" value={kind} disabled={!memory.prefs.enabled} onChange={(e) => setKind(e.target.value as MemoryKind)}>
        {KINDS.map((k) => <option key={k}>{k}</option>)}
      </select>
      <label className="inline"><input type="checkbox" checked={sensitive} disabled={!memory.prefs.enabled} onChange={(e) => setSensitive(e.target.checked)} /> sensitive</label>
      <button className="btn btn--primary" disabled={!memory.prefs.enabled || !content.trim()} onClick={add}>Add</button>
    </div>
  );
}

/** The optional "summarise my last N sessions" (nothing is summarised retroactively otherwise). */
function Backfill({ memory }: { memory: MemoryApi }) {
  const [n, setN] = useState(5);
  const [est, setEst] = useState<BackfillEstimate | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const on = !!memory.prefs?.enabled && !!memory.prefs?.session_summaries;
  const plural = (k: number) => (k === 1 ? "" : "s");
  const money = (c: number) => "$" + c.toFixed(c < 0.01 ? 4 : 2);
  return (
    <div className="mem-backfill">
      <p className="hint">
        Earlier sessions are not summarised automatically. You can summarise recent ones here; you'll see an
        estimate first. Each is a request to the summary model containing that session's messages.
      </p>
      <div className="row">
        <label>Last <input type="number" min={1} max={50} value={n} aria-label="Sessions to summarise"
          onChange={(e) => { setN(Math.max(1, Math.min(50, Number(e.target.value) || 1))); setEst(null); }} /> sessions</label>
        <button className="btn" disabled={!on} onClick={async () => {
          setMsg(null);
          try { setEst(await memoryApi.backfill(n, false)); } catch (err) { setMsg(err instanceof Error ? err.message : String(err)); }
        }}>Estimate</button>
      </div>
      {!on && <p className="hint">Turn on memory and session summaries to use this.</p>}
      {est && (
        <div className="mem-backfill__est" role="status">
          {est.sessions === 0 ? <p>No sessions without a summary.</p> : (
            <>
              <p>
                {est.sessions} session{plural(est.sessions)} · about {(est.input_tokens / 1000).toFixed(1)}k tokens
                {est.cost_usd !== null ? ` · about ${money(est.cost_usd)}` : ""} with {est.model}
              </p>
              <ul>{est.titles.map((t, i) => <li key={i}>{t}</li>)}</ul>
              <div className="row">
                <button className="btn btn--primary" onClick={async () => {
                  try {
                    const r = await memoryApi.backfill(n, true);
                    setMsg(`Summarising ${r.sessions} session${plural(r.sessions)} in the background.`);
                  } catch (err) { setMsg(err instanceof Error ? err.message : String(err)); }
                  setEst(null);
                }}>Summarise {est.sessions} session{plural(est.sessions)}</button>
                <button className="btn btn--ghost" onClick={() => setEst(null)}>Cancel</button>
              </div>
            </>
          )}
        </div>
      )}
      {msg && <p className="hint" role="status">{msg}</p>}
    </div>
  );
}

function Summaries({ memory }: { memory: MemoryApi }) {
  return (
    <>
      <Backfill memory={memory} />
      <SummaryList memory={memory} />
    </>
  );
}

function SummaryList({ memory }: { memory: MemoryApi }) {
  const [items, setItems] = useState<SessionSummary[] | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");
  const load = useCallback(() => memoryApi.summaries().then(setItems).catch(() => setItems([])), []);
  useEffect(() => { void load(); }, [load, memory.version]);
  if (!items) return <p className="hint">Loading…</p>;
  if (!items.length) return <p className="hint">No session summaries yet. While memory is on, JARVIS writes a short summary of each session once it goes idle.</p>;
  return (
    <ul className="mem-list">
      {items.map((s) => (
        <li key={s.conversation_id} className="mem-row">
          <div className="mem-row__main">
            <strong>{s.digest?.title || s.conversation_title || "Session"}</strong>
            {editing === s.conversation_id ? (
              <div className="mem-edit">
                <textarea aria-label="Summary" value={draft} onChange={(e) => setDraft(e.target.value)} />
                <div className="row">
                  <button className="btn btn--primary" onClick={async () => { await memoryApi.editSummary(s.conversation_id, { summary: draft }); setEditing(null); await load(); }}>Save</button>
                  <button className="btn btn--ghost" onClick={() => setEditing(null)}>Cancel</button>
                </div>
              </div>
            ) : (
              <p className="mem-row__text">{s.digest?.summary || s.rolling || "(no digest yet)"}</p>
            )}
            <small className="mem-row__meta">{new Date(s.updated_at).toLocaleString()}{s.model ? ` · ${s.model}` : ""}{s.excluded ? " · not used" : ""}</small>
          </div>
          <div className="mem-row__actions">
            {s.digest && <button className="btn btn--ghost" onClick={() => { setEditing(s.conversation_id); setDraft(s.digest?.summary ?? ""); }}>Edit</button>}
            <button className="btn btn--ghost" aria-pressed={s.excluded} onClick={async () => { await memoryApi.editSummary(s.conversation_id, { excluded: !s.excluded }); await load(); }}>
              {s.excluded ? "Use this session" : "Don't use this session"}
            </button>
            <button className="btn btn--ghost btn--danger" onClick={async () => {
              if (!window.confirm("Delete this summary? The conversation itself is kept.")) return;
              const r = await memoryApi.deleteSummary(s.conversation_id);
              memory.handleEvent({ type: "memory_undo", undo_id: r.undo_id, label: "Summary deleted", expires_in: 10 });
              await load();
            }}>Delete</button>
          </div>
        </li>
      ))}
    </ul>
  );
}

export function MemoryPanel({ memory, onClose }: { memory: MemoryApi; onClose: () => void }) {
  const [tab, setTab] = useState<Tab>("memories");
  const [q, setQ] = useState("");
  const [kind, setKind] = useState<MemoryKind | "">("");
  const [origin, setOrigin] = useState<MemoryItem["origin"] | "">("");
  const [sens, setSens] = useState<"" | "yes" | "no">("");
  const [items, setItems] = useState<MemoryItem[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const dialogRef = useRef<HTMLDivElement>(null);
  const { prefs, counts } = memory;
  const panelCards = Object.values(memory.cards).filter((c) => c.preview.origin === "panel" || c.status === "open");

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  useEffect(() => {
    if (tab === "summaries") return;
    const t = window.setTimeout(() => {
      memoryApi.list({
        q: q || undefined, kind: kind || undefined, origin: origin || undefined,
        sensitive: sens === "" ? undefined : sens === "yes",
        status: tab === "pending" ? "pending" : "active", limit: 500,
      }).then((l) => setItems(l.items)).catch(() => setItems([]));
    }, 150);
    return () => window.clearTimeout(t);
  }, [tab, q, kind, origin, sens, memory.version]);

  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && onClose()}>
      <div className="modal modal--wide hud-panel memory-panel" role="dialog" aria-modal="true" aria-labelledby="mp-title" ref={dialogRef}>
        <span className="corner tl" /><span className="corner tr" /><span className="corner bl" /><span className="corner br" />
        <header className="hud-panel__head">
          <h2 id="mp-title">Memory</h2>
          <label className="switch" title="Off: nothing is remembered, retrieved or summarised. Nothing is deleted.">
            <input type="checkbox" role="switch" aria-label="Memory on" checked={prefs.enabled}
              onChange={(e) => memory.updatePrefs({ enabled: e.target.checked, intro_seen: true })} />
            <span>{prefs.enabled ? "ON" : "OFF"}</span>
          </label>
          <button className="icon-btn icon-btn--visible" onClick={onClose} aria-label="Close">×</button>
        </header>
        <div className="hud-panel__body">
          {!prefs.enabled && !prefs.intro_seen && <MemoryIntro memory={memory} />}
          {!prefs.enabled && prefs.intro_seen && (
            <p className="hint">Memory is off: nothing new is remembered or sent. What's stored stays here for you to view, edit, export or delete.</p>
          )}
          {memory.error && <div className="alert" role="alert">{memory.error} <button className="btn btn--ghost" onClick={() => memory.setError(null)}>OK</button></div>}
          {panelCards.map((c) => <ForgetCard key={c.preview.request_id} card={c} memory={memory} where="panel" />)}
          <nav className="tabs" role="tablist">
            <button role="tab" aria-selected={tab === "memories"} onClick={() => setTab("memories")}>Memories <span className="badge">{counts?.active ?? 0}</span></button>
            <button role="tab" aria-selected={tab === "pending"} onClick={() => setTab("pending")}>Pending <span className="badge">{counts?.pending ?? 0}</span></button>
            <button role="tab" aria-selected={tab === "summaries"} onClick={() => setTab("summaries")}>Summaries <span className="badge">{counts?.summaries ?? 0}</span></button>
          </nav>
          {tab === "summaries" ? <Summaries memory={memory} /> : (
            <>
              {tab === "memories" && <AddForm memory={memory} />}
              <div className="mem-filters">
                <input type="search" aria-label="Search memories" placeholder="Search…" value={q} onChange={(e) => setQ(e.target.value)} />
                <select aria-label="Filter by kind" value={kind} onChange={(e) => setKind(e.target.value as MemoryKind | "")}>
                  <option value="">All kinds</option>
                  {KINDS.map((k) => <option key={k}>{k}</option>)}
                </select>
                <select aria-label="Filter by origin" value={origin} onChange={(e) => setOrigin(e.target.value as MemoryItem["origin"] | "")}>
                  <option value="">Any origin</option>
                  <option value="explicit">You asked</option>
                  <option value="inferred">Suggested</option>
                  <option value="manual">Added here</option>
                </select>
                <select aria-label="Filter by sensitive" value={sens} onChange={(e) => setSens(e.target.value as "" | "yes" | "no")}>
                  <option value="">Sensitive or not</option>
                  <option value="yes">Sensitive only</option>
                  <option value="no">Not sensitive</option>
                </select>
                {tab === "memories" && selected.size > 0 && (
                  <button className="btn btn--danger" onClick={async () => { await memory.requestForget({ ids: [...selected] }); setSelected(new Set()); }}>
                    Delete {selected.size} selected
                  </button>
                )}
              </div>
              {items.length === 0 ? (
                <p className="hint">{tab === "pending" ? "No suggestions waiting. Suggestions you don't review expire after " + prefs.pending_days + " days." : q ? "No memories match." : "No memories yet."}</p>
              ) : (
                <ul className="mem-list">
                  {items.map((m) => (
                    <Row key={m.id} m={m} memory={memory} selected={selected.has(m.id)}
                      onSelect={(on) => setSelected((s) => { const n = new Set(s); if (on) n.add(m.id); else n.delete(m.id); return n; })} />
                  ))}
                </ul>
              )}
            </>
          )}
        </div>
        <footer className="memory-panel__foot">
          <span>{counts ? `${counts.active} memories · ${counts.pending} pending · ${counts.summaries} summaries` : ""}</span>
          <a className="btn btn--ghost" href={memoryApi.exportUrl()} download>Export</a>
          <button className="btn btn--ghost btn--danger" onClick={() => memory.requestForget({ all: true })}>Forget everything…</button>
        </footer>
      </div>
    </div>
  );
}

/** "Used N memories" under a reply: exactly which memories it was given. */
export function UsedMemories({ ids, digests }: { ids?: number[]; digests?: string[] }) {
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<MemoryItem[] | null>(null);
  const n = ids?.length ?? 0;
  const d = digests?.length ?? 0;
  if (!n && !d) return null;
  const toggle = async () => {
    setOpen((v) => !v);
    if (!items) {
      const l = await memoryApi.list({ limit: 1000 }).catch(() => null);
      setItems(l ? l.items.filter((m) => ids?.includes(m.id)) : []);
    }
  };
  return (
    <div className="used-mem">
      <button className="linklike" onClick={toggle} aria-expanded={open}>
        Used {n} {n === 1 ? "memory" : "memories"}{d ? ` and ${d} earlier session${d === 1 ? "" : "s"}` : ""}
      </button>
      {open && items && (
        <ul>
          {(ids ?? []).map((id) => {
            const m = items.find((x) => x.id === id);
            return <li key={id}>{m ? m.content : "(no longer stored)"}</li>;
          })}
        </ul>
      )}
    </div>
  );
}
