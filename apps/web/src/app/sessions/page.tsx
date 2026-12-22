import Link from "next/link";
import { Shell } from "@/components/shell";
import { EmptyState, ApiErrorState } from "@/components/states";
import { Status } from "@/components/status";
import { apiGet } from "@/lib/server/api";
import { duration, shortId, tokens, utc, queryString } from "@/lib/format";
export const instant = false;
export default async function SessionsPage({
  searchParams,
}: {
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const raw = await searchParams,
    q = Object.fromEntries(
      Object.entries(raw).map(([k, v]) => [k, Array.isArray(v) ? v[0] : v]),
    ) as Record<string, string | undefined>,
    p = new URLSearchParams();
  for (const k of ["environment", "start_from", "start_to", "limit", "cursor"])
    if (q[k]) p.set(k, q[k]!);
  const next = `/sessions${p.size ? `?${p.toString()}` : ""}`;
  const r = await apiGet("/v1/sessions", p, true, next);
  return (
    <Shell page="Sessions" query={q} next={next}>
      <div className="page-heading">
        <div>
          <div className="eyebrow">
            OBSERVABILITY <span>›</span> CONVERSATIONS
          </div>
          <h1>Sessions</h1>
          <p>Trace sequences grouped by opaque session identifier.</p>
        </div>
      </div>
      {r.ok ? (
        <>
          {r.data.items.length ? (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>SESSION ID</th>
                    <th>TRACES</th>
                    <th>FAILURES</th>
                    <th>DURATION</th>
                    <th>TOKENS</th>
                    <th>LAST ACTIVITY · UTC</th>
                  </tr>
                </thead>
                <tbody>
                  {r.data.items.map((s) => {
                    const suffix = queryString(q, ["cursor"]);
                    return (
                      <tr key={s.session_id}>
                        <td>
                          <Link
                            className="mono trace-link"
                            href={`/sessions/${encodeURIComponent(s.session_id)}${suffix ? `?${suffix}` : ""}`}
                          >
                            {shortId(s.session_id)} ↗
                          </Link>
                        </td>
                        <td>{s.trace_count}</td>
                        <td>
                          <Status value={s.error_count ? "error" : "ok"} />
                          <span className="muted"> {s.error_count}</span>
                        </td>
                        <td>{duration(s.duration_ms)}</td>
                        <td>{tokens(s.total_tokens)}</td>
                        <td>{utc(s.last_ended_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState title="No sessions found">
              Sessions appear when traces include a session ID. Run the synthetic seed command or
              instrument a session.
            </EmptyState>
          )}
          <div className="pagination">
            <span>{r.data.next_cursor ? "More sessions available" : "End of results"}</span>
            {r.data.next_cursor && (
              <Link
                className="button primary"
                href={`/sessions?${queryString({ ...q, cursor: r.data.next_cursor })}`}
              >
                Next page →
              </Link>
            )}
          </div>
        </>
      ) : (
        <ApiErrorState message={r.kind === "unavailable" ? r.message : r.error.message} />
      )}
    </Shell>
  );
}
