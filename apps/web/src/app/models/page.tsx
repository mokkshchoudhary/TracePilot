import Link from "next/link";
import { Shell } from "@/components/shell";
import { GroupChart } from "@/components/analytics-chart";
import { apiGet, type ModelData, type CostGroup } from "@/lib/server/api";
import { formatMetric, formatMoney, formatTokens } from "@/lib/analytics";
type Query = Promise<Record<string, string | string[] | undefined>>;
const val = (x: string | string[] | undefined) => (Array.isArray(x) ? x[0] : x);
export const instant = false;
export default async function ModelsPage({ searchParams }: { searchParams: Query }) {
  const raw = await searchParams,
    q = Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, val(v)])) as Record<
      string,
      string | undefined
    >;
  const params = new URLSearchParams();
  for (const k of ["environment", "service", "start_from", "start_to"])
    if (q[k]) params.set(k, q[k]!);
  const r = await apiGet("/v1/analytics/models", params, true, "/models");
  if (!r.ok)
    return (
      <Shell page="Models" query={q} next="/models">
        <div className="analytics-error">
          <h1>Models unavailable</h1>
          <p>{r.kind === "unavailable" ? r.message : r.error.message}</p>
          <a className="button" href="/models">
            Retry
          </a>
        </div>
      </Shell>
    );
  const rows = r.data as ModelData[];
  const groups: CostGroup[] = rows.map((m) => ({
    key: `${m.provider}/${m.model}`,
    request_count: m.span_count,
    tokens: m.tokens,
    cost: m.cost,
    chart_value: m.span_count,
    trace_filter: { provider: m.provider, model: m.model },
  }));
  return (
    <Shell page="Models" query={q} next="/models">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ANALYTICS › MODEL USAGE</div>
          <h1>Models</h1>
          <p>Latency, tokens, errors and estimated cost by provider and model.</p>
        </div>
      </div>
      {!rows.length ? (
        <div className="empty-state analytics-empty">
          <h2>No model spans found</h2>
          <p>Model usage will appear when traces include model spans.</p>
        </div>
      ) : (
        <>
          <GroupChart title="Model span volume" groups={groups} metricName="Spans" />
          <section className="table-card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Provider / model</th>
                    <th>Spans</th>
                    <th>Error rate</th>
                    <th>Latency p50 / p95</th>
                    <th>Tokens</th>
                    <th>Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((m) => (
                    <tr key={`${m.provider}/${m.model}`}>
                      <td>
                        <Link
                          href={`/traces?${new URLSearchParams({ provider: m.provider, model: m.model })}`}
                          className="analytics-link"
                        >
                          {m.provider} / {m.model}
                        </Link>
                      </td>
                      <td>{formatTokens(m.span_count)}</td>
                      <td>
                        {(m.error_rate * 100).toFixed(1)}% ({m.error_count} errors)
                      </td>
                      <td>
                        {formatMetric(m.latency_ms.p50, " ms")} /{" "}
                        {formatMetric(m.latency_ms.p95, " ms")}
                      </td>
                      <td>
                        {formatTokens(m.tokens.total)}{" "}
                        <small>
                          in {formatTokens(m.tokens.input)} · cached{" "}
                          {formatTokens(m.tokens.cached_input)} · out{" "}
                          {formatTokens(m.tokens.output)}
                        </small>
                      </td>
                      <td>
                        {m.cost.by_currency.length
                          ? m.cost.by_currency.map(formatMoney).join(" · ")
                          : "Unknown"}
                        {m.cost.partial && <span className="partial-badge">Partial</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </>
      )}
    </Shell>
  );
}
