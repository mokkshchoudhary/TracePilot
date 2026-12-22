import Link from "next/link";
import { notFound } from "next/navigation";
import { Shell } from "@/components/shell";
import { ApiErrorState } from "@/components/states";
import { IncidentActions } from "@/components/incident-actions";
import { apiGet } from "@/lib/server/api";
import { selectedProjectRole } from "@/lib/server/role";
import type { AlertEvaluation, Incident } from "@/lib/incidents";

export const instant = false;
type Detail = Incident & { evaluations: AlertEvaluation[] };
export default async function IncidentDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [result, role] = await Promise.all([
    apiGet(`/v1/incidents/${encodeURIComponent(id)}`),
    selectedProjectRole(),
  ]);
  if (!result.ok && result.kind === "error" && result.status === 404) notFound();
  return (
    <Shell page="Incidents · Detail" next={`/incidents/${id}`}>
      <Link className="back-link" href="/incidents">
        ← All incidents
      </Link>
      {!result.ok ? (
        <ApiErrorState
          message={result.kind === "unavailable" ? result.message : result.error.message}
          resetHref={`/incidents/${id}`}
        />
      ) : (
        (() => {
          const incident = result.data as Detail;
          return (
            <>
              <div className="page-heading">
                <div>
                  <div className="eyebrow">INCIDENT · {incident.id.slice(0, 8)}</div>
                  <h1>{incident.rule_name}</h1>
                  <p>
                    Opened {new Date(incident.opened_at).toLocaleString()} · {incident.breach_count}{" "}
                    breach{incident.breach_count === 1 ? "" : "es"}
                  </p>
                </div>
                <span className={`status-pill incident-${incident.status}`}>{incident.status}</span>
              </div>
              {incident.previous_incident_id && (
                <p className="reopen-callout">
                  This incident reopened from a previous event.{" "}
                  <Link href={`/incidents/${incident.previous_incident_id}`}>
                    View previous incident
                  </Link>
                </p>
              )}
              <section className="summary-grid incident-summary">
                <article>
                  <span>LAST VALUE</span>
                  <b>{incident.last_value ?? "—"}</b>
                </article>
                <article>
                  <span>PEAK VALUE</span>
                  <b>{incident.peak_value ?? "—"}</b>
                </article>
                <article>
                  <span>ACKNOWLEDGED</span>
                  <b>
                    {incident.acknowledged_at
                      ? new Date(incident.acknowledged_at).toLocaleString()
                      : "—"}
                  </b>
                </article>
                <article>
                  <span>RESOLVED</span>
                  <b>
                    {incident.resolved_at
                      ? `${new Date(incident.resolved_at).toLocaleString()} (${incident.resolved_reason})`
                      : "—"}
                  </b>
                </article>
              </section>
              <IncidentActions incident={incident} role={role} />
              <section className="table-card incident-timeline">
                <h2>Incident timeline</h2>
                {incident.evaluations.length === 0 ? (
                  <p className="muted">No evaluations are available for this incident.</p>
                ) : (
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th>Time · UTC</th>
                          <th>Evaluation</th>
                          <th>Value</th>
                          <th>Samples</th>
                          <th>Window</th>
                        </tr>
                      </thead>
                      <tbody>
                        {incident.evaluations.map((e) => (
                          <tr key={e.id}>
                            <td>{new Date(e.evaluated_at).toLocaleString()}</td>
                            <td>{e.outcome.replaceAll("_", " ")}</td>
                            <td>{e.value ?? "—"}</td>
                            <td>{e.samples}</td>
                            <td>
                              {new Date(e.window_start).toLocaleString()} –{" "}
                              {new Date(e.window_end).toLocaleString()}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </section>
            </>
          );
        })()
      )}
    </Shell>
  );
}
