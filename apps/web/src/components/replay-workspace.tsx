"use client";

import { csrfHeader } from "@/lib/csrf";
import { useCallback, useEffect, useMemo, useState } from "react";

export type ReplayRecord = {
  id: string;
  status: string;
  source: string;
  original: {
    status: string;
    trace_id: string | null;
    model: string | null;
    prompt_ref: string | null;
    duration_ms: number | null;
    status_value: string | null;
    input_tokens: number | null;
    output_tokens: number | null;
  };
  candidate: { model?: string; prompt_ref?: string; provider?: string };
  outcome: {
    duration_ms?: number;
    status?: string;
    input_tokens?: number | null;
    output_tokens?: number | null;
    estimated_cost?: string | null;
    evaluator_scores?: Record<string, number>;
    score_changes?: Record<string, { baseline: number | null; candidate: number } | null>;
  };
  blocked_tool_calls: { name: string; reason: string }[];
  replay_trace_id: string | null;
};

export function missingReplayReason(code: string, fallback?: string) {
  const reasons: Record<string, string> = {
    content_expired:
      "Stored snapshot content has expired. Choose a synthetic dataset case or manual sanitised input.",
    retention_deleted:
      "Stored content was removed by the project retention policy. Choose another replay source.",
    snapshot_storage_disabled:
      "Snapshot storage is unavailable because encryption is not configured. Choose a synthetic dataset case or manual sanitised input.",
  };
  // Known missing-content codes get guidance; anything else shows the API's own message.
  return (
    reasons[code] ?? fallback ?? "Replay content is unavailable. Choose another replay source."
  );
}

function money(value?: string | null) {
  if (value == null) return "Unknown";
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed.toFixed(6) : value;
}

