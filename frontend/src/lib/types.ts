export type CoreState = "offline" | "idle" | "processing" | "thinking" | "responding";

export interface Conversation {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count?: number;
}

export interface MessageMeta {
  model?: string;
  stop_reason?: string;
  input_tokens?: number | null;
  output_tokens?: number | null;
  cache_read_tokens?: number | null;
  latency_ms?: number;
  first_token_ms?: number | null;
  interrupted?: boolean;
}

export interface ChatMessage {
  id: number | string;
  conversation_id?: string;
  role: "user" | "assistant";
  content: string;
  meta: MessageMeta;
  created_at: string;
}

export interface ActivityEntry {
  id: number;
  ts: string;
  category: string;
  action: string;
  detail: string;
  status: string;
}

export interface Health {
  status: string;
  version: string;
  assistant: string;
  model: string;
  effort: string;
  llm_key_configured: boolean;
  uptime_s: number;
}

export type ServerEvent =
  | { type: "hello"; assistant: string; admin_title: string; model: string; llm_key_configured: boolean }
  | { type: "conversation"; conversation: Conversation }
  | { type: "user_message"; message: ChatMessage }
  | { type: "status"; state: "idle" | "processing" | "thinking" | "responding" }
  | { type: "delta"; text: string }
  | { type: "done"; message: ChatMessage }
  | { type: "cancelled" }
  | { type: "error"; message: string }
  | { type: "activity"; entry: ActivityEntry }
  | { type: "pong" };
