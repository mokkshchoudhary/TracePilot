import { describe, it, expect } from "vitest";
import {
  buildSpanTree,
  flattenTree,
  visibleTreeNodes,
  waterfallLayout,
  type Span,
} from "./explorer";
const span = (id: string, parent: string | null, start: number, end: number): Span => ({
  span_id: id,
  parent_span_id: parent,
  name: id,
  kind: "internal",
  status: "ok",
  started_at: new Date(start).toISOString(),
  ended_at: new Date(end).toISOString(),
  duration_ms: end - start,
  model: null,
  input_tokens: null,
  output_tokens: null,
  error_type: null,
});
describe("waterfall layout", () => {
  it("positions offsets, widths, overlap and zero duration markers", () => {
    const spans = [
      span("root", null, 1000, 2000),
      span("a", "root", 1100, 1400),
      span("b", "root", 1200, 1500),
      span("zero", "root", 2000, 2000),
    ];
    const rows = waterfallLayout(spans, "1970-01-01T00:00:01.000Z", 1000);
    expect(rows.map((r) => r.offset_ms)).toEqual([0, 100, 200, 1000]);
    expect(rows[1].left_pct).toBe(10);
    expect(rows[1].width_pct).toBe(30);
    expect(rows[2].left_pct).toBe(20);
    expect(rows[3].width_pct).toBe(0.8);
  });
  it("keeps overlapping sibling spans on distinct rows", () => {
    const rows = waterfallLayout(
      [span("a", "r", 0, 20), span("b", "r", 10, 30)],
      new Date(0).toISOString(),
      40,
    );
    expect(rows).toHaveLength(2);
    expect(rows[0].left_pct).not.toBe(rows[1].left_pct);
  });
});
describe("span tree", () => {
  it("builds parent-child structure from unordered spans", () => {
    const tree = buildSpanTree([
      span("child", "root", 2, 3),
      span("leaf", "child", 3, 4),
      span("root", null, 0, 4),
    ]);
    expect(flattenTree(tree).map((n) => [n.span.span_id, n.depth])).toEqual([
      ["root", 0],
      ["child", 1],
      ["leaf", 2],
    ]);
  });
  it("hides descendants on collapse and reveals them on expand", () => {
    const tree = buildSpanTree([
      span("root", null, 0, 10),
      span("child", "root", 1, 8),
      span("leaf", "child", 2, 3),
    ]);
    expect(visibleTreeNodes(tree, new Set(["root"])).map((n) => n.span.span_id)).toEqual(["root"]);
    expect(visibleTreeNodes(tree, new Set()).map((n) => n.span.span_id)).toHaveLength(3);
  });
});
