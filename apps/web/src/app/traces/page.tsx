import Link from "next/link";
import { Shell } from "@/components/shell";
import { EmptyState, ApiErrorState } from "@/components/states";
import { Status } from "@/components/status";
import { apiGet } from "@/lib/server/api";
import { duration, shortId, tokens, utc, queryString } from "@/lib/format";

type Query = Promise<Record<string, string | string[] | undefined>>;
const filterKeys = [
  "q",
  "status",
  "model",
  "provider",
  "service",
  "prompt_version",
  "min_duration_ms",
  "environment",
  "session_id",
  "start_from",
  "start_to",
  "limit",
  "cursor",
];

export const instant = false;

function normalizeQuery(raw: Record<string, string | string[] | undefined>) {
  return Object.fromEntries(
    Object.entries(raw).map(([key, value]) => [key, Array.isArray(value) ? value[0] : value]),
  ) as Record<string, string | undefined>;
}

function hasActiveFilters(query: Record<string, string | undefined>) {
  return [
    "q",
    "status",
    "model",
    "provider",
    "service",
    "prompt_version",
    "min_duration_ms",
    "environment",
    "session_id",
    "start_from",
    "start_to",
    "cursor",
  ].some((key) => Boolean(query[key]));
}

export default async function TracesPage({ searchParams }: { searchParams: Query }) {
  const query = normalizeQuery(await searchParams);
  const params = new URLSearchParams();
  for (const key of filterKeys) {
    if (query[key]) params.set(key, query[key]!);
  }
  const next = `/traces${params.size ? `?${params.toString()}` : ""}`;
  const result = await apiGet("/v1/traces", params, true, next);

  return (
    <Shell page="Traces" query={query} next={next}>
      <div className="page-heading">
        <div>
          <div className="eyebrow">
            OBSERVABILITY <span>›</span> TRACE EXPLORER
          </div>
          <h1>Traces</h1>
          <p>Follow a request from its root operation through every child span.</p>
        </div>
        <span className="data-pill">
          <i /> Live data
        </span>
      </div>
      <form className="filter-panel" action="/traces" method="get">
        <label className="search-wrap">
          <span>⌕</span>
          <input
            name="q"
            defaultValue={query.q}
            placeholder="Search trace ID or operation…"
            aria-label="Search trace ID or operation"
          />
        </label>
        <label className="filter-field">
          Status
          <select name="status" defaultValue={query.status ?? ""}>
            <option value="">All statuses</option>
            <option value="error">Error</option>
            <option value="ok">OK</option>
          </select>
        </label>
        <label className="filter-field">
          Model
          <input name="model" defaultValue={query.model} placeholder="Any model" />
        </label>
        <label className="filter-field">
          Provider
          <input name="provider" defaultValue={query.provider} placeholder="Any provider" />
        </label>
        <label className="filter-field">
          Service
          <input name="service" defaultValue={query.service} placeholder="Any service" />
        </label>
        <label className="filter-field">
          Prompt version
          <input
            name="prompt_version"
            defaultValue={query.prompt_version}
            placeholder="Any version"
          />
        </label>
        <label className="filter-field">
          Min duration
          <input
            name="min_duration_ms"
            defaultValue={query.min_duration_ms}
            type="number"
            min="0"
            step="0.1"
            placeholder="0 ms"
          />
        </label>
        <input type="hidden" name="environment" value={query.environment ?? ""} />
        <input type="hidden" name="start_from" value={query.start_from ?? ""} />
        <input type="hidden" name="start_to" value={query.start_to ?? ""} />
        {query.range && <input type="hidden" name="range" value={query.range} />}
        <button className="button primary filter-submit">Apply filters</button>
        {(query.q ||
          query.status ||
          query.model ||
          query.provider ||
          query.service ||
          query.prompt_version ||
          query.min_duration_ms) && (
          <Link className="clear-link" href="/traces">
            Clear
          </Link>
        )}
      </form>

      {result.ok ? (
        <>
          <div className="list-meta">
            <div>
              <b>{result.data.items.length}</b> traces in this page{" "}
              <span className="muted">· ordered by newest first</span>
            </div>
            <span className="muted">
              {query.status
                ? `Filtered by ${query.status} status`
                : "Synthetic and instrumented requests"}
            </span>
          </div>
          {result.data.items.length ? (
            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>TRACE ID</th>
                    <th>OPERATION</th>
                    <th>ENVIRONMENT</th>
                    <th>STATUS</th>
                    <th>START TIME (UTC)</th>
                    <th>DURATION</th>
                    <th>SPANS</th>
                    <th>TOKENS</th>
                    <th>SESSION</th>
                  </tr>
                </thead>
                <tbody>
                  {result.data.items.map((trace) => {
                    const filters = queryString(query, ["cursor"]);
                    const suffix = filters ? `?${filters}` : "";
                    const traceHref = `/traces/${trace.trace_id}${suffix}`;
                    const sessionHref = `/sessions/${encodeURIComponent(trace.session_id ?? "")}${suffix}`;
                    return (
                      <tr key={trace.trace_id}>
                        <td>
                          <Link className="mono trace-link" title={trace.trace_id} href={traceHref}>
                            {shortId(trace.trace_id)}
                            <span className="row-arrow">↗</span>
                          </Link>
                        </td>
                        <td>
                          <Link className="operation-link" href={traceHref}>
                            {trace.name}
                          </Link>
                        </td>
                        <td>
                          <span className="env-tag">{trace.environment}</span>
                        </td>
                        <td>
                          <Status value={trace.status} />
                        </td>
                        <td className="time-cell">{utc(trace.started_at)}</td>
                        <td className="duration-cell">{duration(trace.duration_ms)}</td>
                        <td>{trace.span_count}</td>
                        <td>{tokens(trace.total_tokens)}</td>
                        <td>
                          {trace.session_id ? (
                            <Link className="session-link" href={sessionHref}>
                              ↗ Session
                            </Link>
                          ) : (
                            <span className="muted">—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : (
            <EmptyState isEmptyProject={!hasActiveFilters(query)} />
          )}
          <div className="pagination">
            <span>{result.data.next_cursor ? "More results available" : "End of results"}</span>
            <div>
              {query.cursor && (
                <Link className="button" href={`/traces?${queryString(query, ["cursor"])}`}>
                  ← Back to newest
                </Link>
              )}
              {result.data.next_cursor && (
                <Link
                  className="button primary"
                  href={`/traces?${queryString({ ...query, cursor: result.data.next_cursor })}`}
                >
                  Next page <span>→</span>
                </Link>
              )}
            </div>
          </div>
        </>
      ) : (
        <ApiErrorState
          message={result.kind === "unavailable" ? result.message : result.error.message}
          resetHref="/traces"
        />
      )}
    </Shell>
  );
}
