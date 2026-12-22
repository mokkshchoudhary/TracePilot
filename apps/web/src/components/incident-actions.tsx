"use client";
import { useState } from "react";
import { csrfHeader } from "@/lib/csrf";
import type { Incident } from "@/lib/incidents";

export function canActOnIncident(role: string, status: Incident["status"]) {
  return (role === "owner" || role === "developer") && status !== "resolved";
}
export function IncidentActions({ incident, role }: { incident: Incident; role: string }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function run(action: "acknowledge" | "resolve") {
    setBusy(true);
    setError("");
    try {
      const response = await fetch(`/api/tp/v1/incidents/${incident.id}/${action}`, {
        method: "POST",
        headers: csrfHeader(document.cookie),
      });
      const data = await response.json().catch(() => null);
      if (!response.ok)
        throw new Error(data?.error?.message ?? `Could not ${action} incident. Retry.`);
      window.location.reload();
    } catch (e) {
      setError(e instanceof Error ? e.message : `Could not ${action} incident.`);
    } finally {
      setBusy(false);
    }
  }
  if (!canActOnIncident(role, incident.status)) return null;
  return (
    <div className="incident-actions">
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {incident.status === "open" && (
        <button className="button" disabled={busy} onClick={() => void run("acknowledge")}>
          Acknowledge
        </button>
      )}
      <button className="button primary" disabled={busy} onClick={() => void run("resolve")}>
        Resolve
      </button>
    </div>
  );
}
