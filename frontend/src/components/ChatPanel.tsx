import { useEffect, useRef, useState } from "react";
import type { KeyboardEvent } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import type { ChatMessage, CoreState } from "../lib/types";

interface Props {
  messages: ChatMessage[];
  streaming: string | null;
  state: CoreState;
  adminTitle: string;
  error: string | null;
  canSend: boolean;
  onSend: (text: string) => void;
  onCancel: () => void;
}

const SUGGESTIONS = [
  "Give me a quick status report.",
  "Help me plan my day in three steps.",
  "Explain how you're built, briefly.",
];

function Markdown({ text }: { text: string }) {
  // react-markdown renders no raw HTML by default, so model output can't inject markup.
  return (
    <ReactMarkdown
      remarkPlugins={[remarkGfm]}
      components={{ a: ({ node: _n, ...p }) => <a {...p} target="_blank" rel="noopener noreferrer" /> }}
    >
      {text}
    </ReactMarkdown>
  );
}

export function ChatPanel({ messages, streaming, state, adminTitle, error, canSend, onSend, onCancel }: Props) {
  const [draft, setDraft] = useState("");
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const busy = state === "processing" || state === "thinking" || state === "responding";

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: streaming ? "auto" : "smooth" });
  }, [messages, streaming]);

  useEffect(() => inputRef.current?.focus(), []);

  const submit = () => {
    const text = draft.trim();
    if (!text || !canSend) return;
    onSend(text);
    setDraft("");
  };

  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      submit();
    } else if (e.key === "Escape" && busy) {
      e.preventDefault();
      onCancel();
    }
  };

  return (
    <div className="chat">
      <div className="transcript" ref={scrollRef} aria-live="polite">
        {messages.length === 0 && streaming === null && (
          <div className="welcome">
            <p className="welcome__line">Good to see you, {adminTitle}. Systems are standing by.</p>
            <div className="suggestions">
              {SUGGESTIONS.map((s) => (
                <button key={s} className="btn btn--ghost" disabled={!canSend} onClick={() => onSend(s)}>
                  {s}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <article key={m.id} className={`msg msg--${m.role}`}>
            <header>
              {m.role === "user" ? adminTitle : "JARVIS"}
              <time>{new Date(m.created_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</time>
              {m.meta?.interrupted && <span className="tag">interrupted</span>}
            </header>
            <div className="msg__body">{m.role === "assistant" ? <Markdown text={m.content} /> : <p>{m.content}</p>}</div>
          </article>
        ))}
        {streaming !== null && (
          <article className="msg msg--assistant msg--live">
            <header>JARVIS</header>
            <div className="msg__body">
              {streaming ? <Markdown text={streaming} /> : <p className="thinking">{state === "thinking" ? "Analysing" : "Processing"}<span className="ellipsis" /></p>}
              {streaming && <span className="caret" />}
            </div>
          </article>
        )}
        {error && <div className="alert" role="alert">{error}</div>}
      </div>

      <div className="composer">
        <button className="mic" disabled title="Voice input arrives in Phase 2" aria-label="Microphone (not yet available)">
          <svg viewBox="0 0 24 24" width="18" height="18" aria-hidden="true">
            <path fill="currentColor" d="M12 14a3 3 0 0 0 3-3V5a3 3 0 1 0-6 0v6a3 3 0 0 0 3 3Zm5-3a5 5 0 0 1-10 0H5a7 7 0 0 0 6 6.92V21h2v-3.08A7 7 0 0 0 19 11h-2Z" />
            <path stroke="currentColor" strokeWidth="2" d="M4 4l16 16" />
          </svg>
        </button>
        <textarea
          ref={inputRef}
          value={draft}
          rows={1}
          placeholder={canSend ? "Speak your mind… (Enter to send, Shift+Enter for a new line)" : "Waiting for backend link…"}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={onKey}
          aria-label="Message JARVIS"
        />
        {busy ? (
          <button className="btn btn--stop" onClick={onCancel} title="Interrupt (Esc)">
            Stop
          </button>
        ) : (
          <button className="btn btn--primary" onClick={submit} disabled={!canSend || !draft.trim()}>
            Send
          </button>
        )}
      </div>
    </div>
  );
}
