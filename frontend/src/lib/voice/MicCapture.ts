/**
 * Microphone capture: getUserMedia -> AudioWorklet -> 16 kHz int16 frames.
 *
 * The browser's echo cancellation, noise suppression and auto gain are on so
 * JARVIS's own voice is (mostly) removed from the mic signal. That is what
 * makes talking over it (barge-in) work on speakers.
 */

export type MicErrorKind = "denied" | "not_found" | "busy" | "unsupported" | "insecure" | "unknown";

export class MicError extends Error {
  constructor(public kind: MicErrorKind, message: string) {
    super(message);
  }
}

export function classifyMicError(err: unknown): MicError {
  if (err instanceof MicError) return err;
  const name = (err as { name?: string })?.name ?? "";
  switch (name) {
    case "NotAllowedError":
    case "SecurityError":
      return new MicError("denied", "Microphone access was blocked. Allow it in the browser's site settings, then try again.");
    case "NotFoundError":
    case "OverconstrainedError":
      return new MicError("not_found", "No microphone was found. Connect one or pick another in Voice settings.");
    case "NotSupportedError":
      return new MicError("unsupported", "The browser refused to open a microphone here. Check the site's microphone permission, then try again.");
    case "NotReadableError":
    case "AbortError":
      return new MicError("busy", "The microphone is in use by another application or couldn't be started.");
    default:
      return new MicError("unknown", `Microphone error: ${(err as Error)?.message ?? String(err)}`);
  }
}

export class MicCapture {
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;
  private analyser: AnalyserNode | null = null;
  private timeBuf: Float32Array<ArrayBuffer> | null = null;
  private freqBuf: Uint8Array<ArrayBuffer> | null = null;
  /** Called with each 512-sample int16 frame (an ArrayBuffer of 1024 bytes). */
  onFrame: ((frame: ArrayBuffer) => void) | null = null;
  /** Called if the device disappears or stops (unplugged, revoked). */
  onEnded: (() => void) | null = null;
  deviceLabel = "";

  get active(): boolean {
    return this.stream !== null;
  }

  async start(deviceId?: string): Promise<{ usedDeviceId: string; fellBack: boolean }> {
    if (!window.isSecureContext || !navigator.mediaDevices?.getUserMedia) {
      throw new MicError("insecure", "Microphone needs a secure origin. Open JARVIS at http://localhost or http://127.0.0.1.");
    }
    if (typeof AudioWorkletNode === "undefined") {
      throw new MicError("unsupported", "This browser doesn't support AudioWorklet; use a current Chrome, Edge or Firefox.");
    }
    const base: MediaTrackConstraints = {
      channelCount: 1,
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    };
    let fellBack = false;
    let stream: MediaStream;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: deviceId ? { ...base, deviceId: { exact: deviceId } } : base,
      });
    } catch (err) {
      const name = (err as { name?: string }).name;
      if (deviceId && (name === "OverconstrainedError" || name === "NotFoundError")) {
        // The saved microphone is gone: fall back to the system default.
        stream = await navigator.mediaDevices.getUserMedia({ audio: base }).catch((e) => {
          throw classifyMicError(e);
        });
        fellBack = true;
      } else {
        throw classifyMicError(err);
      }
    }

    try {
      await this.wire(stream);
    } catch (err) {
      stream.getTracks().forEach((t) => t.stop());
      throw err instanceof MicError ? err : new MicError("unsupported", `Couldn't start audio processing: ${(err as Error).message}`);
    }
    this.stream = stream;
    const track = stream.getAudioTracks()[0];
    this.deviceLabel = track?.label ?? "";
    track?.addEventListener("ended", () => this.onEnded?.());
    return { usedDeviceId: track?.getSettings().deviceId ?? "", fellBack };
  }

  private async wire(stream: MediaStream) {
    // Prefer a 16 kHz context so the browser does high-quality resampling.
    // Some browsers can't mix sample rates with a mic source; fall back.
    let ctx: AudioContext;
    let source: MediaStreamAudioSourceNode;
    try {
      ctx = new AudioContext({ sampleRate: 16000, latencyHint: "interactive" });
      source = ctx.createMediaStreamSource(stream);
    } catch {
      ctx = new AudioContext({ latencyHint: "interactive" });
      source = ctx.createMediaStreamSource(stream);
    }
    await ctx.audioWorklet.addModule("/mic-processor.js");
    const node = new AudioWorkletNode(ctx, "mic-processor", { numberOfInputs: 1, numberOfOutputs: 0 });
    node.port.onmessage = (e) => this.onFrame?.(e.data as ArrayBuffer);
    const analyser = ctx.createAnalyser();
    analyser.fftSize = 512;
    analyser.smoothingTimeConstant = 0.6;
    source.connect(analyser);
    source.connect(node);
    // Without a recent click/keypress (e.g. listening started automatically
    // on page load) the browser may hold the audio graph suspended and leave
    // resume() pending: don't wait on it forever. Check `suspended`.
    if (ctx.state === "suspended") {
      await Promise.race([ctx.resume(), new Promise((r) => setTimeout(r, 400))]).catch(() => {});
    }
    this.ctx = ctx;
    this.node = node;
    this.analyser = analyser;
    this.timeBuf = new Float32Array(analyser.fftSize);
    this.freqBuf = new Uint8Array(analyser.frequencyBinCount);
  }

  /** True when the browser is waiting for a user gesture before audio runs. */
  get suspended(): boolean {
    return this.ctx?.state === "suspended";
  }

  /** Call from a user gesture to start a suspended capture. */
  async resume(): Promise<boolean> {
    if (this.ctx?.state === "suspended") await this.ctx.resume().catch(() => {});
    return this.ctx?.state === "running";
  }

  /** Pause/resume sending frames without releasing the device. */
  setSending(on: boolean) {
    this.node?.port.postMessage({ type: "enabled", value: on });
  }

  /** RMS input level, roughly 0..1. */
  level(): number {
    if (!this.analyser || !this.timeBuf) return 0;
    this.analyser.getFloatTimeDomainData(this.timeBuf);
    let sum = 0;
    for (let i = 0; i < this.timeBuf.length; i++) sum += this.timeBuf[i] * this.timeBuf[i];
    return Math.min(1, Math.sqrt(sum / this.timeBuf.length) * 4);
  }

  spectrum(): Uint8Array | null {
    if (!this.analyser || !this.freqBuf) return null;
    this.analyser.getByteFrequencyData(this.freqBuf);
    return this.freqBuf;
  }

  async stop() {
    this.onFrame = null;
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
    this.node?.disconnect();
    this.node = null;
    this.analyser = null;
    const ctx = this.ctx;
    this.ctx = null;
    if (ctx && ctx.state !== "closed") await ctx.close().catch(() => {});
  }
}

export async function listMicrophones(): Promise<MediaDeviceInfo[]> {
  if (!navigator.mediaDevices?.enumerateDevices) return [];
  const devices = await navigator.mediaDevices.enumerateDevices();
  return devices.filter((d) => d.kind === "audioinput" && d.deviceId !== "communications");
}
