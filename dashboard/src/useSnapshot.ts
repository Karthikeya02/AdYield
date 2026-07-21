import { useCallback, useEffect, useRef, useState } from 'react';
import type { ConnectionState, Snapshot } from './types';

const GATEWAY_URL: string =
  (import.meta.env['VITE_GATEWAY_URL'] as string | undefined) ?? 'http://localhost:8006';

const RECONNECT_DELAY_MS = 3000;

function websocketUrl(base: string): string {
  const url = new URL('/ws', base);
  url.protocol = url.protocol === 'https:' ? 'wss:' : 'ws:';
  return url.toString();
}

/**
 * Live snapshot feed.
 *
 * The REST endpoint paints first so the dashboard is never blank, then the
 * socket takes over and pushes every refresh. A dropped socket retries on a
 * timer rather than falling back to polling — the gateway is the only source,
 * and a reconnect restores the stream within one tick.
 */
export function useSnapshot(): {
  snapshot: Snapshot | null;
  connection: ConnectionState;
  error: string | null;
} {
  const [snapshot, setSnapshot] = useState<Snapshot | null>(null);
  const [connection, setConnection] = useState<ConnectionState>('connecting');
  const [error, setError] = useState<string | null>(null);

  const socketRef = useRef<WebSocket | null>(null);
  const retryRef = useRef<number | null>(null);
  const closedRef = useRef(false);

  const connect = useCallback(() => {
    if (closedRef.current) return;

    let socket: WebSocket;
    try {
      socket = new WebSocket(websocketUrl(GATEWAY_URL));
    } catch {
      setConnection('offline');
      return;
    }
    socketRef.current = socket;

    socket.onopen = () => {
      setConnection('live');
      setError(null);
    };

    socket.onmessage = (event: MessageEvent<string>) => {
      try {
        setSnapshot(JSON.parse(event.data) as Snapshot);
      } catch {
        setError('received a malformed snapshot');
      }
    };

    socket.onclose = () => {
      if (closedRef.current) return;
      setConnection('reconnecting');
      retryRef.current = window.setTimeout(connect, RECONNECT_DELAY_MS);
    };

    socket.onerror = () => {
      socket.close();
    };
  }, []);

  useEffect(() => {
    closedRef.current = false;

    // First paint from REST; the socket supersedes it moments later.
    fetch(new URL('/api/snapshot', GATEWAY_URL))
      .then((response) => {
        if (!response.ok) throw new Error(`gateway returned ${response.status}`);
        return response.json() as Promise<Snapshot>;
      })
      .then((initial) => {
        setSnapshot((current) => current ?? initial);
      })
      .catch((cause: unknown) => {
        setError(cause instanceof Error ? cause.message : 'gateway unreachable');
      });

    connect();

    return () => {
      closedRef.current = true;
      if (retryRef.current !== null) window.clearTimeout(retryRef.current);
      socketRef.current?.close();
    };
  }, [connect]);

  return { snapshot, connection, error };
}
