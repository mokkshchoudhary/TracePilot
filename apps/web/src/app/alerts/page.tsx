import { Shell } from "@/components/shell";
import { AlertRules } from "@/components/alert-workspace";
import { apiGet } from "@/lib/server/api";
import { selectedProjectRole } from "@/lib/server/role";
import type { AlertRule } from "@/lib/incidents";

export const instant = false;
export default async function AlertsPage() {
  const [result, role] = await Promise.all([apiGet("/v1/alerts"), selectedProjectRole()]);
  return (
    <Shell page="Alerts" next="/alerts">
      <div className="page-heading">
        <div>
          <div className="eyebrow">OPERATIONS · ALERT RULES</div>
          <h1>Alerts</h1>
          <p>Define thresholds and inspect the evaluations behind each incident.</p>
        </div>
      </div>
      {!result.ok ? (
        <section className="state-card error-state">
          <h2>Alerts unavailable</h2>
          <p>{result.kind === "unavailable" ? result.message : result.error.message}</p>
          <Link className="button primary" href="/alerts">
            Retry
          </Link>
        </section>
      ) : (
        <AlertRules
          initialRules={result.data as AlertRule[]}
          canManage={role === "owner" || role === "developer"}
        />
      )}
    </Shell>
  );
}
import Link from "next/link";
