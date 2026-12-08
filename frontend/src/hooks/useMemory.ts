import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, memoryApi } from "../lib/api";
import type { ForgetPreview, MemoryCounts, MemoryItem, MemoryPrefs, ServerEvent } from "../lib/types";

export const DEFAULT_MEMORY_PREFS: MemoryPrefs = {
  enabled: false,
  intro_seen: false,
  propose_inferred: true,
  session_summaries: true,
  context_budget_tokens: 800,
  pending_days: 30,
  digest_idle_minutes: 30,
  voice_confirm_deletions: false,
};

export type CardStatus = "open" | "working" | "deleted" | "cancelled" | "expired" | "closed";

export interface ForgetCardState {
  preview: ForgetPreview;
  status: CardStatus;
  /** The single voice window: open ("listening") or why it closed. */
  voice: { state: "listening" | "closed"; reason?: string; hint?: string } | null;
  message: string | null;
  changed: boolean;
}

export type ChatNote =
  | { id: string; kind: "saved"; memory: MemoryItem; undoId: string | null; undone?: boolean }
  | { id: string; kind: "updated"; memory: MemoryItem; undoId: string | null; undone?: boolean }
  | { id: string; kind: "proposed"; memory: MemoryItem; resolved?: "kept" | "discarded" }
  | { id: string; kind: "notice"; text: string }
  | { id: string; kind: "answer"; text: string; heard: string; via: "voice" | "typed" };

export interface UndoState {
  undoId: string;
  label: string;
  expiresAt: number;
}

let noteSeq = 0;
const nid = () => `n${++noteSeq}`;

