import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { missingReplayReason, ReplayComparison, type ReplayRecord } from "./replay-workspace";

const replay: ReplayRecord = {
  id: "replay-1",
  status: "ok",
  source: "case",
  original: {
    status: "available",
    trace_id: "a".repeat(32),
    model: "mock-small",
    prompt_ref: "support-v1",
    duration_ms: 42.5,
    status_value: "ok",
    input_tokens: 10,
    output_tokens: 5,
  },
  candidate: { model: "mock-medium", prompt_ref: "support-v2", provider: "mock" },
  outcome: {
    duration_ms: 31.2,
    status: "ok",
    input_tokens: 12,
    output_tokens: 6,
    estimated_cost: "0.000123",
    score_changes: { task_completion: { baseline: 0.75, candidate: 1 } },
  },
  blocked_tool_calls: [{ name: "orders.refund", reason: "tool_not_recorded" }],
  replay_trace_id: "b".repeat(32),
};

describe("replay comparison", () => {
  it("renders decimal costs, blocked tools, and the no real tools statement", () => {
    render(<ReplayComparison replay={replay} />);
    expect(screen.getByText("0.000123")).toBeInTheDocument();
    expect(screen.getByText("orders.refund")).toBeInTheDocument();
    expect(screen.getByText("tool not recorded")).toBeInTheDocument();
    expect(screen.getByText(/No real tools were executed/)).toBeInTheDocument();
  });

  it.each(["content_expired", "retention_deleted", "snapshot_storage_disabled"])(
    "explains the %s missing-content reason",
    (code) => {
      expect(missingReplayReason(code)).toMatch(/snapshot|retention|expired/i);
    },
  );
});
