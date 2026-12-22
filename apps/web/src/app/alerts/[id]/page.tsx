import Link from "next/link";
import { notFound } from "next/navigation";
import { Shell } from "@/components/shell";
import { ApiErrorState } from "@/components/states";
import { EvaluationHistory } from "@/components/alert-workspace";
import { apiGet } from "@/lib/server/api";
import type { AlertEvaluation, AlertRule, Page } from "@/lib/incidents";

export const instant = false;
export default async function AlertDetailPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  const [ruleResult, historyResult] = await Promise.all([
    apiGet(`/v1/alerts/${encodeURIComponent(id)}`),
    apiGet(`/v1/alerts/${encodeURIComponent(id)}/evaluations?limit=50` as `/v1/${string}`),
  ]);
  if (!ruleResult.ok && ruleResult.kind === "error" && ruleResult.status === 404) notFound();
  return (
    <Shell page="Alerts · Rule detail" next={`/alerts/${id}`}>
      <Link className="back-link" href="/alerts">
        ← Alerts
      </Link>
      {!ruleResult.ok ? (
        <ApiErrorState
          message={
            ruleResult.kind === "unavailable" ? ruleResult.message : ruleResult.error.message
          }
          resetHref={`/alerts/${id}`}
        />
      ) : (
        <>
          {(() => {
            const rule = ruleResult.data as AlertRule;
            const history = historyResult.ok
              ? (historyResult.data as Page<AlertEvaluation>).items
              : [];
            return (
              <>
                <div className="page-heading">
                  <div>
                    <div className="eyebrow">ALERT RULE · EVALUATION HISTORY</div>
                    <h1>{rule.name}</h1>
                    <p>
                      {rule.metric.replaceAll("_", " ")}{" "}
                      {rule.comparator === "gt" ? "greater than" : "less than"} {rule.threshold} ·{" "}
                      {rule.window_minutes} minute window · minimum {rule.min_samples} samples
                    </p>
                  </div>
                  <span className={rule.enabled ? "status-pill status-ok" : "status-pill"}>
                    {rule.enabled ? "Enabled" : "Disabled"}
                  </span>
                </div>
                {historyResult.ok ? (
                  <EvaluationHistory items={history} threshold={rule.threshold} />
                ) : (
                  <section className="state-card error-state">
                    <h2>Evaluation history unavailable</h2>
                    <p>
                      {historyResult.kind === "unavailable"
                        ? historyResult.message
                        : historyResult.error.message}
                    </p>
                    <a className="button" href={`/alerts/${id}`}>
                      Retry
                    </a>
                  </section>
                )}
              </>
            );
          })()}
        </>
      )}
    </Shell>
  );
}
