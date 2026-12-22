import Link from "next/link";
import { notFound } from "next/navigation";
import { Shell } from "@/components/shell";
import { ApiErrorState } from "@/components/states";
import { Status } from "@/components/status";
import { apiGet } from "@/lib/server/api";
import { duration, shortId, tokens, utc, queryString } from "@/lib/format";
export const instant = false;
export default async function SessionDetail({
  params,
  searchParams,
}: {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
}) {
  const { id } = await params,
    q = await searchParams,
    filters = Object.fromEntries(
      ["environment", "start_from", "start_to", "range"].flatMap((key) =>
        typeof q[key] === "string" ? [[key, q[key] as string]] : [],
      ),
    ),
    suffix = queryString(filters),
    next = `/sessions/${encodeURIComponent(id)}${suffix ? `?${suffix}` : ""}`,
    r = await apiGet(`/v1/sessions/${encodeURIComponent(id)}`, undefined, true, next);
  if (!r.ok && r.kind === "error" && r.status === 404) notFound();
  return (
    <Shell page="Session detail" query={filters} next={next}>
      <Link className="back-link" href={`/sessions${suffix ? `?${suffix}` : ""}`}>
        ← All sessions
      </Link>
      {r.ok ? (
        <>
          <div className="page-heading">
            <div>
              <div className="eyebrow">
                SESSION DETAIL <span>›</span> TRACE SEQUENCE
              </div>
              <h1>Session</h1>
              <div className="id-copy-row">
                <span className="mono full-id">{r.data.session_id}</span>
                <span className="opaque-note">Opaque identifier</span>
              </div>
            </div>
          </div>
          <section className="summary-grid">
            <article>
              <span>TRACES</span>
              <b>{r.data.trace_count}</b>
            </article>
            <article>
              <span>FAILURES</span>
              <b>{r.data.error_count}</b>
            </article>
            <article>
              <span>SESSION DURATION</span>
              <b>{duration(r.data.duration_ms)}</b>
            </article>
            <article>
              <span>TOTAL TOKENS</span>
              <b>{tokens(r.data.total_tokens)}</b>
            </article>
          </section>
          <div className="section-heading">
            <h2>Ordered traces</h2>
            <span>{r.data.traces.length} requests</span>
          </div>
          <div className="session-traces">
            {r.data.traces.map((t, i) => (
              <Link
                href={`/traces/${t.trace_id}${suffix ? `?${suffix}` : ""}`}
                className="session-trace-card"
                key={t.trace_id}
              >
                <span className="sequence-index">{String(i + 1).padStart(2, "0")}</span>
                <div className="session-trace-copy">
                  <b>{t.name}</b>
                  <span className="mono">
                    {shortId(t.trace_id)} · {utc(t.started_at)}
                  </span>
                </div>
                <Status value={t.status} />
                <span className="session-duration">{duration(t.duration_ms)}</span>
                <span className="session-open">↗</span>
              </Link>
            ))}
          </div>
        </>
      ) : (
        <ApiErrorState message={r.kind === "unavailable" ? r.message : r.error.message} />
      )}
    </Shell>
  );
}
