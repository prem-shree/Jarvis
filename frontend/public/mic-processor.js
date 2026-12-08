// AudioWorklet: microphone -> 16 kHz mono int16 frames of 512 samples (32 ms).
// Runs on the audio thread. If the context already runs at 16 kHz (the
// browser resampled for us) samples pass straight through; otherwise a
// fractional box-filter decimator resamples (it also acts as a low-pass).
const TARGET = 16000;
const FRAME = 512;

class MicProcessor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / TARGET;
    this.frame = new Int16Array(FRAME);
    this.n = 0;
    this.pos = 0;
    this.acc = 0;
    this.cnt = 0;
    this.enabled = true;
    this.port.onmessage = (e) => {
      if (e.data && e.data.type === "enabled") this.enabled = !!e.data.value;
    };
  }

  push(v) {
    const s = v > 1 ? 1 : v < -1 ? -1 : v;
    this.frame[this.n++] = s < 0 ? s * 0x8000 : s * 0x7fff;
    if (this.n === FRAME) {
      if (this.enabled) this.port.postMessage(this.frame.buffer, [this.frame.buffer]);
      this.frame = new Int16Array(FRAME);
      this.n = 0;
    }
  }

  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    if (this.ratio <= 1.0001) {
      for (let i = 0; i < ch.length; i++) this.push(ch[i]);
      return true;
    }
    for (let i = 0; i < ch.length; i++) {
      this.acc += ch[i];
      this.cnt++;
      this.pos += 1;
      if (this.pos >= this.ratio) {
        this.pos -= this.ratio;
        this.push(this.acc / this.cnt);
        this.acc = 0;
        this.cnt = 0;
      }
    }
    return true;
  }
}

registerProcessor("mic-processor", MicProcessor);
