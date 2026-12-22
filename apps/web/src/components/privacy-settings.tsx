"use client";

import { csrfHeader } from "@/lib/csrf";
import { useCallback, useEffect, useState } from "react";

type Policy = {
  enabled: boolean;
  max_bytes: number;
  retention_days: number;
  redact_fields: string[];
  storage_available: boolean;
};
type Retention = {
  traces_days: number;
  snapshots_days: number;
  run_results_days: number;
  audit_days: number;
};

async function request<T>(path: string, method = "GET", body?: unknown): Promise<T> {
  // Project-scoped settings routes must address the project in the path, not the header selection.
  const projectIdForRequest = path.match(/^\/v1\/projects\/([^/]+)\//)?.[1];
  const response = await fetch(`/api/tp${path}`, {
    method,
    headers: {
      ...(body ? { "Content-Type": "application/json" } : {}),
      ...csrfHeader(document.cookie),
      ...(projectIdForRequest ? { "X-TracePilot-Project": projectIdForRequest } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
    cache: "no-store",
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) throw new Error(data?.error?.message ?? "The privacy settings request failed.");
  return data as T;
}

export function PrivacySettings({ projectId, role }: { projectId: string; role: string }) {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [retention, setRetention] = useState<Retention | null>(null);
  const [redactFields, setRedactFields] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const canManage = role === "owner";

  const load = useCallback(
    async function load() {
      if (!canManage || !projectId) {
        setLoading(false);
        return;
      }
      setLoading(true);
      setError("");
      try {
        const [nextPolicy, nextRetention] = await Promise.all([
          request<Policy>(`/v1/projects/${projectId}/snapshot-policy`),
          request<Retention>(`/v1/projects/${projectId}/retention`),
        ]);
        setPolicy(nextPolicy);
        setRetention(nextRetention);
        setRedactFields(nextPolicy.redact_fields.join(", "));
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not load privacy settings.");
      } finally {
        setLoading(false);
      }
    },
    [canManage, projectId],
  );
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);

  async function savePolicy(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!policy) return;
    setBusy(true);
    setError("");
    try {
      const fields = redactFields
        .split(",")
        .map((item) => item.trim())
        .filter(Boolean);
      const saved = await request<Policy>(`/v1/projects/${projectId}/snapshot-policy`, "PUT", {
        enabled: policy.enabled,
        max_bytes: policy.max_bytes,
        retention_days: policy.retention_days,
        redact_fields: fields,
      });
      setPolicy(saved);
      setRedactFields(saved.redact_fields.join(", "));
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save snapshot policy.");
    } finally {
      setBusy(false);
    }
  }
  async function saveRetention(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!retention) return;
    setBusy(true);
    setError("");
    try {
      setRetention(
        await request<Retention>(`/v1/projects/${projectId}/retention`, "PUT", retention),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Could not save retention settings.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="privacy-workspace" aria-labelledby="privacy-heading">
      <div className="eyebrow">PROJECT DATA CONTROLS</div>
      <h2 id="privacy-heading">Privacy and retention</h2>
      <p>
        Trace metadata stays separate from optional replay snapshots. Linked traces, replay records,
        and audit events follow their own retention windows; deleting a trace can make linked replay
        context unavailable.
      </p>
      {!canManage ? (
        <div className="notice" role="status">
          Privacy settings are read-only for your role. An organisation owner can view and update
          project snapshot and retention policies.
        </div>
      ) : loading ? (
        <p role="status">Loading privacy settings…</p>
      ) : !policy || !retention ? (
        <div className="notice error" role="alert">
          {error || "Privacy settings are unavailable."}{" "}
          <button className="button" onClick={() => void load()}>
            Retry
          </button>
        </div>
      ) : (
        <>
          {error && (
            <p className="form-error" role="alert">
              {error}
            </p>
          )}
          <form className="privacy-card" onSubmit={(event) => void savePolicy(event)}>
            <div className="privacy-card-heading">
              <div>
                <h3>Trace snapshots</h3>
                <p>
                  Snapshots are opt-in, redacted, size limited, encrypted, and expire automatically.
                </p>
              </div>
              <span
                className={
                  policy.storage_available ? "status-pill status-ok" : "status-pill status-error"
                }
              >
                {policy.storage_available
                  ? "Encryption key configured"
                  : "Encryption key unavailable"}
              </span>
            </div>
            {!policy.storage_available && (
              <p className="notice">
                Snapshot storage is unavailable until the server encryption key is configured.
                Manual sanitised replay remains available.
              </p>
            )}
            <label className="privacy-toggle">
              <input
                type="checkbox"
                checked={policy.enabled}
                onChange={(event) => setPolicy({ ...policy, enabled: event.target.checked })}
              />{" "}
              Enable snapshot storage
            </label>
            <div className="privacy-fields">
              <label>
                Maximum snapshot size (bytes)
                <input
                  type="number"
                  min="1"
                  max="65536"
                  value={policy.max_bytes}
                  onChange={(event) =>
                    setPolicy({ ...policy, max_bytes: Number(event.target.value) })
                  }
                  required
                />
              </label>
              <label>
                Snapshot retention (days)
                <input
                  type="number"
                  min="1"
                  max="30"
                  value={policy.retention_days}
                  onChange={(event) =>
                    setPolicy({ ...policy, retention_days: Number(event.target.value) })
                  }
                  required
                />
              </label>
              <label>
                Fields to redact (comma separated)
                <input
                  value={redactFields}
                  onChange={(event) => setRedactFields(event.target.value)}
                  placeholder="email, phone, address"
                />
              </label>
            </div>
            <button className="button primary" disabled={busy}>
              {busy ? "Saving…" : "Save snapshot policy"}
            </button>
          </form>
          <form className="privacy-card" onSubmit={(event) => void saveRetention(event)}>
            <h3>Retention</h3>
            <p>
              Expired records are removed by the scheduler. Linked records may remain as sanitised
              references after source content is deleted.
            </p>
            <div className="privacy-fields">
              {(["traces_days", "snapshots_days", "run_results_days", "audit_days"] as const).map(
                (field) => (
                  <label key={field}>
                    {field.replaceAll("_", " ")}
                    <input
                      type="number"
                      min="1"
                      max="3650"
                      value={retention[field]}
                      onChange={(event) =>
                        setRetention({ ...retention, [field]: Number(event.target.value) })
                      }
                      required
                    />
                  </label>
                ),
              )}
            </div>
            <button className="button primary" disabled={busy}>
              {busy ? "Saving…" : "Save retention"}
            </button>
          </form>
        </>
      )}
    </section>
  );
}
