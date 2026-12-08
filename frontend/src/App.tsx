import { useCallback, useEffect, useRef, useState } from "react";
import { ActivityPanel } from "./components/ActivityPanel";
import { ArcCore } from "./components/ArcCore";
import { ChatPanel } from "./components/ChatPanel";
import { Header } from "./components/Header";
import { ModulesPanel } from "./components/ModulesPanel";
import { SessionsPanel } from "./components/SessionsPanel";
import { TelemetryPanel } from "./components/TelemetryPanel";
import { VoicePanel } from "./components/VoicePanel";
import { VoiceDiagnostics } from "./components/VoiceDiagnostics";
import { VoiceSettings } from "./components/VoiceSettings";
import { Waveform } from "./components/Waveform";
import { MemoryNotes, UndoBar } from "./components/MemoryNotes";
import { MemoryPanel, UsedMemories } from "./components/MemoryPanel";
import { useJarvisSocket } from "./hooks/useJarvisSocket";
import { useMemory } from "./hooks/useMemory";
import type { MemoryApi } from "./hooks/useMemory";
import { useVoice } from "./hooks/useVoice";
import type { VoiceApi } from "./hooks/useVoice";
import { api } from "./lib/api";
import type { ActivityEntry, ChatMessage, Conversation, CoreState, Health, MessageMeta, ServerEvent } from "./lib/types";

const STATE_LABEL: Record<CoreState, string> = {
  offline: "Offline",
  idle: "Standing by",
  armed: "Waiting for wake word",
  listening: "Listening",
  hearing: "Hearing you",
  processing: "Processing",
  thinking: "Analysing",
  responding: "Responding",
  speaking: "Speaking",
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
  const voiceRef = useRef<VoiceApi | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [diagOpen, setDiagOpen] = useState(false);
  const [memoryOpen, setMemoryOpen] = useState(false);
  const [noticeDismissed, setNoticeDismissed] = useState(false);
  const memoryRef = useRef<MemoryApi | null>(null);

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
      if (voiceRef.current?.handleEvent(e)) return;
      if (memoryRef.current?.handleEvent(e)) return;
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

  const onBinary = useCallback((buf: ArrayBuffer) => voiceRef.current?.handleBinary(buf), []);
  const { link, rttMs, send, sendBinary } = useJarvisSocket(onEvent, onBinary);

  const sendChat = useCallback(
    (text: string, source: "text" | "voice") => {
      setError(null);
      if (!send({ type: "chat", text, conversation_id: activeIdRef.current, source })) {
        setError("No link to the backend. Is it running?");
      }
    },
    [send],
  );
  const memory = useMemory(send);
  memoryRef.current = memory;
  const voice = useVoice({ link, send, sendBinary, onFinalTranscript: (text) => sendChat(text, "voice") });
  voiceRef.current = voice;

  const micOn = voice.micState === "listening";
  const turnBusy = turnState === "processing" || turnState === "thinking" || turnState === "responding";
  const coreState: CoreState =
    link !== "online"
      ? "offline"
      : voice.speaking
        ? "speaking"
        : voice.userSpeaking
          ? "hearing"
          : turnBusy
            ? turnState
            : micOn
              ? voice.mode === "wake" && voice.phase === "armed"
                ? "armed"
                : "listening"
              : "idle";
  const busy = turnBusy || voice.speaking;

  // Drive the core/waveform energy from real audio levels.
  useEffect(() => {
    let raf = 0;
    const tick = () => {
      const v = voiceRef.current;
      if (v) {
        const level = v.speaking ? v.outLevel() : v.micState === "listening" ? v.micLevel() : 0;
        if (level > energy.current) energy.current = level;
      }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, []);

  useEffect(() => {
    if (link !== "online") setTurnState("idle");
  }, [link]);

  useEffect(() => {
    const id = window.setInterval(() => api.health().then(setHealth).catch(() => setHealth(null)), 30_000);
    return () => window.clearInterval(id);
  }, []);

  const handleSend = (text: string) => sendChat(text, "text");
  const handleCancel = () => {
    voice.stopSpeaking();
    send({ type: "cancel" });
  };

  const switchTo = (id: string | null) => {
    if (busy) handleCancel();
    memory.leaveConversation();      // closes this session's deletion cards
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
      if (activeIdRef.current === c.id) switchTo(null);   // the server also closes its cards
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
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "m") {
        e.preventDefault();
        voice.toggleMic();
      }
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "y") {
        e.preventDefault();
        setMemoryOpen((v) => !v);
      }
      if ((e.ctrlKey || e.metaKey) && e.shiftKey && e.key.toLowerCase() === "j") {
        e.preventDefault();
        voice.talkNow();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  return (
    <div className="app">
      <div className="backdrop" aria-hidden="true" />
      <Header link={link} model={model} micState={voice.micState} onToggleMic={voice.toggleMic}
        memoryOn={memory.loaded ? memory.prefs.enabled : null} onOpenMemory={() => setMemoryOpen(true)} />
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
              <span>{coreState === "armed" ? `Say “${voice.wakeLabel}”` : STATE_LABEL[coreState]}</span>
            </div>
            <Waveform state={coreState} energy={energy} spectrum={voice.spectrum} />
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
            micState={voice.micState}
            onToggleMic={voice.toggleMic}
            partial={voice.partial}
            userSpeaking={voice.userSpeaking}
            wakeHint={micOn && voice.mode === "wake" ? (voice.phase === "armed" ? voice.wakeLabel : "") : null}
            extras={
              <>
                {memory.loaded && !memory.prefs.enabled && !memory.prefs.intro_seen && !noticeDismissed && !memoryOpen && (
                  <div className="mem-note mem-note--notice mem-upgrade" role="note">
                    <span>New: long-term memory. It is <strong>off</strong> until you turn it on.</span>
                    <button className="btn btn--ghost" onClick={() => setMemoryOpen(true)}>Learn more</button>
                    <button className="icon-btn icon-btn--visible" aria-label="Dismiss" onClick={() => setNoticeDismissed(true)}>×</button>
                  </div>
                )}
                <MemoryNotes memory={memory} />
              </>
            }
            replyFooter={(m) => <UsedMemories ids={m.meta?.memory_ids} digests={m.meta?.digest_ids} />}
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
          <VoicePanel voice={voice} onOpenSettings={() => setSettingsOpen(true)} onOpenDiagnostics={() => setDiagOpen(true)} />
          <ModulesPanel
            llmReady={llmReady}
            sttReady={voice.status ? voice.status.stt.installed : null}
            ttsReady={voice.status ? voice.status.tts.installed : null}
            wakeReady={voice.status ? voice.status.wake.installed : null}
            wakeOn={voice.prefs.activation === "wake_word"}
            sttDevice={voice.status?.stt.device ?? null}
            memory={memory.loaded ? { enabled: memory.prefs.enabled, count: memory.counts?.active ?? 0 } : null}
            onOpenMemory={() => setMemoryOpen(true)}
          />
        </aside>
      </main>
      {settingsOpen && <VoiceSettings voice={voice} memory={memory} onClose={() => setSettingsOpen(false)} />}
      {memoryOpen && <MemoryPanel memory={memory} onClose={() => setMemoryOpen(false)} />}
      <UndoBar memory={memory} />
      {diagOpen && <VoiceDiagnostics voice={voice} onClose={() => setDiagOpen(false)} />}
    </div>
  );
}
