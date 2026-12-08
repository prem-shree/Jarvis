import type {
  BackfillEstimate,
  ActivityEntry, ChatMessage, Conversation, ForgetPreview, Health, MemoryCounts, MemoryItem, MemoryKind,
  MemoryPrefs, MemoryRevision, SessionSummary, VoicePrefs, VoiceStatus,
} from "./types";

/** An API error with the server's message (FastAPI `detail`), safe to show. */
export class ApiError extends Error {
  constructor(public status: number, message: string, public detail?: unknown) {
    super(message);
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) {
    let detail: unknown;
    try {
      detail = (await res.json()).detail;
    } catch {
      detail = undefined;
    }
    const msg = typeof detail === "string" ? detail
      : detail && typeof detail === "object" && "message" in detail ? String((detail as { message: string }).message)
      : `${init?.method ?? "GET"} ${path} failed: ${res.status}`;
    throw new ApiError(res.status, msg, detail);
  }
  return (await res.json()) as T;
}

const json = (method: string, body?: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: body === undefined ? undefined : JSON.stringify(body),
});

export interface MemoryList {
  items: MemoryItem[];
  total: number;
  counts: MemoryCounts;
  enabled: boolean;
}

export const memoryApi = {
  list: (params: { q?: string; status?: "active" | "pending"; kind?: MemoryKind; origin?: MemoryItem["origin"]; sensitive?: boolean; limit?: number } = {}) => {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => v !== undefined && v !== "" && qs.set(k, String(v)));
    return request<MemoryList>(`/api/memory?${qs}`);
  },
  add: (body: { content: string; kind: MemoryKind; subject: string; sensitive: boolean; pinned: boolean }) =>
    request<MemoryItem>("/api/memory", json("POST", body)),
  edit: (id: number, patch: Partial<Pick<MemoryItem, "content" | "kind" | "subject" | "pinned" | "sensitive">> & { status?: "active" }) =>
    request<{ memory: MemoryItem; undo_id: string | null }>(`/api/memory/${id}`, json("PATCH", patch)),
  discard: (id: number) => request<{ discarded: number; undo_id: string }>(`/api/memory/${id}/discard`, json("POST")),
  revisions: (id: number) => request<MemoryRevision[]>(`/api/memory/${id}/revisions`),
  revert: (id: number, rev: number) =>
    request<{ memory: MemoryItem; undo_id: string | null }>(`/api/memory/${id}/revisions/${rev}/revert`, json("POST")),
  deleteHistory: (id: number) => request<{ deleted_revisions: number }>(`/api/memory/${id}/revisions`, json("DELETE")),
  forget: (body: { ids?: number[]; about?: string; all?: boolean }) =>
    request<{ request: ForgetPreview | null; message?: string }>("/api/memory/forget", json("POST", body)),
  confirm: (requestId: string, typed?: string) =>
    request<{ status: "deleted" | "changed"; count?: number; undo_id?: string | null; request?: ForgetPreview }>(
      `/api/memory/forget/${requestId}/confirm`, json("POST", typed ? { typed } : {})),
  cancel: (requestId: string) => request<{ cancelled: boolean }>(`/api/memory/forget/${requestId}/cancel`, json("POST")),
  undo: (undoId: string) => request<{ status: string }>(`/api/memory/undo/${undoId}`, json("POST")),
  summaries: () => request<SessionSummary[]>("/api/memory/summaries"),
  editSummary: (conversationId: string, patch: { excluded?: boolean; summary?: string }) =>
    request<SessionSummary>(`/api/memory/summaries/${encodeURIComponent(conversationId)}`, json("PATCH", patch)),
  backfill: (sessions: number, confirm: boolean) =>
    request<BackfillEstimate>("/api/memory/summaries/backfill", json("POST", { sessions, confirm })),
  deleteSummary: (conversationId: string) =>
    request<{ deleted: string; undo_id: string }>(`/api/memory/summaries/${encodeURIComponent(conversationId)}`, json("DELETE")),
  settings: () => request<MemoryPrefs>("/api/memory/settings"),
  updateSettings: (patch: Partial<MemoryPrefs> & { voice_confirm_acknowledged?: boolean }) =>
    request<MemoryPrefs>("/api/memory/settings", json("PUT", patch)),
  exportUrl: (opts: { revisions?: boolean } = {}) => `/api/memory/export?revisions=${opts.revisions ? "true" : "false"}`,
};

export const api = {
  health: () => request<Health>("/api/health"),
  conversations: () => request<Conversation[]>("/api/conversations"),
  messages: (id: string) => request<ChatMessage[]>(`/api/conversations/${encodeURIComponent(id)}/messages`),
  deleteConversation: (id: string) =>
    request<{ deleted: string }>(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  activity: (limit = 60) => request<ActivityEntry[]>(`/api/activity?limit=${limit}`),
  voiceStatus: () => request<VoiceStatus>("/api/voice/status"),
  voiceSettings: () => request<VoicePrefs>("/api/voice/settings"),
  updateVoiceSettings: (patch: Partial<VoicePrefs>) =>
    request<VoicePrefs>("/api/voice/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(patch),
    }),
};
