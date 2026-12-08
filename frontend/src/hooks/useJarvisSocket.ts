import { useCallback, useEffect, useRef, useState } from "react";
import type { ServerEvent } from "../lib/types";

export type LinkState = "connecting" | "online" | "offline";

function socketUrl(): string {
  const proto = window.location.protocol === "https:" ? "wss" : "ws";
  return `${proto}://${window.location.host}/ws`;
}

/**
 * Persistent WebSocket to the backend with automatic reconnect (exponential
 * backoff, capped) and a heartbeat that measures round-trip latency.
 */
export function useJarvisSocket(onEvent: (e: ServerEvent) => void, onBinary?: (data: ArrayBuffer) => void) {
  const [link, setLink] = useState<LinkState>("connecting");
  const [rttMs, setRttMs] = useState<number | null>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const handlerRef = useRef(onEvent);
  handlerRef.current = onEvent;
  const binaryRef = useRef(onBinary);
  binaryRef.current = onBinary;

  useEffect(() => {
    let attempt = 0;
    let disposed = false;
    let retryTimer: number | undefined;
    let pingTimer: number | undefined;
    let pingSentAt = 0;

    const connect = () => {
      setLink("connecting");
      const ws = new WebSocket(socketUrl());
      ws.binaryType = "arraybuffer";
      wsRef.current = ws;

      ws.onopen = () => {
        attempt = 0;
        setLink("online");
        const ping = () => {
          if (ws.readyState === WebSocket.OPEN) {
            pingSentAt = performance.now();
            ws.send(JSON.stringify({ type: "ping" }));
          }
        };
        ping();
        pingTimer = window.setInterval(ping, 10_000);
      };
      ws.onmessage = (msg) => {
        if (msg.data instanceof ArrayBuffer) {
          binaryRef.current?.(msg.data);
          return;
        }
        let event: ServerEvent;
        try {
          event = JSON.parse(msg.data);
        } catch {
          return;
        }
        if (event.type === "pong") {
          setRttMs(Math.round(performance.now() - pingSentAt));
          return;
        }
        handlerRef.current(event);
      };
      ws.onclose = () => {
        window.clearInterval(pingTimer);
        if (disposed) return;
        setLink("offline");
        setRttMs(null);
        const delay = Math.min(10_000, 500 * 2 ** attempt++);
        retryTimer = window.setTimeout(connect, delay);
      };
      ws.onerror = () => ws.close();
    };

    connect();
    return () => {
      disposed = true;
      window.clearTimeout(retryTimer);
      window.clearInterval(pingTimer);
      wsRef.current?.close();
    };
  }, []);

  const send = useCallback((payload: Record<string, unknown>): boolean => {
    const ws = wsRef.current;
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(payload));
    return true;
  }, []);

  const sendBinary = useCallback((data: ArrayBuffer): boolean => {
    const ws = wsRef.current;
    // Drop audio rather than queue it if the socket is backed up.
    if (!ws || ws.readyState !== WebSocket.OPEN || ws.bufferedAmount > 256 * 1024) return false;
    ws.send(data);
    return true;
  }, []);

  return { link, rttMs, send, sendBinary };
}
