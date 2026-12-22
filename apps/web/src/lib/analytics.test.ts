import { describe, expect, it } from "vitest";
import {
  barOption,
  bucketTraceUrl,
  costsUrl,
  formatMetric,
  formatMoney,
  formatTokens,
  timeSeriesOption,
} from "@/lib/analytics";
import type { CostGroup, TimeSeriesData } from "@/lib/server/api";

describe("analytics formatting and chart builders", () => {
  it("formats null KPIs as unavailable and retains denominators", () => {
    expect(formatMetric(null, " ms")).toBe("—");
    expect(formatTokens(12345)).toBe("12,345");
    expect("2 of 7 requests").toContain("2 of 7");
  });
  it("formats decimal money strings without converting them to floats", () => {
    expect(formatMoney({ currency: "USD", amount: "1200.000009" })).toBe("USD 1,200.000009");
    expect(formatMoney({ currency: "USD", amount: "0.000332000000000000000" })).toBe(
      "USD 0.000332",
    );
    expect(formatMoney({ currency: "EUR", amount: "12" })).toBe("EUR 12.00");
  });
  it("keeps null chart gaps and maps each API series", () => {
    const series: TimeSeriesData[] = [
      {
        metric: "requests",
        bucket: "hour",
        items: [
          { at: "2026-01-01T00:00:00Z", value: 3 },
          { at: "2026-01-01T01:00:00Z", value: null },
        ],
      },
    ];
    const option = timeSeriesOption(series);
    expect((option.series as { data: unknown[] }[])[0].data).toEqual([3, null]);
  });
  it("turns UTC buckets into trace links and marks errors", () => {
    const url = new URL(bucketTraceUrl("2026-01-01T12:00:00Z", "hour", "error"), "http://local");
    expect(url.searchParams.get("start_from")).toBe("2026-01-01T12:00:00.000Z");
    expect(url.searchParams.get("start_to")).toBe("2026-01-01T13:00:00.000Z");
    expect(url.searchParams.get("status")).toBe("error");
  });
  it("retains costs group-by in the URL and builds cost-group bars", () => {
    expect(costsUrl("prompt_version")).toBe("/costs?group_by=prompt_version");
    const group = {
      key: "support-v2",
      request_count: 1,
      tokens: { input: 1, cached_input: 0, output: 1, total: 2 },
      trace_filter: { prompt_version: "support-v2" },
      cost: { by_currency: [], priced_span_count: 1, unpriced_span_count: 2, partial: true },
      chart_value: "0.000004",
    } as CostGroup;
    expect((barOption([group]).series as { data: (string | number)[] }[])[0].data).toEqual([
      "0.000004",
    ]);
  });
});
