import { act, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { parseProgressEvent, useRunProgress } from "./run-progress";

class FakeEventSource {
  static current: FakeEventSource;
  onerror: (() => void) | null = null;
  handlers = new Map<string, (event: MessageEvent) => void>();
  closed = false;
  constructor() {
    FakeEventSource.current = this;
  }
  addEventListener(name: string, handler: (event: MessageEvent) => void) {
    this.handlers.set(name, handler);
  }
  close() {
    this.closed = true;
  }
  emit(name: string, data: string) {
    this.handlers.get(name)?.({ data } as MessageEvent);
  }
}

function Probe() {
  const [value, setValue] = React.useState("queued");
  useRunProgress(
    "run-1",
    {
      id: "run-1",
      status: value,
      total_cases: 3,
      succeeded: 0,
      failed: 0,
      cancelled: 0,
      skipped: 0,
    },
    (next) => setValue(next.status),
  );
  return <output>{value}</output>;
}
import React from "react";

describe("run progress", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });
  it("parses progress events and ignores malformed payloads", () => {
    expect(
      parseProgressEvent('{"id":"r","status":"running","total_cases":4,"succeeded":1}'),
    ).toMatchObject({ id: "r", status: "running", total_cases: 4, succeeded: 1 });
    expect(parseProgressEvent("not-json")).toBeNull();
    expect(parseProgressEvent('{"id":7}')).toBeNull();
  });
  it("updates from SSE and falls back to 2 second polling after an error", async () => {
    vi.stubGlobal("EventSource", FakeEventSource);
    const fetchSpy = vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(
        JSON.stringify({
          id: "run-1",
          status: "running",
          total_cases: 2,
          succeeded: 1,
          failed: 0,
          cancelled: 0,
          skipped: 0,
        }),
        { status: 200, headers: { "content-type": "application/json" } },
      ),
    );
    const intervalSpy = vi.spyOn(globalThis, "setInterval");
    render(<Probe />);
    act(() =>
      FakeEventSource.current.emit(
        "progress",
        '{"id":"run-1","status":"running","total_cases":2,"succeeded":1}',
      ),
    );
    expect(screen.getByText("running")).toBeInTheDocument();
    act(() => FakeEventSource.current.onerror?.());
    await vi.waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(1));
    expect(intervalSpy).toHaveBeenCalledWith(expect.any(Function), 2000);
    expect(FakeEventSource.current.closed).toBe(true);
  });
});
