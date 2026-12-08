export type CoreState =
  | "offline"
  | "idle"
  | "listening"
  | "hearing"
  | "processing"
  | "thinking"
  | "responding"
  | "speaking";

export interface VoicePrefs {
  voice: string;
  speed: number;
  volume: number;
  mic_device_id: string;
  speak_replies: boolean;
  speak_typed: boolean;
  end_silence_ms: number;
  retain_audio: boolean;
}

export interface VoiceInfo {
  id: string;
  name: string;
  language: string;
  region: string;
  quality: string;
  sample_rate: number;
}

export interface VoiceStatus {
  stt: { model: string; installed: boolean; loaded: boolean; error: string | null };
  tts: { installed: boolean; voices: VoiceInfo[]; active_voice: string | null };
  models_dir: string;
  local_only: boolean;
  retain_audio: boolean;
}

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
  | { type: "pong" }
  | { type: "voice_state"; listening: boolean; loading: boolean }
  | { type: "voice_error"; component: "mic" | "stt" | "tts" | "vad"; message: string }
  | { type: "vad"; event: "speech_start" | "speech_end"; utterance: number; reason?: string }
  | { type: "transcript"; utterance: number; text: string; final: boolean }
  | { type: "tts_start"; speech_id: number; sample_rate: number; voice: string }
  | { type: "tts_end"; speech_id: number }
  | { type: "tts_stop"; speech_id: number }
  | { type: "voice_settings"; settings: VoicePrefs };
