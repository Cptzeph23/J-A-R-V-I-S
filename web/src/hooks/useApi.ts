import { createContext, useCallback, useContext, useEffect, useState } from "react";
import type { ApiClient } from "../api/client";
import { ApiError } from "../api/client";

export const ApiContext = createContext<ApiClient | null>(null);

export function useApi(): ApiClient {
  const client = useContext(ApiContext);
  if (!client) throw new Error("useApi must be used inside <ApiContext.Provider>.");
  return client;
}

export interface Resource<T> {
  data: T | null;
  error: ApiError | null;
  loading: boolean;
  reload: () => void;
}

interface Settled<T> {
  stamp: string;
  data: T | null;
  error: ApiError | null;
}

export function asApiError(error: unknown): ApiError {
  if (error instanceof ApiError) return error;
  return new ApiError(0, "unexpected", error instanceof Error ? error.message : "Something went wrong.");
}

/**
 * Load data when `key` changes (and again on `reload`). `loading` is derived rather than
 * stored: it is true while the settled result belongs to an older key or reload.
 */
export function useResource<T>(key: string, load: (signal: AbortSignal) => Promise<T>): Resource<T> {
  const [tick, setTick] = useState(0);
  const [settled, setSettled] = useState<Settled<T> | null>(null);
  const stamp = `${key}#${tick}`;

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setSettled({ stamp, data, error: null });
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setSettled({ stamp, data: null, error: asApiError(error) });
      },
    );
    return () => {
      controller.abort();
    };
    // `load` is expected to be recreated on every render; `key` identifies what it loads.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [stamp]);

  const reload = useCallback(() => {
    setTick((n) => n + 1);
  }, []);

  const current = settled?.stamp === stamp ? settled : null;
  const previous = settled?.error ? null : settled?.data ?? null;
  return {
    data: current ? current.data : previous,
    error: current?.error ?? null,
    loading: current === null,
    reload,
  };
}
