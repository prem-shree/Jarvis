/**
 * Plays JARVIS's streamed speech: int16 PCM chunks are scheduled back to back
 * on a Web Audio clock, so playback starts with the first sentence while
 * later ones are still being synthesised.
 *
 * Output goes through a MediaStream into an <audio> element: in Chromium
 * that routes it past the echo canceller, which helps keep JARVIS's voice
 * out of the microphone.
 */

export class SpeechPlayer {
  private ctx: AudioContext | null = null;
  private gain: GainNode | null = null;
  private analyser: AnalyserNode | null = null;
  private element: HTMLAudioElement | null = null;
  private sources = new Set<AudioBufferSourceNode>();
  private nextTime = 0;
  private currentId: number | null = null;
  private sampleRate = 22050;
  private ended = false;
  private volume = 0.9;
  private timeBuf: Float32Array<ArrayBuffer> | null = null;
  private freqBuf: Uint8Array<ArrayBuffer> | null = null;
  private _playing = false;
  /** Fires when audible playback starts or stops. */
  onPlayingChange: ((playing: boolean) => void) | null = null;

  get playing() {
    return this._playing;
  }

  /** Create/resume the audio graph. Call from a user gesture when possible. */
  async unlock() {
    if (!this.ctx) {
      const ctx = new AudioContext({ latencyHint: "interactive" });
      const gain = ctx.createGain();
      gain.gain.value = this.volume;
      const analyser = ctx.createAnalyser();
      analyser.fftSize = 512;
      analyser.smoothingTimeConstant = 0.6;
      gain.connect(analyser);
      try {
        const dest = ctx.createMediaStreamDestination();
        analyser.connect(dest);
        const el = new Audio();
        el.srcObject = dest.stream;
        el.autoplay = true;
        this.element = el;
        void el.play().catch(() => {});
      } catch {
        analyser.connect(ctx.destination);
      }
      this.ctx = ctx;
      this.gain = gain;
      this.analyser = analyser;
      this.timeBuf = new Float32Array(analyser.fftSize);
      this.freqBuf = new Uint8Array(analyser.frequencyBinCount);
    }
    if (this.ctx.state === "suspended") await this.ctx.resume().catch(() => {});
    if (this.element?.paused) void this.element.play().catch(() => {});
  }

  /**
   * A short two-note cue: rising when JARVIS wakes, falling when it goes
   * back to waiting. Quiet, tonal and brief, so it doesn't sound like speech
   * to the microphone. Needs the audio graph unlocked (a prior click).
   */
  chime(kind: "wake" | "sleep") {
    const ctx = this.ctx;
    if (!ctx || !this.gain || ctx.state !== "running") return;
    const notes = kind === "wake" ? [659.25, 987.77] : [659.25, 440];
    const t0 = ctx.currentTime + 0.01;
    notes.forEach((freq, i) => {
      const osc = ctx.createOscillator();
      const env = ctx.createGain();
      osc.type = "sine";
      osc.frequency.value = freq;
      const start = t0 + i * 0.09;
      env.gain.setValueAtTime(0, start);
      env.gain.linearRampToValueAtTime(0.18, start + 0.012);
      env.gain.exponentialRampToValueAtTime(0.001, start + 0.16);
      osc.connect(env);
      env.connect(this.gain!);
      osc.start(start);
      osc.stop(start + 0.17);
    });
  }

  setVolume(v: number) {
    this.volume = Math.max(0, Math.min(1, v));
    if (this.gain && this.ctx) this.gain.gain.setTargetAtTime(this.volume, this.ctx.currentTime, 0.02);
  }

  begin(speechId: number, sampleRate: number) {
    this.halt();
    this.currentId = speechId;
    this.sampleRate = sampleRate;
    this.ended = false;
    void this.unlock();
  }

  /** Append a chunk; chunks from a stopped or older utterance are dropped. */
  push(speechId: number, pcm: Int16Array) {
    if (speechId !== this.currentId || !this.ctx || !this.gain || pcm.length === 0) return;
    const buffer = this.ctx.createBuffer(1, pcm.length, this.sampleRate);
    const ch = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 32768;
    const src = this.ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(this.gain);
    const now = this.ctx.currentTime;
    if (this.nextTime < now + 0.03) this.nextTime = now + 0.03;
    src.start(this.nextTime);
    this.nextTime += buffer.duration;
    this.sources.add(src);
    src.onended = () => {
      this.sources.delete(src);
      this.checkDone();
    };
    this.setPlaying(true);
  }

  /** Server finished sending this utterance; stop "playing" once it drains. */
  end(speechId: number) {
    if (speechId !== this.currentId) return;
    this.ended = true;
    this.checkDone();
  }

  /** Stop immediately (barge-in, cancel). Optionally only a given utterance. */
  stop(speechId?: number) {
    if (speechId !== undefined && speechId !== this.currentId) return;
    this.currentId = null;
    this.halt();
  }

  private halt() {
    for (const s of this.sources) {
      s.onended = null;
      try {
        s.stop();
      } catch {
        /* already stopped */
      }
      s.disconnect();
    }
    this.sources.clear();
    this.nextTime = 0;
    this.setPlaying(false);
  }

  private checkDone() {
    if (this.ended && this.sources.size === 0) {
      this.currentId = null;
      this.setPlaying(false);
    }
  }

  private setPlaying(p: boolean) {
    if (p !== this._playing) {
      this._playing = p;
      this.onPlayingChange?.(p);
    }
  }

  level(): number {
    if (!this.analyser || !this.timeBuf || !this._playing) return 0;
    this.analyser.getFloatTimeDomainData(this.timeBuf);
    let sum = 0;
    for (let i = 0; i < this.timeBuf.length; i++) sum += this.timeBuf[i] * this.timeBuf[i];
    return Math.min(1, Math.sqrt(sum / this.timeBuf.length) * 4);
  }

  spectrum(): Uint8Array | null {
    if (!this.analyser || !this.freqBuf || !this._playing) return null;
    this.analyser.getByteFrequencyData(this.freqBuf);
    return this.freqBuf;
  }
}
