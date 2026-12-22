import Link from "next/link";
import { notFound } from "next/navigation";
import { Shell } from "@/components/shell";
import { ApiErrorState } from "@/components/states";
import { Status } from "@/components/status";
import { SpanExplorer } from "@/components/span-explorer";
import { CopyButton } from "@/components/copy-button";
import { IncompleteTraceBanner } from "@/components/incomplete-trace-banner";
import { spanDepth } from "@/lib/explorer";
import { apiGet } from "@/lib/server/api";
import { selectedProjectRole } from "@/lib/server/role";
import { ReplayPanel } from "@/components/replay-workspace";
import { duration, shortId, tokens, utc, queryString } from "@/lib/format";
export const instant = false;
export default async function TraceDetailPage({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params,
    q = await searchParams;
  const filters = Object.fromEntries(
    [
      "q",
      "status",
      "model",
      "min_duration_ms",
      "environment",
      "session_id",
      "start_from",
      "start_to",
      "limit",
      "range",
    ].flatMap((key) => (typeof q[key] === "string" ? [[key, q[key] as string]] : [])),
  );
  const filterQuery = queryString(filters);
  const next = `/traces/${encodeURIComponent(id)}${filterQuery ? `?${filterQuery}` : ""}`;
  const [result, role] = await Promise.all([
    apiGet(`/v1/traces/${encodeURIComponent(id)}`, undefined, true, next),
    selectedProjectRole(),
  ]);
  if (!result.ok && result.kind === "error" && result.status === 404) notFound();
  return (
    <Shell page="Trace detail" query={filters} next={next}>
      <Link className="back-link" href={`/traces${filterQuery ? `?${filterQuery}` : ""}`}>
        ← All traces
      </Link>
      {result.ok ? (
        <>
          <div className="page-heading detail-page-heading">
            <div>
              <div className="eyebrow">
                TRACE DETAIL <span>›</span> REQUEST INSPECTION
              </div>
              <h1>{result.data.name}</h1>
              <div className="id-copy-row">
                <span className="mono full-id">{result.data.trace_id}</span>
                <CopyButton value={result.data.trace_id} />
              </div>
            </div>
            <Status value={result.data.status} />
            {role !== "viewer" && (
              <Link
                className="button secondary"
                href={`/traces/${encodeURIComponent(id)}/create-case`}
              >
                Create test case
              </Link>
            )}
          </div>
          <IncompleteTraceBanner
            incomplete={result.data.incomplete}
            reason={result.data.incomplete_reason}
          />
          <section className="summary-grid">
            <article>
              <span>ENVIRONMENT</span>
              <b className="env-tag">{result.data.environment}</b>
            </article>
            <article>
              <span>STARTED AT · UTC</span>
              <b>{utc(result.data.started_at)}</b>
            </article>
            <article>
              <span>ROOT DURATION</span>
              <b>{duration(result.data.duration_ms)}</b>
            </article>
            <article>
              <span>SPANS</span>
              <b>
                {result.data.span_count} <em>operations</em>
              </b>
            </article>
            <article>
              <span>TOTAL TOKENS</span>
              <b>{tokens(result.data.total_tokens)}</b>
            </article>
            <article>
              <span>SESSION</span>
              <b>
                {result.data.session_id ? (
                  <Link
                    className="session-link"
                    href={`/sessions/${encodeURIComponent(result.data.session_id)}${filterQuery ? `?${filterQuery}` : ""}`}
                  >
                    {shortId(result.data.session_id)} ↗
                  </Link>
                ) : (
                  "—"
                )}
              </b>
            </article>
          </section>
          <div className="detail-tabs">
            <span>Timeline &amp; spans</span>
            <Link
              href={`/traces/${id}?${filterQuery ? `${filterQuery}&` : ""}view=table${typeof q.span === "string" ? `&span=${q.span}` : ""}`}
            >
              Table view
            </Link>
          </div>
          {q.view === "table" ? (
            <div className="table-wrap">
              <table className="data-table span-table">
                <thead>
                  <tr>
                    <th>DEPTH</th>
                    <th>SPAN</th>
                    <th>KIND</th>
                    <th>OFFSET</th>
                    <th>DURATION</th>
                    <th>STATUS</th>
                    <th>MODEL / METADATA</th>
                  </tr>
                </thead>
                <tbody>
                  {result.data.spans.map((s) => (
                    <tr key={s.span_id}>
                      <td>{spanDepth(result.data.spans, s.span_id)}</td>
                      <td>
                        <span className="operation-link">{s.name}</span>
                      </td>
                      <td>{s.kind}</td>
                      <td>
                        {duration(
                          new Date(s.started_at).getTime() -
                            new Date(result.data.started_at).getTime(),
                        )}
                      </td>
                      <td>{duration(s.duration_ms)}</td>
                      <td>
                        <Status value={s.status} />
                      </td>
                      <td>
                        {s.model ?? s.error_type ?? "—"} · {tokens(s.input_tokens)} in /{" "}
                        {tokens(s.output_tokens)} out
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <SpanExplorer
              spans={result.data.spans}
              rootStart={result.data.started_at}
              rootDuration={result.data.duration_ms}
              traceId={id}
            />
          )}
          <ReplayPanel
            traceId={id}
            snapshotId={
              typeof result.data.snapshot?.id === "string" ? result.data.snapshot.id : undefined
            }
            canReplay={role === "owner" || role === "developer"}
          />
          {typeof q.replay_of === "string" && (
            <p className="replay-origin-link">
              This replay was created from{" "}
              <Link href={`/traces/${encodeURIComponent(q.replay_of)}`}>{q.replay_of}</Link>.
            </p>
          )}
        </>
      ) : (
        <ApiErrorState
          message={result.kind === "unavailable" ? result.message : result.error.message}
        />
      )}
    </Shell>
  );
}
