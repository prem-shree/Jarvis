import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityPanel } from "./components/ActivityPanel";
import { ArcCore } from "./components/ArcCore";
import { ChatPanel } from "./components/ChatPanel";
import { Header } from "./components/Header";
import { ModulesPanel } from "./components/ModulesPanel";
import { SessionsPanel } from "./components/SessionsPanel";
import { TelemetryPanel } from "./components/TelemetryPanel";
import { Waveform } from "./components/Waveform";
import { useJarvisSocket } from "./hooks/useJarvisSocket";
import { api } from "./lib/api";
import type { ActivityEntry, ChatMessage, Conversation, CoreState, Health, MessageMeta, ServerEvent } from "./lib/types";

const STATE_LABEL: Record<CoreState, string> = {
  offline: "Offline",
  idle: "Standing by",
  processing: "Processing",
  thinking: "Analysing",
  responding: "Responding",
};

export function App() {
  const [adminTitle, setAdminTitle] = useState("Administrator");
  const [model, setModel] = useState<string | null>(null);
  const [llmReady, setLlmReady] = useState<boolean | null>(null);
  const [health, setHealth] = useState<Health | null>(null);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [streaming, setStreaming] = useState<string | null>(null);
  const [turnState, setTurnState] = useState<CoreState>("idle");
  const [error, setError] = useState<string | null>(null);
  const [activity, setActivity] = useState<ActivityEntry[]>([]);
  const [lastMeta, setLastMeta] = useState<MessageMeta | null>(null);
  const [tokens, setTokens] = useState({ input: 0, output: 0 });
  const energy = useRef(0);
  const activeIdRef = useRef<string | null>(null);
  activeIdRef.current = activeId;

  const refreshLists = useCallback(() => {
    api.conversations().then(setConversations).catch(() => {});
    api.activity().then(setActivity).catch(() => {});
    api.health().then(setHealth).catch(() => setHealth(null));
  }, []);

  const loadConversation = useCallback((id: string) => {
    api
      .messages(id)
      .then((msgs) => {
        if (activeIdRef.current === id) setMessages(msgs);
      })
      .catch(() => setError("Couldn't load that session."));
  }, []);

  const onEvent = useCallback(
    (e: ServerEvent) => {
      switch (e.type) {
        case "hello":
          setAdminTitle(e.admin_title);
          setModel(e.model);
          setLlmReady(e.llm_key_configured);
          refreshLists();
          if (activeIdRef.current) loadConversation(activeIdRef.current);
          break;
        case "conversation":
          setActiveId(e.conversation.id);
          activeIdRef.current = e.conversation.id;
          setConversations((cs) => [e.conversation, ...cs.filter((c) => c.id !== e.conversation.id)]);
          break;
        case "user_message":
          setMessages((ms) => [...ms, e.message]);
          break;
        case "status":
          setTurnState(e.state);
          if (e.state === "processing") setStreaming("");
          break;
        case "delta":
          energy.current = Math.min(1, energy.current + 0.12);
          setStreaming((s) => (s ?? "") + e.text);
          break;
        case "done": {
          const meta = e.message.meta ?? {};
          setMessages((ms) => [...ms, e.message]);
          setStreaming(null);
          setLastMeta(meta);
          setTokens((t) => ({ input: t.input + (meta.input_tokens ?? 0), output: t.output + (meta.output_tokens ?? 0) }));
          break;
        }
        case "cancelled":
          setStreaming(null);
          if (activeIdRef.current) loadConversation(activeIdRef.current);
          break;
        case "error":
          setStreaming(null);
          setError(e.message);
          break;
        case "activity":
          setActivity((a) => [e.entry, ...a.filter((x) => x.id !== e.entry.id)].slice(0, 100));
          break;
      }
    },
    [loadConversation, refreshLists],
  );

  const { link, rttMs, send } = useJarvisSocket(onEvent);
  const coreState: CoreState = link !== "online" ? "offline" : turnState;
  const busy = coreState === "processing" || coreState === "thinking" || coreState === "responding";

  useEffect(() => {
    if (link !== "online") setTurnState("idle");
  }, [link]);

  useEffect(() => {
    const id = window.setInterval(() => api.health().then(setHealth).catch(() => setHealth(null)), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const handleSend = (text: string) => {
    setError(null);
    if (!send({ type: "chat", text, conversation_id: activeIdRef.current })) {
      setError("No link to the backend. Is it running?");
    }
  };
  const handleCancel = () => send({ type: "cancel" });

  const switchTo = (id: string | null) => {
    if (busy) handleCancel();
    setError(null);
    setStreaming(null);
    setActiveId(id);
    activeIdRef.current = id;
    setMessages([]);
    if (id) loadConversation(id);
  };

  const handleDelete = async (c: Conversation) => {
    if (!window.confirm(`Delete the session "${c.title}"? This permanently removes its messages.`)) return;
    try {
      await api.deleteConversation(c.id);
      setConversations((cs) => cs.filter((x) => x.id !== c.id));
      if (activeIdRef.current === c.id) switchTo(null);
    } catch {
      setError("Couldn't delete that session.");
    }
  };

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "n") {
        e.preventDefault();
        switchTo(null);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <div className="app">
      <div className="backdrop" aria-hidden="true" />
      <Header link={link} model={model} />
      <main className="grid">
        <aside className="col col--left">
          <SessionsPanel
            conversations={conversations}
            activeId={activeId}
            onSelect={(id) => id !== activeId && switchTo(id)}
            onNew={() => switchTo(null)}
            onDelete={handleDelete}
          />
          <ActivityPanel entries={activity} />
        </aside>

        <section className="col col--center">
          <div className={`core core--${coreState}`}>
            <ArcCore state={coreState} energy={energy} />
            <div className="core__label">
              <span>{STATE_LABEL[coreState]}</span>
            </div>
            <Waveform state={coreState} energy={energy} />
          </div>
          <ChatPanel
            messages={messages}
            streaming={streaming}
            state={coreState}
            adminTitle={adminTitle}
            error={error}
            canSend={link === "online"}
            onSend={handleSend}
            onCancel={handleCancel}
          />
        </section>

        <aside className="col col--right">
          <TelemetryPanel
            rttMs={rttMs}
            last={lastMeta}
            sessionTokens={tokens}
            uptimeS={health?.uptime_s ?? null}
            effort={health?.effort ?? null}
          />
          <ModulesPanel llmReady={llmReady} />
        </aside>
      </main>
    </div>
  );
}
