import { useEffect, useRef } from "react";
import type { MutableRefObject } from "react";
import type { CoreState } from "../lib/types";

interface Props {
  state: CoreState;
  /** 0..1 activity level, bumped by streaming tokens (later: voice amplitude). */
  energy: MutableRefObject<number>;
}

const SPEED: Record<CoreState, number> = {
  offline: 0.05,
  idle: 0.18,
  armed: 0.22,
  listening: 0.3,
  hearing: 0.55,
  processing: 0.6,
  thinking: 0.9,
  responding: 0.5,
  speaking: 0.45,
};

// Hue per state: cyan by default, mint while hearing the user.
// Armed (waiting for the wake word) is a soft amber: the mic is open.
const HUE: Partial<Record<CoreState, string>> = { hearing: "90, 255, 200", armed: "255, 196, 92" };

/** Animated holographic core, drawn on a canvas at device resolution. */
export function ArcCore({ state, energy }: Props) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;

  useEffect(() => {
    const canvas = canvasRef.current!;
    const ctx = canvas.getContext("2d")!;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let raf = 0;
    let t = 0;
    let last = performance.now();
    let smooth = 0;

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
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const s = stateRef.current;
      const offline = s === "offline";
      t += dt * SPEED[s] * (reduced ? 0.25 : 1);
      energy.current *= Math.pow(0.12, dt); // decay
      smooth += (energy.current - smooth) * Math.min(1, dt * 8);

      const { width: w, height: h } = canvas.getBoundingClientRect();
      const cx = w / 2;
      const cy = h / 2;
      const R = Math.min(w, h) * 0.44;
      ctx.clearRect(0, 0, w, h);

      const hue = offline ? "120, 140, 170" : HUE[s] ?? "0, 229, 255";
      const a = (alpha: number) => `rgba(${hue}, ${offline ? alpha * 0.45 : alpha})`;

      // Outer tick ring
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(t * 0.4);
      for (let i = 0; i < 120; i++) {
        const ang = (i / 120) * Math.PI * 2;
        const long = i % 10 === 0;
        ctx.strokeStyle = a(long ? 0.7 : 0.25);
        ctx.lineWidth = long ? 1.6 : 1;
        ctx.beginPath();
        ctx.moveTo(Math.cos(ang) * R, Math.sin(ang) * R);
        ctx.lineTo(Math.cos(ang) * (R - (long ? 10 : 5)), Math.sin(ang) * (R - (long ? 10 : 5)));
        ctx.stroke();
      }
      ctx.restore();

      // Segmented arc ring (counter-rotating)
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(-t * 0.9);
      const segs = 18;
      for (let i = 0; i < segs; i++) {
        const start = (i / segs) * Math.PI * 2;
        const lit = 0.25 + 0.55 * Math.max(0, Math.sin(i * 1.7 + t * 4)) * (0.35 + smooth);
        ctx.strokeStyle = a(Math.min(0.95, lit));
        ctx.lineWidth = 6;
        ctx.beginPath();
        ctx.arc(0, 0, R * 0.8, start, start + (Math.PI * 2) / segs - 0.07);
        ctx.stroke();
      }
      ctx.restore();

      // Partial arcs
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(t * 1.6);
      ctx.strokeStyle = a(0.55);
      ctx.lineWidth = 2;
      for (let k = 0; k < 3; k++) {
        ctx.beginPath();
        ctx.arc(0, 0, R * 0.66, k * 2.1, k * 2.1 + 1.1);
        ctx.stroke();
      }
      ctx.setLineDash([2, 6]);
      ctx.strokeStyle = a(0.35);
      ctx.beginPath();
      ctx.arc(0, 0, R * 0.58, 0, Math.PI * 2);
      ctx.stroke();
      ctx.restore();

      // Orbiting nodes while thinking/processing
      if (s === "thinking" || s === "processing") {
        for (let k = 0; k < 3; k++) {
          const ang = t * 3 + (k * Math.PI * 2) / 3;
          ctx.fillStyle = a(0.9);
          ctx.beginPath();
          ctx.arc(cx + Math.cos(ang) * R * 0.66, cy + Math.sin(ang) * R * 0.66, 3, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // Core
      const breathe = reduced ? 0 : Math.sin(now / 900) * 0.04;
      const coreR = R * (0.34 + breathe + smooth * 0.12);
      const g = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR * 1.6);
      g.addColorStop(0, offline ? "rgba(160,180,210,0.5)" : `rgba(230,255,255,${0.8 + smooth * 0.2})`);
      g.addColorStop(0.25, a(0.75));
      g.addColorStop(0.6, a(0.18 + smooth * 0.2));
      g.addColorStop(1, a(0));
      ctx.fillStyle = g;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR * 1.6, 0, Math.PI * 2);
      ctx.fill();

      ctx.strokeStyle = a(0.9);
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR, 0, Math.PI * 2);
      ctx.stroke();

      raf = requestAnimationFrame(draw);
    };
    raf = requestAnimationFrame(draw);
    return () => {
      cancelAnimationFrame(raf);
      ro.disconnect();
    };
  }, [energy]);

  return <canvas ref={canvasRef} className="arc-core" aria-hidden="true" />;
}
