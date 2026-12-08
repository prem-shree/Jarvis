export type CoreState =
  | "offline"
  | "idle"
  | "armed"
  | "listening"
  | "hearing"
  | "processing"
  | "thinking"
  | "responding"
  | "speaking";

export type VoiceMode = "manual" | "wake";
/** off: mic closed · listening: manual mode · armed: waiting for the wake word · awake: taking a request */
export type VoicePhase = "off" | "listening" | "armed" | "awake";

export interface VoicePrefs {
  voice: string;
  speed: number;
  volume: number;
  mic_device_id: string;
  speak_replies: boolean;
  speak_typed: boolean;
  end_silence_ms: number;
  retain_audio: boolean;
  activation: "wake_word" | "manual";
  wake_model: string;
  wake_sensitivity: number;
  followup_s: number;
  wake_chime: boolean;
  interrupt_on_speech: boolean;
  wake_autostart: boolean;
}

export interface WakeModelInfo {
  id: string;
  label: string;
  builtin: boolean;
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
  stt: {
    model: string;
    installed: boolean;
    loaded: boolean;
    error: string | null;
    device: string | null;
    compute_type: string | null;
    requested_device: string | null;
    device_note: string | null;
  };
  tts: { installed: boolean; voices: VoiceInfo[]; active_voice: string | null };
  wake: {
    installed: boolean;
    models: WakeModelInfo[];
    active_model: string;
    active_label: string;
    threshold: number;
  };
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

/** Wake-word test counters (numbers only), reset whenever the mic is switched on. */
export interface WakeStats {
  listened_s: number;
  detections: number;
  confirmed: number;
  rejected: number;
  manual: number;
  during_playback: number;
  suppressed_self: number;
  max_idle: number;
  max_playback: number;
}

export interface Latency {
  stt_ms?: number;
  audio_ms?: number;
  first_token_ms?: number;
  first_audio_ms?: number;
  total_ms?: number;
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
  | {
      type: "voice_state";
      listening: boolean;
      loading: boolean;
      mode?: VoiceMode;
      phase?: VoicePhase;
      wake_model?: string;
      reason?: string;
    }
  | { type: "voice_error"; component: "mic" | "stt" | "tts" | "vad" | "wake"; message: string }
  | { type: "wake"; model: string; score: number; source: "voice" | "manual" }
  | { type: "wake_rejected" }
  | { type: "vad"; event: "speech_start" | "speech_end"; utterance: number; reason?: string }
  | {
      type: "transcript";
      utterance: number;
      text: string;
      final: boolean;
      discarded?: boolean;
      stt_ms?: number;
      audio_ms?: number;
    }
  | {
      type: "wake_level";
      score: number;
      threshold: number;
      phase: VoicePhase;
      playing: boolean;
      stats: WakeStats;
    }
  | { type: "wake_check"; confirmed: boolean; heard: string }
  | { type: "latency"; first_token_ms: number; first_audio_ms?: number; total_ms?: number }
  | { type: "tts_start"; speech_id: number; sample_rate: number; voice: string }
  | { type: "tts_end"; speech_id: number }
  | { type: "tts_stop"; speech_id: number }
  | { type: "voice_settings"; settings: VoicePrefs };
