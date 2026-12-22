import type { CostGroup, Money, TimeSeriesData } from "@/lib/server/api";

export function formatMetric(value: number | null | undefined, unit = ""): string {
  if (value == null || !Number.isFinite(value)) return "—";
  return `${new Intl.NumberFormat("en", { maximumFractionDigits: 1 }).format(value)}${unit}`;
}
export function formatTokens(value: number | null | undefined): string {
  return value == null ? "—" : new Intl.NumberFormat("en").format(value);
}
export function formatErrorRate(rate: number | null, errors: number, requests: number) {
  return {
    value: rate == null ? "—" : `${(rate * 100).toFixed(1)}%`,
    denominator: `${errors} of ${requests} requests`,
  };
}
export function formatMoney(money: Money): string {
  // String-only formatting of the API's decimal: trim trailing zeros, keep at least 2 decimals.
  const [whole, rawFraction = ""] = money.amount.split(".");
  const fraction = rawFraction.replace(/0+$/, "").padEnd(2, "0");
  const digits = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `${money.currency} ${digits}.${fraction}`;
}
export function costsUrl(group: string): string {
  return `/costs?group_by=${encodeURIComponent(group)}`;
}
export function bucketTraceUrl(at: string, bucket: "hour" | "day", status?: "error"): string {
  const start = new Date(at);
  const end = new Date(start.getTime() + (bucket === "hour" ? 3_600_000 : 86_400_000));
  const q = new URLSearchParams({ start_from: start.toISOString(), start_to: end.toISOString() });
  if (status) q.set("status", status);
  return `/traces?${q.toString()}`;
}
export function timeSeriesOption(series: TimeSeriesData[]) {
  const items = series[0]?.items ?? [];
  const labels = items.map((item) => item.at);
  const values = (metric: string) =>
    series
      .find((item) => item.metric === metric)
      ?.items.map((item) => (item.value == null ? null : Number(item.value))) ??
    labels.map(() => null);
  return {
    animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    tooltip: { trigger: "axis" },
    grid: { left: 52, right: 18, top: 25, bottom: 42 },
    xAxis: {
      type: "category",
      data: labels,
      axisLabel: {
        formatter: (v: string) => new Date(v).toISOString().slice(0, 16).replace("T", " ") + " UTC",
      },
    },
    yAxis: { type: "value", scale: true },
    series: series.map((item) => ({
      name: item.metric,
      type: "line",
      smooth: false,
      connectNulls: false,
      showSymbol: true,
      // Plotting needs numbers; displayed amounts elsewhere stay exact decimal strings.
      data: values(item.metric),
      areaStyle: item.metric === "requests" ? { opacity: 0.05 } : undefined,
    })),
  };
}
export function barOption(groups: CostGroup[], metricName = "Priced spans") {
  return {
    animation: !window.matchMedia("(prefers-reduced-motion: reduce)").matches,
    grid: { left: 24, right: 16, top: 18, bottom: 72, containLabel: true },
    tooltip: { trigger: "axis" },
    xAxis: {
      type: "category",
      data: groups.map((g) => g.key),
      axisLabel: { rotate: 25, interval: 0 },
    },
    yAxis: { type: "value", name: metricName },
    series: [
      {
        type: "bar",
        data: groups.map((g) => g.chart_value ?? g.cost.priced_span_count),
        itemStyle: { color: "#368b87", borderRadius: [4, 4, 0, 0] },
      },
    ],
  };
}
export function chartTableRows(series: TimeSeriesData[]) {
  return (series[0]?.items ?? []).map((item, i) => ({
    at: item.at,
    values: series.map((s) => ({ metric: s.metric, value: s.items[i]?.value ?? null })),
  }));
}
