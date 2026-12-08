import type { ActivityEntry, ChatMessage, Conversation, Health } from "./types";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, init);
  if (!res.ok) throw new Error(`${init?.method ?? "GET"} ${path} failed: ${res.status}`);
  return (await res.json()) as T;
}

export const api = {
  health: () => request<Health>("/api/health"),
  conversations: () => request<Conversation[]>("/api/conversations"),
  messages: (id: string) => request<ChatMessage[]>(`/api/conversations/${encodeURIComponent(id)}/messages`),
  deleteConversation: (id: string) =>
    request<{ deleted: string }>(`/api/conversations/${encodeURIComponent(id)}`, { method: "DELETE" }),
  activity: (limit = 60) => request<ActivityEntry[]>(`/api/activity?limit=${limit}`),
};