export function ReplayComparison({ replay }: { replay: ReplayRecord }) {
  const scoreEntries = Object.entries(replay.outcome.score_changes ?? {});
  return (
    <section className="replay-comparison" aria-label="Replay comparison">
      <div className="replay-columns">
        <article className="replay-side">
          <div className="eyebrow">ORIGINAL</div>
          <h3>Recorded request</h3>
          <dl>
            <dt>Model</dt>
            <dd>{replay.original.model ?? "Unknown"}</dd>
            <dt>Prompt reference</dt>
            <dd>{replay.original.prompt_ref ?? "Unknown"}</dd>
            <dt>Timing</dt>
            <dd>
              {replay.original.duration_ms == null
                ? "Unknown"
                : `${replay.original.duration_ms.toFixed(1)} ms`}
            </dd>
            <dt>Status</dt>
            <dd>{replay.original.status_value ?? replay.original.status}</dd>
            <dt>Tokens</dt>
            <dd>
              {replay.original.input_tokens ?? "—"} in / {replay.original.output_tokens ?? "—"} out
            </dd>
            <dt>Cost</dt>
            <dd>Not recorded</dd>
          </dl>
        </article>
        <article className="replay-side candidate">
          <div className="eyebrow">CANDIDATE</div>
          <h3>{replay.candidate.model ?? "Mock model"}</h3>
          <dl>
            <dt>Model</dt>
            <dd>{replay.candidate.model ?? "mock-medium"}</dd>
            <dt>Prompt reference</dt>
            <dd>{replay.candidate.prompt_ref ?? "Manual"}</dd>
            <dt>Timing</dt>
            <dd>
              {replay.outcome.duration_ms == null
                ? "Unknown"
                : `${replay.outcome.duration_ms.toFixed(1)} ms`}
            </dd>
            <dt>Status</dt>
            <dd>{replay.outcome.status ?? replay.status}</dd>
            <dt>Tokens</dt>
            <dd>
              {replay.outcome.input_tokens ?? "—"} in / {replay.outcome.output_tokens ?? "—"} out
            </dd>
            <dt>Estimated cost</dt>
            <dd>{money(replay.outcome.estimated_cost)}</dd>
          </dl>
        </article>
      </div>
      <section className="replay-scores">
        <h3>Score changes</h3>
        {scoreEntries.length ? (
          <ul>
            {scoreEntries.map(([name, change]) => (
              <li key={name}>
                <b>{name}</b>:{" "}
                {change?.baseline == null ? "No baseline" : change.baseline.toFixed(3)} →{" "}
                {change?.candidate.toFixed(3) ?? "—"}
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No score comparison was returned.</p>
        )}
      </section>
      <section className="blocked-tools">
        <h3>Blocked tool calls</h3>
        {replay.blocked_tool_calls.length ? (
          <ul>
            {replay.blocked_tool_calls.map((call, index) => (
              <li key={`${call.name}-${index}`}>
                <code>{call.name}</code>
                <span>{call.reason.replaceAll("_", " ")}</span>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No tool calls were requested.</p>
        )}
        <p className="safe-replay-note">
          No real tools were executed. Replay uses the mock model and recorded tool responses only.
        </p>
      </section>
      {replay.replay_trace_id && replay.original.trace_id && (
        <p className="replay-links">
          Replay trace{" "}
          <a
            href={`/traces/${replay.replay_trace_id}?replay_of=${encodeURIComponent(replay.original.trace_id)}`}
          >
            {replay.replay_trace_id}
          </a>{" "}
          · original trace{" "}
          <a href={`/traces/${replay.original.trace_id}`}>{replay.original.trace_id}</a>
        </p>
      )}
    </section>
  );
}

type Dataset = { id: string; name: string; latest_snapshot?: { version: number } | null };
type Case = { id: string; external_id: string; task: string; input: unknown };
type Prompt = { name: string; labels?: Record<string, string>; latest_version?: number };

async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/tp${path}`, {
    ...init,
    cache: "no-store",
    headers: {
      ...(init?.body ? { "Content-Type": "application/json" } : {}),
      ...csrfHeader(document.cookie),
      ...init?.headers,
    },
  });
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const code = data?.error?.code ?? "api_error";
    throw Object.assign(new Error(data?.error?.message ?? "The API request failed."), { code });
  }
  return data as T;
}

export function ReplayPanel({
  traceId,
  snapshotId: initialSnapshotId,
  canReplay,
}: {
  traceId: string;
  snapshotId?: string;
  canReplay: boolean;
}) {
  const [source, setSource] = useState<"case" | "snapshot" | "synthetic">("case");
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [cases, setCases] = useState<Case[]>([]);
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  const [datasetId, setDatasetId] = useState("");
  const [caseId, setCaseId] = useState("");
  const [snapshotId, setSnapshotId] = useState(initialSnapshotId ?? "");
  const [promptRef, setPromptRef] = useState("");
  const [model, setModel] = useState("mock-medium");
  const [input, setInput] = useState("");
  const [replays, setReplays] = useState<ReplayRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(
    async function load() {
      setLoading(true);
      setError("");
      try {
        const [replayPage, datasetPage, promptPage] = await Promise.all([
          api<{ items: ReplayRecord[] }>(`/v1/traces/${traceId}/replays`),
          api<{ items: Dataset[] }>("/v1/datasets?limit=100"),
          api<{ items: Prompt[] }>("/v1/prompts").catch(() => ({ items: [] })),
        ]);
        setReplays(replayPage.items);
        setDatasets(datasetPage.items);
        setPrompts(promptPage.items);
        setDatasetId((current) => current || datasetPage.items[0]?.id || "");
      } catch (e) {
        setError(e instanceof Error ? e.message : "Could not load replay data.");
      } finally {
        setLoading(false);
      }
    },
    [traceId],
  );
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  useEffect(() => {
    if (!datasetId) {
      return;
    }
    let live = true;
    queueMicrotask(
      () =>
        void api<{ items: Case[] }>(`/v1/datasets/${datasetId}/cases?limit=100`)
          .then((page) => {
            if (live) {
              setCases(page.items);
              setCaseId((current) => current || page.items[0]?.id || "");
            }
          })
          .catch((e) => {
            if (live) setError(e instanceof Error ? e.message : "Could not load dataset cases.");
          }),
    );
    return () => {
      live = false;
    };
  }, [datasetId]);

  const selectedPrompt = useMemo(() => promptRef.trim(), [promptRef]);
  async function startReplay(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const body: Record<string, unknown> = {
        source: source === "case" ? "case" : source,
        candidate: { provider: "mock", model, prompt_ref: selectedPrompt || "manual" },
      };
      if (source === "case") body.case_id = caseId;
      if (source === "snapshot") body.snapshot_id = snapshotId;
      if (source === "synthetic") body.input = input;
      const result = await api<ReplayRecord>(`/v1/traces/${traceId}/replays`, {
        method: "POST",
        body: JSON.stringify(body),
      });
      setReplays((items) => [result, ...items]);
    } catch (e) {
      const failure = e as Error & { code?: string };
      setError(failure.code ? missingReplayReason(failure.code, failure.message) : failure.message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="replay-panel" aria-labelledby="replay-heading">
      <div className="section-heading">
        <div>
          <div className="eyebrow">SAFE REPRODUCTION</div>
          <h2 id="replay-heading">Replay</h2>
          <p>Compare a synthetic case against this trace with the offline mock model.</p>
        </div>
      </div>
      {!canReplay && (
        <p className="notice">
          Replay is available to owners and developers. Ask an owner to grant access.
        </p>
      )}
      {canReplay && (
        <form className="replay-form" onSubmit={(event) => void startReplay(event)}>
          <label>
            Source
            <select
              value={source}
              onChange={(event) => setSource(event.target.value as typeof source)}
            >
              <option value="case">Synthetic dataset case</option>
              {initialSnapshotId && <option value="snapshot">Stored snapshot</option>}
              <option value="synthetic">Manual sanitised input</option>
            </select>
          </label>
          {source === "case" && (
            <>
              <label>
                Dataset
                <select
                  value={datasetId}
                  onChange={(event) => {
                    setCases([]);
                    setDatasetId(event.target.value);
                    setCaseId("");
                  }}
                >
                  <option value="">Choose dataset</option>
                  {datasets.map((dataset) => (
                    <option key={dataset.id} value={dataset.id}>
                      {dataset.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Dataset case
                <select value={caseId} onChange={(event) => setCaseId(event.target.value)}>
                  <option value="">Choose synthetic case</option>
                  {cases.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.external_id} · {item.task}
                    </option>
                  ))}
                </select>
              </label>
              {datasets.length === 0 && (
                <p className="muted">
                  No dataset found. Create a dataset and add sanitised cases first.
                </p>
              )}
            </>
          )}
          {source === "snapshot" && (
            <label>
              Stored snapshot
              <input
                value={snapshotId}
                onChange={(event) => setSnapshotId(event.target.value)}
                required
              />
            </label>
          )}
          {source === "synthetic" && (
            <label>
              Sanitised input
              <textarea
                value={input}
                onChange={(event) => setInput(event.target.value)}
                required
                maxLength={4000}
                placeholder="Use synthetic data only."
              />
            </label>
          )}
          <label>
            Candidate prompt version
            <input
              value={promptRef}
              onChange={(event) => setPromptRef(event.target.value)}
              list="replay-prompts"
              placeholder="e.g. support@2"
            />
            <datalist id="replay-prompts">
              {prompts.flatMap((prompt) =>
                Array.from({ length: prompt.latest_version ?? 0 }, (_, index) => (
                  <option key={`${prompt.name}-${index + 1}`} value={`${prompt.name}@${index + 1}`}>
                    {prompt.name} · v{index + 1}
                  </option>
                )),
              )}
            </datalist>
          </label>
          <label>
            Model
            <select value={model} onChange={(event) => setModel(event.target.value)}>
              <option value="mock-small">mock-small</option>
              <option value="mock-medium">mock-medium</option>
              <option value="mock-large">mock-large</option>
            </select>
          </label>
          <button
            className="button primary"
            disabled={busy || (source === "case" && (!datasetId || !caseId))}
          >
            {busy ? "Running replay…" : "Start replay"}
          </button>
        </form>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}{" "}
          <button className="quiet-button" onClick={() => void load()}>
            Retry
          </button>
        </p>
      )}
      {loading ? (
        <p className="muted" role="status">
          Loading replay history…
        </p>
      ) : replays.length === 0 ? (
        <p className="muted">No replays yet. Choose a synthetic dataset case to begin.</p>
      ) : (
        <div className="replay-history">
          {replays.map((replay) => (
            <ReplayComparison key={replay.id} replay={replay} />
          ))}
        </div>
      )}
    </section>
  );
}
