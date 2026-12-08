import { useEffect, useRef } from "react";
import type { MutableRefObject } from "react";
import type { CoreState } from "../lib/types";

interface Props {
  state: CoreState;
  energy: MutableRefObject<number>;
  /** Live frequency data (mic or JARVIS's voice); null falls back to activity animation. */
  spectrum?: () => Uint8Array | null;
}

/**
 * Symmetric bar waveform. Driven by real audio (microphone input or JARVIS's
 * synthesised voice) when audio is flowing, otherwise by response activity.
 */
export function Waveform({ state, energy, spectrum }: Props) {
  const ref = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;
  const spectrumRef = useRef(spectrum);
  spectrumRef.current = spectrum;

  useEffect(() => {
    const canvas = ref.current!;
    const ctx = canvas.getContext("2d")!;
    const BARS = 64;
    const levels = new Float32Array(BARS);
    let raf = 0;

    const resize = () => {
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const { width, height } = canvas.getBoundingClientRect();
      canvas.width = Math.max(1, Math.round(width * dpr));
      canvas.height = Math.max(1, Math.round(height * dpr));
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    const ro = new ResizeObserver(resize);
    ro.observe(canvas);
    resize();

    const draw = (now: number) => {
      const { width: w, height: h } = canvas.getBoundingClientRect();
      const s = stateRef.current;
      const base = s === "offline" ? 0.01 : s === "idle" || s === "armed" ? 0.04 : 0.1;
      const e = Math.min(1, energy.current);
      ctx.clearRect(0, 0, w, h);
      const bw = w / BARS;
      const spec = spectrumRef.current?.() ?? null;
      const half = BARS / 2;
      for (let i = 0; i < BARS; i++) {
        const centre = 1 - Math.abs(i - BARS / 2) / (BARS / 2);
        let target: number;
        if (spec) {
          // Mirror the speech band (low bins) outwards from the centre.
          const k = Math.abs(i - half + 0.5) / half;          // 0 centre .. 1 edge
          const bin = Math.min(spec.length - 1, Math.floor(k * spec.length * 0.45));
          target = Math.max(base * 0.5, (spec[bin] / 255) ** 1.4);
        } else {
          const wobble = (Math.sin(now / 180 + i * 0.6) + Math.sin(now / 97 + i * 1.3)) * 0.25 + 0.5;
          target = (base + e * 0.85 * wobble) * (0.35 + 0.65 * centre);
        }
        levels[i] += (target - levels[i]) * 0.18;
        const bh = Math.max(1, levels[i] * h * 0.9);
        const alpha = s === "offline" ? 0.2 : 0.35 + levels[i] * 0.65;
        ctx.fillStyle =
          s === "hearing" ? `rgba(120, 255, 200, ${alpha})`
            : s === "armed" ? `rgba(255, 196, 92, ${alpha})`
            : `rgba(0, 229, 255, ${alpha})`;
        ctx.fillRect(i * bw + bw * 0.2, (h - bh) / 2, bw * 0.6, bh);
      }
      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, [energy]);

  return <canvas ref={ref} className="waveform" aria-hidden="true" />;
}
