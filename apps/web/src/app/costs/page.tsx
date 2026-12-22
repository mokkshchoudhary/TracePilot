import Link from "next/link";
import { Shell } from "@/components/shell";
import { GroupChart } from "@/components/analytics-chart";
import { apiGet, type CostGroup } from "@/lib/server/api";
import { formatMoney, formatTokens } from "@/lib/analytics";
type Query = Promise<Record<string, string | string[] | undefined>>;
const groups = ["model", "service", "session", "prompt_version", "environment"];
const val = (x: string | string[] | undefined) => (Array.isArray(x) ? x[0] : x);
export const instant = false;
export default async function CostsPage({ searchParams }: { searchParams: Query }) {
  const raw = await searchParams,
    q = Object.fromEntries(Object.entries(raw).map(([k, v]) => [k, val(v)])) as Record<
      string,
      string | undefined
    >;
  const group = groups.includes(q.group_by ?? "") ? q.group_by! : "model";
  const params = new URLSearchParams({ group_by: group });
  for (const k of ["environment", "service", "start_from", "start_to"])
    if (q[k]) params.set(k, q[k]!);
  const r = await apiGet("/v1/analytics/costs", params, true, `/costs?${params}`);
  if (!r.ok)
    return (
      <Shell page="Costs" query={q} next="/costs">
        <div className="analytics-error">
          <h1>Costs unavailable</h1>
          <p>{r.kind === "unavailable" ? r.message : r.error.message}</p>
          <a className="button" href={`/costs?group_by=${group}`}>
            Retry
          </a>
        </div>
      </Shell>
    );
  const rows = r.data as CostGroup[];
  const top = rows
    .filter((g) => g.cost.by_currency.length)
    .slice(0, 10)
    .map((g) => ({ ...g, chart_value: g.cost.by_currency[0].amount }));
  return (
    <Shell page="Costs" query={q} next="/costs">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ANALYTICS › SPEND BREAKDOWN</div>
          <h1>Costs</h1>
          <p>
            Estimated model spend uses effective price intervals. Missing prices remain unknown.
          </p>
        </div>
        <span className="fictional-badge">Fictional demo prices</span>
      </div>
      <form className="analytics-filter" action="/costs">
        <label>
          Group by
          <select aria-label="Group by" name="group_by" defaultValue={group}>
            {groups.map((g) => (
              <option key={g} value={g}>
                {g.replaceAll("_", " ")}
              </option>
            ))}
          </select>
        </label>
        {["environment", "service", "start_from", "start_to"].map(
          (k) => q[k] && <input key={k} type="hidden" name={k} value={q[k]} />,
        )}
        <button className="button">Apply</button>
      </form>
      {!rows.length ? (
        <div className="empty-state analytics-empty">
          <h2>No model costs found</h2>
          <p>There are no model spans matching the selected filters.</p>
        </div>
      ) : (
        <>
          {top.length > 0 && (
            <GroupChart
              title={`Top priced groups by ${group.replaceAll("_", " ")}`}
              groups={top}
              metricName="Cost amount"
            />
          )}
          <section className="table-card">
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>{group.replaceAll("_", " ")}</th>
                    <th>Requests</th>
                    <th>Tokens</th>
                    <th>Cost by currency</th>
                    <th>Price coverage</th>
                    <th>Traces</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((row) => (
                    <tr key={row.key}>
                      <td>{row.key}</td>
                      <td>{formatTokens(row.request_count)}</td>
                      <td>{formatTokens(row.tokens.total)}</td>
                      <td>
                        {row.cost.by_currency.length
                          ? row.cost.by_currency.map(formatMoney).join(" · ")
                          : "Unknown cost"}
                      </td>
                      <td>
                        {row.cost.priced_span_count} priced · {row.cost.unpriced_span_count}{" "}
                        unpriced{" "}
                        {row.cost.partial && (
                          <span className="partial-badge">Partial / unknown</span>
                        )}
                      </td>
                      <td>
                        <Link
                          className="analytics-link"
                          href={`/traces?${new URLSearchParams(row.trace_filter)}`}
                        >
                          View matching traces ↗
                        </Link>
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