/** Memory state for the UI: settings, counts, chat chips, deletion cards and undo. */
export function useMemory(send: (p: Record<string, unknown>) => boolean) {
  const [prefs, setPrefs] = useState<MemoryPrefs>(DEFAULT_MEMORY_PREFS);
  const [loaded, setLoaded] = useState(false);
  const [counts, setCounts] = useState<MemoryCounts | null>(null);
  const [cards, setCards] = useState<Record<string, ForgetCardState>>({});
  const [notes, setNotes] = useState<ChatNote[]>([]);
  const [undo, setUndo] = useState<UndoState | null>(null);
  const [version, setVersion] = useState(0);          // bumps when stored memories change
  const [error, setError] = useState<string | null>(null);
  const visibleRef = useRef<Record<string, Record<string, boolean>>>({});
  const sentVisibleRef = useRef<Record<string, boolean>>({});

  const refresh = useCallback(() => {
    memoryApi.settings().then((p) => { setPrefs(p); setLoaded(true); }).catch(() => {});
    memoryApi.list({ limit: 1 }).then((l) => setCounts(l.counts)).catch(() => {});
  }, []);

  useEffect(() => {
    refresh();
  }, [refresh]);

  const showUndo = useCallback((undoId: string | null | undefined, label: string, seconds = 10) => {
    if (undoId) setUndo({ undoId, label, expiresAt: Date.now() + seconds * 1000 });
  }, []);

  useEffect(() => {
    if (!undo) return;
    const t = window.setTimeout(() => setUndo((u) => (u && u.undoId === undo.undoId ? null : u)), Math.max(0, undo.expiresAt - Date.now()));
    return () => window.clearTimeout(t);
  }, [undo]);

  const patchCard = useCallback((id: string, patch: Partial<ForgetCardState>) => {
    setCards((cs) => (cs[id] ? { ...cs, [id]: { ...cs[id], ...patch } } : cs));
  }, []);

  const addCard = useCallback((preview: ForgetPreview, changed = false) => {
    setCards((cs) => ({
      ...cs,
      [preview.request_id]: {
        preview,
        status: "open",
        voice: cs[preview.request_id]?.voice ?? null,
        message: changed ? "The list changed since it was shown. Please check it again." : null,
        changed,
      },
    }));
  }, []);

  const handleEvent = useCallback(
    (e: ServerEvent): boolean => {
      switch (e.type) {
        case "memory_saved":
          setNotes((n) => [...n, { id: nid(), kind: "saved", memory: e.memory, undoId: e.undo_id }]);
          return true;
        case "memory_updated":
          setNotes((n) => [...n, { id: nid(), kind: "updated", memory: e.memory, undoId: e.undo_id }]);
          return true;
        case "memory_proposed":
          setNotes((n) => [...n, { id: nid(), kind: "proposed", memory: e.memory }]);
          return true;
        case "memory_notice":
          setNotes((n) => [...n, { id: nid(), kind: "notice", text: e.message }]);
          return true;
        case "memory_changed":
          setVersion((v) => v + 1);
          memoryApi.list({ limit: 1 }).then((l) => setCounts(l.counts)).catch(() => {});
          return true;
        case "memory_settings":
          setPrefs(e.settings);
          return true;
        case "memory_forget_request":
          // "changed" updates are broadcast: only refresh a card this window shows.
          if (!e.changed) addCard(e.request);
          else setCards((cs) => (cs[e.request.request_id]
            ? { ...cs, [e.request.request_id]: { ...cs[e.request.request_id], preview: e.request, status: "open", changed: true,
                message: "The list changed since it was shown. Please check it again." } }
            : cs));
          return true;
        case "memory_forget_closed":
          setCards((cs) => {
            const c = cs[e.request_id];
            if (!c) return cs;
            if (e.reason === "confirmed") {
              const { [e.request_id]: _gone, ...rest } = cs;
              return rest;
            }
            const status: CardStatus = e.reason === "expired" ? "expired" : "cancelled";
            const message = e.reason === "expired"
              ? "This confirmation expired. Nothing was deleted; ask again if you still want to."
              : "Cancelled. Nothing was deleted.";
            return { ...cs, [e.request_id]: { ...c, status, message, voice: null } };
          });
          return true;
        case "memory_forget_voice":
          patchCard(e.request_id, { voice: { state: e.state, reason: e.reason, hint: e.hint } });
          return true;
        case "memory_forget_answer": {
          const text = e.message ?? {
            deleted: `Deleted ${e.count ?? ""} item${e.count === 1 ? "" : "s"}.`,
            cancelled: "Cancelled. Nothing was deleted.",
            button_required: "I couldn't confirm that. Please use the Confirm or Cancel button on screen.",
            changed: "The list changed. Please review it on screen and use the button.",
            invalid: "That answer no longer counts. Nothing was deleted.",
            discarded: "The card was closed, so that answer was ignored. Nothing was deleted.",
          }[e.result];
          if (e.via === "typed" || e.result !== "discarded") {
            setNotes((n) => [...n, { id: nid(), kind: "answer", text, heard: e.heard, via: e.via }]);
          }
          if (e.result === "deleted") showUndo(e.undo_id, `Forgot ${e.count} item${e.count === 1 ? "" : "s"}`);
          return true;
        }
        case "memory_undo":
          showUndo(e.undo_id, e.label, e.expires_in);
          return true;
        case "hello":
          refresh();
          return false;              // App handles hello too
        default:
          return false;
      }
    },
    [addCard, patchCard, refresh, showUndo],
  );

  // ---------------------------------------------------------------- actions
  const fail = (err: unknown) => setError(err instanceof Error ? err.message : String(err));

  const updatePrefs = useCallback(async (patch: Partial<MemoryPrefs> & { voice_confirm_acknowledged?: boolean }) => {
    try {
      setPrefs(await memoryApi.updateSettings(patch));
      setError(null);
    } catch (err) {
      fail(err);
    }
  }, []);

  const confirmCard = useCallback(async (id: string, typed?: string) => {
    patchCard(id, { status: "working", message: null });
    try {
      const r = await memoryApi.confirm(id, typed);
      if (r.status === "changed" && r.request) {
        addCard(r.request, true);
        return;
      }
      setCards((cs) => {
        const { [id]: _gone, ...rest } = cs;
        return rest;
      });
      showUndo(r.undo_id, `Forgot ${r.count} item${r.count === 1 ? "" : "s"}`);
    } catch (err) {
      const reason = err instanceof ApiError && err.detail && typeof err.detail === "object"
        ? (err.detail as { reason?: string }).reason : undefined;
      if (reason === "typed") {
        patchCard(id, { status: "open", message: err instanceof Error ? err.message : String(err) });
        return;
      }
      patchCard(id, {
        status: reason === "expired" ? "expired" : "closed",
        message: err instanceof Error ? err.message : "This confirmation is no longer valid. Nothing was deleted.",
        voice: null,
      });
    }
  }, [addCard, patchCard, showUndo]);

  const cancelCard = useCallback(async (id: string) => {
    patchCard(id, { status: "cancelled", message: "Cancelled. Nothing was deleted.", voice: null });
    try {
      await memoryApi.cancel(id);
    } catch {
      /* already closed server-side: nothing was deleted either way */
    }
  }, [patchCard]);

  const dismissCard = useCallback((id: string) => {
    setCards((cs) => {
      const { [id]: _gone, ...rest } = cs;
      return rest;
    });
    delete visibleRef.current[id];
    delete sentVisibleRef.current[id];
  }, []);

  /** Ask to delete (panel). The card does the confirming. */
  const requestForget = useCallback(async (body: { ids?: number[]; about?: string; all?: boolean }) => {
    try {
      const r = await memoryApi.forget(body);
      if (r.request) addCard(r.request);
      else setError(r.message ?? "Nothing matches.");
      return r.request?.request_id ?? null;
    } catch (err) {
      fail(err);
      return null;
    }
  }, [addCard]);

  const runUndo = useCallback(async (undoId: string) => {
    try {
      await memoryApi.undo(undoId);
      setUndo((u) => (u?.undoId === undoId ? null : u));
      setNotes((ns) => ns.map((n) => ((n.kind === "saved" || n.kind === "updated") && n.undoId === undoId ? { ...n, undone: true } : n)));
    } catch (err) {
      fail(err);
    }
  }, []);

  /** Keep a suggestion, optionally with your own wording (your click is the approval). */
  const keepProposal = useCallback(async (noteId: string, memory: MemoryItem, content?: string) => {
    try {
      const r = await memoryApi.edit(memory.id, content === undefined ? { status: "active" } : { status: "active", content });
      setNotes((ns) => ns.map((n) => (n.id === noteId && n.kind === "proposed"
        ? { ...n, memory: { ...n.memory, content: r.memory.content }, resolved: "kept" } : n)));
    } catch (err) {
      fail(err);
    }
  }, []);

  const discardProposal = useCallback(async (noteId: string, memory: MemoryItem) => {
    try {
      const r = await memoryApi.discard(memory.id);
      setNotes((ns) => ns.map((n) => (n.id === noteId && n.kind === "proposed" ? { ...n, resolved: "discarded" } : n)));
      showUndo(r.undo_id, "Suggestion discarded");
    } catch (err) {
      fail(err);
    }
  }, [showUndo]);

  /**
   * A card instance (in the chat or the panel) reports whether it is really on
   * screen. The backend hears one aggregate per request: visible if any
   * instance is, and only when that changes.
   */
  const reportVisible = useCallback((requestId: string, instance: string, visible: boolean | null) => {
    const per = (visibleRef.current[requestId] ??= {});
    if (visible === null) delete per[instance];
    else per[instance] = visible;
    const any = Object.values(per).some(Boolean);
    if (sentVisibleRef.current[requestId] !== any) {
      sentVisibleRef.current[requestId] = any;
      send({ type: "forget_card_visible", request_id: requestId, visible: any });
    }
  }, [send]);

  /** Switching or leaving the session closes its chat cards (section 4.5f). */
  const leaveConversation = useCallback(() => {
    setNotes([]);
    setCards((cs) => {
      for (const [id, c] of Object.entries(cs)) {
        if (c.preview.origin === "chat" && (c.status === "open" || c.status === "working")) {
          memoryApi.cancel(id).catch(() => {});
        }
      }
      return Object.fromEntries(Object.entries(cs).filter(([, c]) => c.preview.origin !== "chat"));
    });
  }, []);

  return {
    prefs, loaded, counts, cards, notes, undo, version, error, setError,
    handleEvent, updatePrefs, confirmCard, cancelCard, dismissCard, requestForget, runUndo,
    keepProposal, discardProposal, reportVisible, leaveConversation, refresh,
  };
}

export type MemoryApi = ReturnType<typeof useMemory>;
