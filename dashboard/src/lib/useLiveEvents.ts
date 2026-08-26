import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { MeshEvent } from "./types";

export type WireStatus = "connecting" | "live" | "reconnecting";

/**
 * Subscribe to a project's event stream. Snapshot + delta: every event
 * invalidates the world-state query (events are low-rate, refetch is cheap
 * and keeps one source of truth). Reconnects with backoff; a reconnect also
 * refetches, so nothing missed while offline is lost.
 */
export function useLiveEvents(projectId: string) {
  const queryClient = useQueryClient();
  const [status, setStatus] = useState<WireStatus>("connecting");
  const [lastEvent, setLastEvent] = useState<MeshEvent | null>(null);
  const [pulse, setPulse] = useState(0);
  const attempt = useRef(0);

  useEffect(() => {
    let socket: WebSocket | null = null;
    let retryTimer: number | undefined;
    let disposed = false;

    const invalidate = () =>
      queryClient.invalidateQueries({ queryKey: ["world", projectId] });

    const connect = () => {
      const scheme = location.protocol === "https:" ? "wss" : "ws";
      socket = new WebSocket(
        `${scheme}://${location.host}/api/v1/ws/projects/${encodeURIComponent(projectId)}`,
      );

      socket.onopen = () => {
        attempt.current = 0;
        setStatus("live");
        invalidate(); // catch up on anything missed while disconnected
      };

      socket.onmessage = (message) => {
        const frame = JSON.parse(message.data as string) as MeshEvent & {
          type: string;
        };
        if (frame.type === "stream.connected") return;
        setLastEvent(frame);
        setPulse((n) => n + 1);
        invalidate();
      };

      socket.onclose = () => {
        if (disposed) return;
        setStatus("reconnecting");
        const delay = Math.min(1000 * 2 ** attempt.current, 15000);
        attempt.current += 1;
        retryTimer = window.setTimeout(connect, delay);
      };
    };

    connect();
    return () => {
      disposed = true;
      window.clearTimeout(retryTimer);
      socket?.close();
    };
  }, [projectId, queryClient]);

  return { status, lastEvent, pulse };
}
