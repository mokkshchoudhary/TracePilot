export type RunProgress = {
  id: string;
  status: string;
  total_cases: number;
  succeeded: number;
  failed: number;
  cancelled: number;
  skipped: number;
};

export function parseProgressEvent(data: string): RunProgress | null {
  try {
    const value = JSON.parse(data) as Partial<RunProgress>;
    if (typeof value.id !== "string" || typeof value.status !== "string") return null;
    return {
      id: value.id,
      status: value.status,
      total_cases: Number(value.total_cases ?? 0),
      succeeded: Number(value.succeeded ?? 0),
      failed: Number(value.failed ?? 0),
      cancelled: Number(value.cancelled ?? 0),
      skipped: Number(value.skipped ?? 0),
    };
  } catch {
    return null;
  }
}

export function useRunProgress(
  runId: string,
  initial: RunProgress,
  onProgress: (value: RunProgress) => void,
) {
  const callback = React.useRef(onProgress);
  React.useEffect(() => void (callback.current = onProgress), [onProgress]);
  React.useEffect(() => {
    let closed = false;
    let source: EventSource | undefined;
    let timer: ReturnType<typeof setInterval> | undefined;
    const poll = async () => {
      try {
        const response = await fetch(`/api/tp/v1/runs/${runId}`, { cache: "no-store" });
        if (!response.ok) return;
        const value = (await response.json()) as RunProgress;
        callback.current(value);
        if (["succeeded", "failed", "cancelled"].includes(value.status)) {
          if (timer) clearInterval(timer);
          source?.close();
        }
      } catch {
        // Keep the last good progress visible while the API is unavailable.
      }
    };
    try {
      source = new EventSource(`/api/tp/v1/runs/${runId}/events`);
      source.addEventListener("progress", (event) => {
        const value = parseProgressEvent((event as MessageEvent).data);
        if (value) callback.current(value);
      });
      source.addEventListener("done", (event) => {
        const value = parseProgressEvent((event as MessageEvent).data);
        if (value) callback.current(value);
        source?.close();
      });
      source.onerror = () => {
        source?.close();
        if (!timer) {
          void poll();
          timer = setInterval(() => void poll(), 2000);
        }
      };
    } catch {
      void poll();
      timer = setInterval(() => void poll(), 2000);
    }
    return () => {
      closed = true;
      void closed;
      source?.close();
      if (timer) clearInterval(timer);
    };
  }, [runId]);
  void initial;
}

import React from "react";
