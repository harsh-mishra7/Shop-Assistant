"use client";

import { useCallback, useEffect, useEffectEvent, useRef, useState } from "react";
import { errorMessage } from "./api";

type State<T> = { key: string; data: T | null; error: string | null };

/**
 * Loads something and keeps it fresh: once at the start, then every `intervalMs`
 * while the tab is visible (pass 0 to load once). `key` names what is being loaded;
 * when it changes, the old data is dropped.
 *
 * After changing something on the server, call `setData` with the reply (or
 * `reload`). Call `hold` before the change starts so that a poll already on its
 * way cannot overwrite the newer reply.
 */
export function usePoll<T>(key: string, fetcher: () => Promise<T>, intervalMs: number) {
  const [state, setState] = useState<State<T>>({ key, data: null, error: null });
  const [nonce, setNonce] = useState(0);
  const epoch = useRef(0);
  const run = useEffectEvent(fetcher);

  useEffect(() => {
    let cancelled = false;
    let inFlight = false;

    async function tick(force: boolean) {
      if (inFlight) return;
      if (!force && document.visibilityState === "hidden") return;
      inFlight = true;
      const started = epoch.current;
      try {
        const data = await run();
        if (!cancelled && epoch.current === started) setState({ key, data, error: null });
      } catch (err) {
        if (!cancelled && epoch.current === started) {
          const error = errorMessage(err);
          setState((prev) => (prev.key === key ? { ...prev, error } : { key, data: null, error }));
        }
      } finally {
        inFlight = false;
      }
    }

    void tick(true);
    if (!intervalMs) {
      return () => {
        cancelled = true;
      };
    }
    const timer = setInterval(() => void tick(false), intervalMs);
    const onVisible = () => {
      if (document.visibilityState === "visible") void tick(false);
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      cancelled = true;
      clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [key, intervalMs, nonce]);

  const hold = useCallback(() => {
    epoch.current += 1;
  }, []);

  const setData = useCallback(
    (data: T) => {
      epoch.current += 1;
      setState({ key, data, error: null });
    },
    [key],
  );

  const reload = useCallback(() => {
    epoch.current += 1;
    setNonce((n) => n + 1);
  }, []);

  const current = state.key === key ? state : { key, data: null, error: null };
  return {
    data: current.data,
    error: current.error,
    loading: current.data === null && current.error === null,
    setData,
    reload,
    hold,
  };
}
