import Link from "next/link";
import { Shell } from "@/components/shell";
import { apiGet } from "@/lib/server/api";
import type { Incident, Page } from "@/lib/incidents";

export const instant = false;
type Query = Promise<{ status?: string | string[] }>;
const valid = ["open", "acknowledged", "resolved"];
export default async function IncidentsPage({ searchParams }: { searchParams: Query }) {
  const raw = (await searchParams).status;
  const status = Array.isArray(raw) ? raw[0] : raw;
  const selected = valid.includes(status ?? "") ? status : "";
  const endpoint = selected
    ? (`/v1/incidents?status=${selected}` as `/v1/${string}`)
    : "/v1/incidents";
  const result = await apiGet(endpoint);
  return (
    <Shell page="Incidents" next={`/incidents${selected ? `?status=${selected}` : ""}`}>
      <div className="page-heading">
        <div>
          <div className="eyebrow">OPERATIONS · INCIDENTS</div>
          <h1>Incidents</h1>
          <p>Review active breaches, their evaluation timeline, and recovery.</p>
        </div>
      </div>
      <form className="analytics-filter" action="/incidents">
        <label>
          Status
          <select name="status" defaultValue={selected}>
            <option value="">All statuses</option>
            {valid.map((x) => (
              <option key={x} value={x}>
                {x}
              </option>
            ))}
          </select>
        </label>
        <button className="button">Apply filter</button>
      </form>
      {!result.ok ? (
        <section className="state-card error-state">
          <h2>Incidents unavailable</h2>
          <p>{result.kind === "unavailable" ? result.message : result.error.message}</p>
          <a className="button primary" href={`/incidents${selected ? `?status=${selected}` : ""}`}>
            Retry
          </a>
        </section>
      ) : (
        (() => {
          const incidents = (result.data as Page<Incident>).items;
          return !incidents.length ? (
            <section className="empty-state">
              <h2>No incidents found</h2>
              <p>
                No incidents match this status filter. Alert evaluations can open incidents when a
                rule breaches its threshold.
              </p>
            </section>
          ) : (
            <section className="table-card">
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Status</th>
                      <th>Rule</th>
                      <th>Opened · UTC</th>
                      <th>Resolved · UTC</th>
                      <th>Last value</th>
                      <th>Peak value</th>
                      <th>Breaches</th>
                    </tr>
                  </thead>
                  <tbody>
                    {incidents.map((x) => (
                      <tr key={x.id}>
                        <td>
                          <span className={`status-pill incident-${x.status}`}>{x.status}</span>
                        </td>
                        <td>
                          <Link href={`/incidents/${x.id}`}>{x.rule_name}</Link>
                          {x.previous_incident_id && (
                            <span className="reopen-link">
                              {" "}
                              Reopened ·{" "}
                              <Link href={`/incidents/${x.previous_incident_id}`}>
                                previous incident
                              </Link>
                            </span>
                          )}
                        </td>
                        <td>{new Date(x.opened_at).toLocaleString()}</td>
                        <td>{x.resolved_at ? new Date(x.resolved_at).toLocaleString() : "—"}</td>
                        <td>{x.last_value ?? "—"}</td>
                        <td>{x.peak_value ?? "—"}</td>
                        <td>{x.breach_count}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          );
        })()
      )}
    </Shell>
  );
}
