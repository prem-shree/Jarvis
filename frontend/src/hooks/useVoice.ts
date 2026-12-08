import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "../lib/api";
import type { ServerEvent, VoicePrefs, VoiceStatus } from "../lib/types";
import { MicCapture, classifyMicError, listMicrophones } from "../lib/voice/MicCapture";
import { SpeechPlayer } from "../lib/voice/SpeechPlayer";
import type { LinkState } from "./useJarvisSocket";

/**
 * off        mic released (default on every page load: never auto-enabled)
 * requesting waiting for the browser permission prompt / device
 * loading    device open, backend loading speech models
 * listening  live: audio is streamed to the local backend
 * paused     device open but nothing sent (backend link lost; resumes on reconnect)
 * error      something failed; mic released
 */
export type MicState = "off" | "requesting" | "loading" | "listening" | "paused" | "error";

export const DEFAULT_PREFS: VoicePrefs = {
  voice: "",
  speed: 1,
  volume: 0.9,
  mic_device_id: "",
  speak_replies: true,
  speak_typed: false,
  end_silence_ms: 700,
  retain_audio: false,
};

interface Options {
  link: LinkState;
  send: (payload: Record<string, unknown>) => boolean;
  sendBinary: (data: ArrayBuffer) => boolean;
  onFinalTranscript: (text: string) => void;
}

