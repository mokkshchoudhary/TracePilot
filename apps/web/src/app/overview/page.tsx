import { Shell } from "@/components/shell";
import Link from "next/link";
import { TimeChart } from "@/components/analytics-chart";
import { apiGet, type OverviewData, type TimeSeriesData } from "@/lib/server/api";
import { formatMetric, formatMoney, formatTokens } from "@/lib/analytics";
type Query = Promise<Record<string, string | string[] | undefined>>;
const one = (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v);
export const instant = false;
export default async function OverviewPage({ searchParams }: { searchParams: Query }) {
  const raw = await searchParams,
    q = Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, one(v)])) as Record<
      string,
      string | undefined
    >;
  const params = new URLSearchParams();
  for (const k of ["environment", "service", "start_from", "start_to"])
    if (q[k]) params.set(k, q[k]!);
  const bucket = q.range === "1h" || q.range === "24h" ? "hour" : "day";
  const [overview, requests, errors, latency, cost] = await Promise.all([
    apiGet("/v1/analytics/overview", params, true, "/overview"),
    apiGet(
      "/v1/analytics/timeseries",
      new URLSearchParams([...params, ["metric", "requests"], ["bucket", bucket]]),
      true,
      "/overview",
    ),
    apiGet(
      "/v1/analytics/timeseries",
      new URLSearchParams([...params, ["metric", "errors"], ["bucket", bucket]]),
      true,
      "/overview",
    ),
    apiGet(
      "/v1/analytics/timeseries",
      new URLSearchParams([...params, ["metric", "latency_p95"], ["bucket", bucket]]),
      true,
      "/overview",
    ),
    apiGet(
      "/v1/analytics/timeseries",
      new URLSearchParams([...params, ["metric", "cost"], ["bucket", bucket]]),
      true,
      "/overview",
    ),
  ]);
  const bad = [overview, requests, errors, latency, cost].find((r) => !r.ok);
  if (bad && !bad.ok)
    return (
      <Shell page="Overview" query={q} next="/overview">
        <section className="analytics-error">
          <h1>Analytics unavailable</h1>
          <p>{bad.kind === "unavailable" ? bad.message : bad.error.message}</p>
          <a className="button" href="/overview">
            Retry
          </a>
        </section>
      </Shell>
    );
  const d = (overview as { ok: true; data: OverviewData }).data;
  const reqSeries = (requests as { ok: true; data: TimeSeriesData }).data;
  const errSeries = (errors as { ok: true; data: TimeSeriesData }).data;
  const series = [
    reqSeries,
    (latency as { ok: true; data: TimeSeriesData }).data,
    (cost as { ok: true; data: TimeSeriesData }).data,
  ];
  const kpis = [
    ["Requests", formatTokens(d.request_count), "Root traces in the selected range"],
    [
      "Error rate",
      d.error_rate == null ? "—" : `${(d.error_rate * 100).toFixed(1)}%`,
      `${d.error_count} of ${d.request_count} requests`,
    ],
    [
      "Root latency",
      `p50 ${formatMetric(d.latency_ms.p50, " ms")}`,
      `p95 ${formatMetric(d.latency_ms.p95, " ms")} · p99 ${formatMetric(d.latency_ms.p99, " ms")}`,
    ],
    [
      "Known tokens",
      formatTokens(d.tokens.total),
      `Input ${formatTokens(d.tokens.input)} · cached ${formatTokens(d.tokens.cached_input)} · output ${formatTokens(d.tokens.output)}`,
    ],
    [
      "Estimated cost",
      d.cost.by_currency.length ? d.cost.by_currency.map(formatMoney).join(" · ") : "—",
      d.cost.partial
        ? `Partial: ${d.cost.unpriced_span_count} spans without a price`
        : d.cost.priced_span_count
          ? "All eligible spans priced"
          : "No priced model spans",
    ],
    [
      "Quality",
      d.quality.mean_score == null ? "—" : `${(d.quality.mean_score * 100).toFixed(1)}%`,
      d.quality.mean_score == null
        ? "No evaluation scores yet"
        : `Scored ${d.quality.scored_count} of ${d.quality.sampled_denominator}`,
    ],
  ];
  return (
    <Shell page="Overview" query={q} next="/overview">
      <div className="page-heading">
        <div>
          <div className="eyebrow">OBSERVABILITY › WORKSPACE SUMMARY</div>
          <h1>Overview</h1>
          <p>Requests, latency and model spend across the selected project.</p>
        </div>
        <span className="data-pill">
          <i />
          Live data
        </span>
      </div>
      <div className="kpi-grid">
        {kpis.map(([label, value, detail]) => (
          <article className="kpi-card" key={label}>
            <h2>{label}</h2>
            <strong title={value === "—" ? detail : undefined}>{value}</strong>
            <p>{detail}</p>
          </article>
        ))}
      </div>
      {d.request_count === 0 && (
        <div className="empty-state analytics-empty">
          <h2>No traffic in this range</h2>
          <p>
            Counts are zero because no root traces match these filters. Choose another time range or
            instrument a request.
          </p>
          <Link href="/traces">Open traces</Link>
        </div>
      )}
      {d.tokens.total == null && (
        <p className="analytics-note">
          Token totals are unavailable because no model token counts were recorded.
        </p>
      )}
      <div className="analytics-chart-grid">
        <TimeChart title="Requests and errors" data={[reqSeries, errSeries]} />
        <TimeChart title="p95 root latency (ms)" data={[series[1]]} />
        <TimeChart title="Estimated cost" data={[series[2]]} />
      </div>
    </Shell>
  );
}
