import { describe, expect, it } from "vitest";
import {
  comparisonDelta,
  csvDownloadUrl,
  detectVariables,
  previewValidation,
  renderDiff,
} from "./prompts-experiments";

describe("prompt and experiment helpers", () => {
  it("detects unique prompt variables in sorted order", () =>
    expect(detectVariables("Hi {{ name }}, {{order_id}} {{name}}")).toEqual(["name", "order_id"]));
  it("renders diff lines with textual added, removed, and unchanged markers", () =>
    expect(renderDiff(" old\n-new\n+new")).toEqual([
      { kind: "unchanged", text: "old" },
      { kind: "removed", text: "new" },
      { kind: "added", text: "new" },
    ]));
  it("requires a limit for paid configurations", () => {
    const preview = { estimate: { amount: "0.120000", unknown_prices: [] } };
    expect(previewValidation(preview, "")).toMatch(/spending limit/i);
    expect(previewValidation(preview, "1")).toBeNull();
    expect(previewValidation({ estimate: { amount: "0", unknown_prices: ["x"] } }, "1")).toMatch(
      /unknown prices/i,
    );
  });
  it("formats deltas with metric direction", () => {
    expect(comparisonDelta(0.5, 0.7, true)).toEqual({ text: "+0.200", direction: "better" });
    expect(comparisonDelta(100, 80, false).direction).toBe("better");
    expect(comparisonDelta(null, 80, false).direction).toBe("neutral");
  });
  it("builds the same-origin CSV download URL", () =>
    expect(csvDownloadUrl("exp/a")).toBe("/api/tp/v1/experiments/exp%2Fa/export.csv"));
});