export function useVoice({ link, send, sendBinary, onFinalTranscript }: Options) {
  const [micState, setMicStateRaw] = useState<MicState>("off");
  const [micError, setMicError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [userSpeaking, setUserSpeaking] = useState(false);
  const [partial, setPartial] = useState("");
  const [speaking, setSpeaking] = useState(false);
  const [prefs, setPrefs] = useState<VoicePrefs>(DEFAULT_PREFS);
  const [status, setStatus] = useState<VoiceStatus | null>(null);
  const [devices, setDevices] = useState<MediaDeviceInfo[]>([]);
  const [deviceLabel, setDeviceLabel] = useState("");

  const micRef = useRef<MicCapture | null>(null);
  const playerRef = useRef<SpeechPlayer>(new SpeechPlayer());
  const micStateRef = useRef<MicState>("off");
  const prefsRef = useRef(prefs);
  prefsRef.current = prefs;
  const finalRef = useRef(onFinalTranscript);
  finalRef.current = onFinalTranscript;
  const pendingPatch = useRef<Partial<VoicePrefs>>({});
  const patchTimer = useRef<number | undefined>(undefined);

  const setMicState = useCallback((s: MicState) => {
    micStateRef.current = s;
    setMicStateRaw(s);
  }, []);

  // Player -> UI + backend (so it knows speech in the room may be JARVIS itself).
  useEffect(() => {
    const player = playerRef.current;
    player.onPlayingChange = (p) => {
      setSpeaking(p);
      send({ type: "playback", active: p });
    };
    return () => {
      player.onPlayingChange = null;
    };
  }, [send]);

  // Unlock audio output on the first user gesture (browser autoplay policy).
  useEffect(() => {
    const unlock = () => void playerRef.current.unlock();
    window.addEventListener("pointerdown", unlock, { once: true });
    window.addEventListener("keydown", unlock, { once: true });
    return () => {
      window.removeEventListener("pointerdown", unlock);
      window.removeEventListener("keydown", unlock);
    };
  }, []);

  const refreshDevices = useCallback(() => {
    listMicrophones().then(setDevices).catch(() => setDevices([]));
  }, []);

  useEffect(() => {
    refreshDevices();
    navigator.mediaDevices?.addEventListener?.("devicechange", refreshDevices);
    return () => navigator.mediaDevices?.removeEventListener?.("devicechange", refreshDevices);
  }, [refreshDevices]);

  const releaseMic = useCallback(async () => {
    const mic = micRef.current;
    micRef.current = null;
    setUserSpeaking(false);
    setPartial("");
    if (mic) await mic.stop();
  }, []);

  const stopMic = useCallback(async () => {
    send({ type: "voice_stop" });
    await releaseMic();
    setMicState("off");
  }, [releaseMic, send, setMicState]);

  const startMic = useCallback(async () => {
    if (micRef.current) return;
    setMicError(null);
    setNotice(null);
    setMicState("requesting");
    void playerRef.current.unlock();
    const mic = new MicCapture();
    micRef.current = mic;
    mic.onFrame = (frame) => {
      if (micStateRef.current === "listening") sendBinary(frame);
    };
    mic.onEnded = () => {
      setMicError("The microphone was disconnected.");
      send({ type: "voice_stop" });
      void releaseMic();
      setMicState("error");
    };
    try {
      const { fellBack } = await mic.start(prefsRef.current.mic_device_id || undefined);
      if (micRef.current !== mic) {
        await mic.stop(); // user turned it off while the prompt was open
        return;
      }
      if (fellBack) setNotice("The saved microphone wasn't found; using the system default.");
      setDeviceLabel(mic.deviceLabel);
      refreshDevices(); // labels become available once permission is granted
      if (send({ type: "voice_start", sample_rate: 16000 })) {
        setMicState("loading");
      } else {
        mic.setSending(false);
        setMicState("paused");
      }
    } catch (err) {
      micRef.current = null;
      await mic.stop();
      setMicError(classifyMicError(err).message);
      setMicState("error");
    }
  }, [refreshDevices, releaseMic, send, sendBinary, setMicState]);

  const toggleMic = useCallback(() => {
    if (micStateRef.current === "off" || micStateRef.current === "error") void startMic();
    else void stopMic();
  }, [startMic, stopMic]);

  // Backend link lost -> pause sending; restored -> ask it to listen again.
  useEffect(() => {
    const s = micStateRef.current;
    if (link !== "online" && (s === "listening" || s === "loading")) {
      micRef.current?.setSending(false);
      setUserSpeaking(false);
      setPartial("");
      playerRef.current.stop();
      setMicState("paused");
    } else if (link === "online" && s === "paused" && micRef.current) {
      micRef.current.setSending(true);
      if (send({ type: "voice_start", sample_rate: 16000 })) setMicState("loading");
    }
    if (link !== "online") playerRef.current.stop();
  }, [link, send, setMicState]);

  // Load persisted settings and model status whenever the link (re)connects.
  useEffect(() => {
    if (link !== "online") return;
    api.voiceSettings().then((p) => {
      setPrefs(p);
      playerRef.current.setVolume(p.volume);
    }).catch(() => {});
    api.voiceStatus().then(setStatus).catch(() => setStatus(null));
  }, [link]);

  const updatePrefs = useCallback((patch: Partial<VoicePrefs>) => {
    setPrefs((p) => ({ ...p, ...patch }));
    if (patch.volume !== undefined) playerRef.current.setVolume(patch.volume);
    pendingPatch.current = { ...pendingPatch.current, ...patch };
    window.clearTimeout(patchTimer.current);
    patchTimer.current = window.setTimeout(() => {
      const body = pendingPatch.current;
      pendingPatch.current = {};
      api.updateVoiceSettings(body).then((p) => {
        setPrefs(p);
        api.voiceStatus().then(setStatus).catch(() => {});
      }).catch(() => setNotice("Couldn't save voice settings."));
    }, 250);
  }, []);

  const selectMic = useCallback(async (deviceId: string) => {
    updatePrefs({ mic_device_id: deviceId });
    prefsRef.current = { ...prefsRef.current, mic_device_id: deviceId };
    if (micRef.current) {
      // Restart capture on the newly chosen device.
      await releaseMic();
      send({ type: "voice_stop" });
      await startMic();
    }
  }, [releaseMic, send, startMic, updatePrefs]);

  const stopSpeaking = useCallback(() => {
    playerRef.current.stop();
    send({ type: "tts_stop" });
  }, [send]);

  const preview = useCallback(() => {
    void playerRef.current.unlock();
    send({ type: "tts_preview" });
  }, [send]);

  /** Returns true if the event belonged to the voice subsystem. */
  const handleEvent = useCallback((e: ServerEvent): boolean => {
    const player = playerRef.current;
    switch (e.type) {
      case "voice_state":
        if (e.listening) setMicState("listening");
        else if (e.loading) {
          if (micStateRef.current !== "off") setMicState("loading");
        }
        return true;
      case "voice_error":
        if (e.component === "tts") {
          setNotice(e.message);
        } else {
          setMicError(e.message);
          void releaseMic();
          setMicState("error");
          api.voiceStatus().then(setStatus).catch(() => {});
        }
        return true;
      case "vad":
        if (e.event === "speech_start") {
          setUserSpeaking(true);
          setPartial("");
          player.stop(); // barge-in: silence JARVIS immediately
        } else {
          setUserSpeaking(false);
        }
        return true;
      case "transcript":
        if (!e.final) {
          setPartial(e.text);
        } else {
          setPartial("");
          if (e.text.trim()) finalRef.current(e.text.trim());
        }
        return true;
      case "tts_start":
        player.begin(e.speech_id, e.sample_rate);
        return true;
      case "tts_end":
        player.end(e.speech_id);
        return true;
      case "tts_stop":
        player.stop(e.speech_id);
        return true;
      case "voice_settings":
        setPrefs(e.settings);
        player.setVolume(e.settings.volume);
        return true;
      default:
        return false;
    }
  }, [releaseMic, setMicState]);

  const handleBinary = useCallback((buf: ArrayBuffer) => {
    if (buf.byteLength < 6) return;
    const id = new DataView(buf).getUint32(0, true);
    playerRef.current.push(id, new Int16Array(buf, 4, (buf.byteLength - 4) >> 1));
  }, []);

  // Release the device when the page goes away.
  useEffect(() => () => void micRef.current?.stop(), []);

  const micLevel = useCallback(() => micRef.current?.level() ?? 0, []);
  const outLevel = useCallback(() => playerRef.current.level(), []);
  const spectrum = useCallback(
    () => playerRef.current.spectrum() ?? (micStateRef.current === "listening" ? micRef.current?.spectrum() ?? null : null),
    [],
  );

  return {
    micState,
    micError,
    notice,
    dismissNotice: () => setNotice(null),
    userSpeaking,
    partial,
    speaking,
    prefs,
    status,
    devices,
    deviceLabel,
    toggleMic,
    stopMic,
    selectMic,
    updatePrefs,
    preview,
    stopSpeaking,
    handleEvent,
    handleBinary,
    micLevel,
    outLevel,
    spectrum,
  };
}

export type VoiceApi = ReturnType<typeof useVoice>;
