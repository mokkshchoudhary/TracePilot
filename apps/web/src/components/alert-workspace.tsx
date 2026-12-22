"use client";
import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import * as echarts from "echarts";
import type { AlertEvaluation, AlertRule } from "@/lib/incidents";
import { alertRuleValid } from "@/lib/incidents";
import { csrfHeader } from "@/lib/csrf";

const metrics = [
  "error_rate",
  "latency_p95",
  "daily_spend",
  "evaluation_quality",
  "repeated_tool_calls",
];
const muteExpiry = () => new Date(Date.now() + 60 * 60_000).toISOString();
async function mutate(path: string, method: string, body?: unknown) {
  const response = await fetch(`/api/tp/v1${path}`, {
    method,
    headers: {
      ...csrfHeader(document.cookie),
      ...(body ? { "content-type": "application/json" } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.error?.message ?? "Request failed. Please retry.");
  return data;
}

export function AlertRuleForm({
  initial,
  onSaved,
  onCancel,
}: {
  initial?: AlertRule;
  onSaved: (rule: AlertRule) => void;
  onCancel?: () => void;
}) {
  const [name, setName] = useState(initial?.name ?? "");
  const [metric, setMetric] = useState(initial?.metric ?? "error_rate");
  const [comparator, setComparator] = useState<"gt" | "lt">(initial?.comparator ?? "gt");
  const [threshold, setThreshold] = useState(initial?.threshold ?? "10");
  const [windowMinutes, setWindowMinutes] = useState(String(initial?.window_minutes ?? 5));
  const [minSamples, setMinSamples] = useState(String(initial?.min_samples ?? 1));
  const [cooldown, setCooldown] = useState(String(initial?.cooldown_minutes ?? 0));
  const [environment, setEnvironment] = useState(initial?.environment ?? "");
  const [enabled, setEnabled] = useState(initial?.enabled ?? true);
  const [error, setError] = useState("");
  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError("");
    const draft = {
      name,
      threshold,
      window_minutes: Number(windowMinutes),
      min_samples: Number(minSamples),
      cooldown_minutes: Number(cooldown),
    };
    if (!alertRuleValid(draft) || Number(threshold) < 0) {
      setError(
        "Enter a name, non-negative threshold, window of at least 5 minutes, and valid sample and cooldown counts.",
      );
      return;
    }
    try {
      const value = await mutate(
        initial ? `/alerts/${initial.id}` : "/alerts",
        initial ? "PATCH" : "POST",
        { ...draft, metric, comparator, environment: environment || null, enabled },
      );
      onSaved(value as AlertRule);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save alert rule. Retry.");
    }
  }
  return (
    <form className="alert-form" onSubmit={submit} noValidate>
      <label>
        Name
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={128} required />
      </label>
      <label>
        Metric
        <select value={metric} onChange={(e) => setMetric(e.target.value)}>
          {metrics.map((m) => (
            <option key={m} value={m}>
              {m.replaceAll("_", " ")}
            </option>
          ))}
        </select>
      </label>
      <label>
        Condition
        <select
          aria-label="Comparator"
          value={comparator}
          onChange={(e) => setComparator(e.target.value as "gt" | "lt")}
        >
          <option value="gt">greater than</option>
          <option value="lt">less than</option>
        </select>
      </label>
      <label>
        Threshold
        <input
          aria-label="Threshold"
          type="number"
          min="0"
          step="any"
          value={threshold}
          onChange={(e) => setThreshold(e.target.value)}
          required
        />
      </label>
      <label>
        Window (minutes)
        <input
          type="number"
          min="5"
          max="1440"
          value={windowMinutes}
          onChange={(e) => setWindowMinutes(e.target.value)}
          required
        />
      </label>
      <label>
        Minimum samples
        <input
          type="number"
          min="1"
          value={minSamples}
          onChange={(e) => setMinSamples(e.target.value)}
          required
        />
      </label>
      <label>
        Cooldown (minutes)
        <input
          type="number"
          min="0"
          value={cooldown}
          onChange={(e) => setCooldown(e.target.value)}
          required
        />
      </label>
      <label>
        Environment
        <input
          value={environment}
          onChange={(e) => setEnvironment(e.target.value)}
          maxLength={32}
          placeholder="All environments"
        />
      </label>
      <label className="alert-checkbox">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        Enabled
      </label>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <div className="button-row">
        <button className="button primary">{initial ? "Save changes" : "Create alert rule"}</button>
        {onCancel && (
          <button type="button" className="button" onClick={onCancel}>
            Cancel
          </button>
        )}
      </div>
    </form>
  );
}

export function AlertRules({
  initialRules,
  canManage,
}: {
  initialRules: AlertRule[];
  canManage: boolean;
}) {
  const [rules, setRules] = useState(initialRules);
  const [editing, setEditing] = useState<AlertRule | null | "new">(null);
  const [error, setError] = useState("");
  async function toggleMute(rule: AlertRule) {
    setError("");
    try {
      const path = `/alerts/${rule.id}/${rule.muted_until && new Date(rule.muted_until) > new Date() ? "unmute" : "mute"}`;
      const body = path.endsWith("/mute") ? { until: muteExpiry() } : undefined;
      const updated = (await mutate(path, "POST", body)) as AlertRule;
      setRules((old) => old.map((r) => (r.id === updated.id ? updated : r)));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not update mute state.");
    }
  }
  async function remove(rule: AlertRule) {
    if (!window.confirm(`Delete alert rule “${rule.name}”?`)) return;
    try {
      await mutate(`/alerts/${rule.id}`, "DELETE");
      setRules((old) => old.filter((x) => x.id !== rule.id));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not delete rule.");
    }
  }
  return (
    <>
      {canManage && (
        <div className="alert-toolbar">
          <button className="button primary" onClick={() => setEditing("new")}>
            Create alert rule
          </button>
        </div>
      )}
      {error && (
        <div className="form-error" role="alert">
          {error}{" "}
          <button className="text-button" onClick={() => setError("")}>
            Dismiss
          </button>
        </div>
      )}
      {editing && (
        <section className="table-card form-card">
          <h2>{editing === "new" ? "New alert rule" : "Edit alert rule"}</h2>
          <AlertRuleForm
            initial={editing === "new" ? undefined : editing}
            onCancel={() => setEditing(null)}
            onSaved={(saved) => {
              setRules((old) =>
                editing === "new"
                  ? [saved, ...old]
                  : old.map((r) => (r.id === saved.id ? saved : r)),
              );
              setEditing(null);
            }}
          />
        </section>
      )}
      {!rules.length ? (
        <section className="empty-state">
          <h2>No alert rules</h2>
          <p>Create a rule to watch for errors, latency, spend, quality or repeated tool calls.</p>
          {!canManage && <p>An owner or developer can create alert rules.</p>}
        </section>
      ) : (
        <section className="table-card">
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Rule</th>
                  <th>Metric</th>
                  <th>Threshold</th>
                  <th>Window</th>
                  <th>Min samples</th>
                  <th>Cooldown</th>
                  <th>Environment</th>
                  <th>State</th>
                  <th>Muted until</th>
                  {canManage && <th>Actions</th>}
                </tr>
              </thead>
              <tbody>
                {rules.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link href={`/alerts/${r.id}`}>{r.name}</Link>
                    </td>
                    <td>{r.metric.replaceAll("_", " ")}</td>
                    <td>
                      {r.comparator === "gt" ? ">" : "<"} {r.threshold}
                      {r.metric === "error_rate" || r.metric === "evaluation_quality" ? "%" : ""}
                    </td>
                    <td>{r.window_minutes} min</td>
                    <td>{r.min_samples}</td>
                    <td>{r.cooldown_minutes} min</td>
                    <td>{r.environment ?? "All"}</td>
                    <td>{r.enabled ? "Enabled" : "Disabled"}</td>
                    <td>
                      {r.muted_until && new Date(r.muted_until) > new Date()
                        ? new Date(r.muted_until).toLocaleString()
                        : "—"}
                    </td>
                    {canManage && (
                      <td>
                        <div className="button-row">
                          <button className="text-button" onClick={() => setEditing(r)}>
                            Edit
                          </button>
                          <button className="text-button" onClick={() => void toggleMute(r)}>
                            {r.muted_until && new Date(r.muted_until) > new Date()
                              ? "Unmute"
                              : "Mute 1 hour"}
                          </button>
                          <button
                            className="text-button danger-text"
                            onClick={() => void remove(r)}
                          >
                            Delete
                          </button>
                        </div>
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </>
  );
}

export function EvaluationHistory({
  items,
  threshold,
}: {
  items: AlertEvaluation[];
  threshold: string;
}) {
  return (
    <section className="chart-card">
      <h2>Evaluation history</h2>
      {!items.length ? (
        <p className="muted">No evaluations recorded yet.</p>
      ) : (
        <>
          <EvaluationLine items={items} threshold={Number(threshold)} />
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Evaluated at</th>
                  <th>Value</th>
                  <th>Threshold</th>
                  <th>Samples</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {items.map((x) => (
                  <tr key={x.id}>
                    <td>{new Date(x.evaluated_at).toLocaleString()}</td>
                    <td>{x.value ?? "—"}</td>
                    <td>{threshold}</td>
                    <td>{x.samples}</td>
                    <td>{x.outcome.replaceAll("_", " ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </section>
  );
}
function EvaluationLine({ items, threshold }: { items: AlertEvaluation[]; threshold: number }) {
  const host = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!host.current) return;
    const chart = echarts.init(host.current);
    chart.setOption({
      color: ["#36856c", "#bf8a20"],
      grid: { left: 46, right: 20, top: 30, bottom: 34 },
      tooltip: { trigger: "axis" },
      legend: { data: ["Evaluated value", "Threshold"] },
      xAxis: {
        type: "category",
        data: items.map((x) => new Date(x.evaluated_at).toLocaleString()),
        axisLabel: { hideOverlap: true },
      },
      yAxis: { type: "value", scale: true },
      series: [
        {
          name: "Evaluated value",
          type: "line",
          data: items.map((x) => (x.value === null ? null : Number(x.value))),
          connectNulls: false,
          smooth: false,
        },
        {
          name: "Threshold",
          type: "line",
          data: items.map(() => threshold),
          symbol: "none",
          lineStyle: { type: "dashed" },
        },
      ],
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(host.current);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [items, threshold]);
  return (
    <div
      ref={host}
      className="evaluation-chart"
      role="img"
      aria-label="Alert evaluation value and threshold line chart. Accessible values are in the data table below."
    />
  );
}
