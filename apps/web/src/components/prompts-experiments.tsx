"use client";
/* eslint-disable react-hooks/set-state-in-effect -- effects below start async fetches and update only after network completion. */

import Link from "next/link";
import { useParams, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import * as echarts from "echarts";
import { csrfHeader } from "@/lib/csrf";
import {
  comparisonDelta,
  csvDownloadUrl,
  detectVariables,
  previewValidation,
  renderDiff,
} from "@/lib/prompts-experiments";

type Prompt = {
  name: string;
  description?: string | null;
  latest_version: number | null;
  labels: Record<string, number>;
};
type Version = {
  id: string;
  name: string;
  version: number;
  text: string;
  variables: string[];
  author_user_id?: string | null;
  change_note?: string | null;
  created_at: string;
};
type Preview = {
  cases: number;
  configurations: number;
  primary_calls: number;
  judge_calls: number;
  estimate: { currency: string; amount: string; unknown_prices: string[] };
};
type Arm = {
  arm: string;
  run_id: string;
  status: string;
  total_cases: number;
  succeeded: number;
  failed: number;
  cancelled: number;
  skipped: number;
};
type Experiment = {
  id: string;
  status: string;
  work: { configurations: number; primary_calls: number };
  estimate: { amount: string; currency: string; unknown_prices?: string[] };
  arms: Arm[];
  manifest?: Record<string, unknown>;
};
type MetricSet = {
  cases: number;
  scored: number;
  task_completion: number | null;
  error_rate: number | null;
  latency_p95_ms: number | null;
  quality_mean: number | null;
  cost: number | null;
};
type Compare = {
  arms: { arm: string; metrics: MetricSet }[];
  pair: {
    matched: number;
    unmatched_baseline: number;
    unmatched_candidate: number;
    regressed_case_ids: string[];
    improved_case_ids: string[];
  };
  score_distributions: Record<string, { buckets: { min: number; max: number; count: number }[] }>;
  missing_evidence: string[];
};
type Dataset = {
  id: string;
  name: string;
  latest_snapshot?: {
    version: number;
    id: string;
    case_count: number;
    content_digest: string;
  } | null;
};
type Evaluator = {
  name: string;
  version: string;
  description: string;
  config_schema: Record<string, unknown>;
};
type Rubric = { name: string; version: string };

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/tp${path}`, {
    ...init,
    headers: {
      ...(init.body ? { "Content-Type": "application/json" } : {}),
      ...csrfHeader(document.cookie),
      ...init.headers,
    },
    cache: "no-store",
  });
  const contentType = response.headers.get("content-type") ?? "";
  if (!response.ok) {
    const data = contentType.includes("json") ? await response.json().catch(() => ({})) : {};
    throw new Error(data?.error?.message ?? `Request failed (${response.status}).`);
  }
  if (response.status === 204) return undefined as T;
  return (contentType.includes("json") ? response.json() : response.text()) as Promise<T>;
}
const json = (value: unknown) => JSON.stringify(value);
function useRole() {
  const [role, setRole] = useState("viewer");
  const [organizationId, setOrganizationId] = useState("");
  useEffect(() => {
    let live = true;
    Promise.all([
      api<{ memberships: { organization_id: string; role: string }[] }>("/v1/auth/me"),
      api<{ id: string }>("/v1/project"),
      api<{ id: string; organization_id: string }[]>("/v1/projects"),
    ])
      .then(([me, project, projects]) => {
        const org = projects.find((p) => p.id === project.id)?.organization_id ?? "";
        if (live) {
          setOrganizationId(org);
          setRole(me.memberships.find((x) => x.organization_id === org)?.role ?? "viewer");
        }
      })
      .catch(() => {
        if (live) setRole("viewer");
      });
    return () => {
      live = false;
    };
  }, []);
  return {
    role,
    organizationId,
    canEdit: role === "owner" || role === "developer",
    ready: role !== "viewer",
  };
}
function ErrorNotice({ message, retry }: { message: string; retry: () => void }) {
  return (
    <div role="alert" className="notice error">
      {message}{" "}
      <button className="button secondary" onClick={retry}>
        Retry
      </button>
    </div>
  );
}
function PageHeading({ title, subtitle }: { title: string; subtitle: string }) {
  return (
    <header className="page-heading">
      <div>
        <p className="eyebrow">PROMPT ENGINEERING</p>
        <h1>{title}</h1>
        <p className="muted">{subtitle}</p>
      </div>
    </header>
  );
}

export function PromptList() {
  const { canEdit, ready } = useRole();
  const router = useRouter();
  const [rows, setRows] = useState<Prompt[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setRows((await api<{ items: Prompt[] }>("/v1/prompts")).items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Prompts are unavailable.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const vars = detectVariables(text);
      await api("/v1/prompts", {
        method: "POST",
        body: json({
          name: name.trim(),
          description: description.trim() || null,
          text,
          variables: vars,
          change_note: note.trim() || null,
        }),
      });
      router.push(`/prompts/${encodeURIComponent(name.trim())}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Prompt validation failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="workspace">
      <PageHeading
        title="Prompts"
        subtitle="Version instructions, promote labels, and track every change."
      />
      {error && <ErrorNotice message={error} retry={() => void load()} />}
      {loading ? (
        <p role="status">Loading prompts…</p>
      ) : rows.length === 0 ? (
        <div className="empty-state">
          <h2>No prompts yet</h2>
          <p>Create a versioned prompt to use in an experiment.</p>
        </div>
      ) : (
        <div className="data-card">
          <table>
            <thead>
              <tr>
                <th>Prompt</th>
                <th>Latest</th>
                <th>Development</th>
                <th>Production</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((row) => (
                <tr key={row.name}>
                  <td>
                    <Link href={`/prompts/${encodeURIComponent(row.name)}`} className="text-link">
                      {row.name}
                    </Link>
                    <small>{row.description}</small>
                  </td>
                  <td>v{row.latest_version ?? "—"}</td>
                  <td>{row.labels.development ? `v${row.labels.development}` : "Unassigned"}</td>
                  <td>{row.labels.production ? `v${row.labels.production}` : "Unassigned"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {ready && canEdit && (
        <section className="panel prompt-create">
          <h2>Create prompt</h2>
          <form className="stack-form" onSubmit={(e) => void create(e)}>
            <label>
              Prompt name
              <input
                aria-label="Prompt name"
                required
                pattern="[a-z0-9][a-z0-9_.\-]{0,63}"
                value={name}
                onChange={(e) => setName(e.target.value)}
              />
            </label>
            <label>
              Description
              <input value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <label>
              Prompt text
              <textarea required rows={6} value={text} onChange={(e) => setText(e.target.value)} />
            </label>
            <p className="muted">
              Detected variables: {detectVariables(text).join(", ") || "none"}
            </p>
            <label>
              Change note
              <input value={note} onChange={(e) => setNote(e.target.value)} />
            </label>
            <button className="button primary" disabled={busy}>
              {busy ? "Creating…" : "Create prompt"}
            </button>
          </form>
        </section>
      )}
    </section>
  );
}

export function PromptDetail() {
  const params = useParams<{ name: string }>();
  const name = decodeURIComponent(params.name);
  const { canEdit, organizationId } = useRole();
  const [versions, setVersions] = useState<Version[]>([]);
  const [labels, setLabels] = useState<Record<string, number>>({});
  const [diff, setDiff] = useState("");
  const [from, setFrom] = useState(1);
  const [to, setTo] = useState(1);
  const [hist, setHist] = useState<
    {
      label: string;
      from_version: number | null;
      to_version: number;
      created_at: string;
      actor: string;
    }[]
  >([]);
  const [text, setText] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [v, p] = await Promise.all([
        api<{ items: Version[] }>(`/v1/prompts/${encodeURIComponent(name)}/versions`),
        api<Prompt>(`/v1/prompts/${encodeURIComponent(name)}`),
      ]);
      setVersions(v.items);
      setLabels(p.labels);
      setFrom(v.items[0]?.version ?? 1);
      setTo(v.items.at(-1)?.version ?? 1);
      const h = await Promise.all(
        ["development", "production"].map(
          async (label) =>
            [
              label,
              (
                await api<{
                  items: { from_version: number | null; to_version: number; created_at: string }[];
                }>(`/v1/prompts/${encodeURIComponent(name)}/labels/${label}/history`)
              ).items,
            ] as const,
        ),
      );
      let audit: {
        action: string;
        target_id: string;
        actor_user_id: string | null;
        actor_key_id: string | null;
        metadata: Record<string, unknown>;
      }[] = [];
      try {
        if (organizationId)
          audit = (
            await api<{ items: typeof audit }>(
              `/v1/audit?organization_id=${encodeURIComponent(organizationId)}&project_id=${encodeURIComponent((p as Prompt & { id: string }).id)}&limit=100`,
            )
          ).items;
      } catch {
        /* The prompt history endpoint remains available when audit access is restricted. */
      }
      setHist(
        h
          .flatMap(([label, items]) =>
            items.map((item) => {
              const event = audit.find(
                (x) =>
                  x.action === "prompt.label_moved" &&
                  x.target_id === (p as Prompt & { id: string }).id &&
                  x.metadata.label === label &&
                  x.metadata.to_version === item.to_version &&
                  x.metadata.from_version === item.from_version,
              );
              const actor = event?.actor_user_id
                ? `User ${event.actor_user_id.slice(0, 8)}`
                : event?.actor_key_id
                  ? `API key ${event.actor_key_id.slice(0, 8)}`
                  : "Not available";
              return { ...item, label, actor };
            }),
          )
          .sort((a, b) => a.created_at.localeCompare(b.created_at)),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Prompt details are unavailable.");
    } finally {
      setLoading(false);
    }
  }, [name, organizationId]);
  useEffect(() => {
    void load();
  }, [load]);
  useEffect(() => {
    if (versions.length < 2) {
      setDiff("");
      return;
    }
    let live = true;
    api<{ diff: string }>(`/v1/prompts/${encodeURIComponent(name)}/diff?from=${from}&to=${to}`)
      .then((r) => {
        if (live) setDiff(r.diff);
      })
      .catch((e) => {
        if (live) setError(e instanceof Error ? e.message : "Diff is unavailable.");
      });
    return () => {
      live = false;
    };
  }, [from, name, to, versions.length]);
  async function refresh() {
    await load();
  }
  async function addVersion(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await api(`/v1/prompts/${encodeURIComponent(name)}/versions`, {
        method: "POST",
        body: json({ text, variables: detectVariables(text), change_note: note.trim() || null }),
      });
      setText("");
      setNote("");
      setMessage("New prompt version saved.");
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Version validation failed.");
    } finally {
      setBusy(false);
    }
  }
  async function move(label: string, version: number) {
    if (!window.confirm(`Move ${label} to prompt version ${version}?`)) return;
    setError("");
    try {
      await api(`/v1/prompts/${encodeURIComponent(name)}/labels/${label}`, {
        method: "PUT",
        body: json({ version }),
      });
      setMessage(`${label} now points to v${version}.`);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Label update failed.");
    }
  }
  async function rollback(label: string) {
    if (!window.confirm(`Roll back the ${label} label to its previous version?`)) return;
    try {
      await api(`/v1/prompts/${encodeURIComponent(name)}/labels/${label}/rollback`, {
        method: "POST",
        body: "{}",
      });
      setMessage(`${label} label rolled back.`);
      await refresh();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Rollback failed.");
    }
  }
  const lines = renderDiff(diff);
  return (
    <section className="workspace">
      <PageHeading
        title={name}
        subtitle="Immutable prompt versions with explicit development and production labels."
      />
      <p>
        <Link className="text-link" href="/prompts">
          ← All prompts
        </Link>
      </p>
      {error && <ErrorNotice message={error} retry={() => void refresh()} />}
      {message && (
        <p className="notice success" role="status">
          {message}
        </p>
      )}
      {loading ? (
        <p role="status">Loading prompt versions…</p>
      ) : (
        <>
          <section className="panel">
            <div className="section-title">
              <h2>Versions</h2>
              <span>{versions.length} saved</span>
            </div>
            <div className="data-card">
              <table>
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Author</th>
                    <th>Created</th>
                    <th>Change note</th>
                    <th>Variables</th>
                  </tr>
                </thead>
                <tbody>
                  {versions.map((v) => (
                    <tr key={v.version}>
                      <td>v{v.version}</td>
                      <td>{v.author_user_id ? v.author_user_id.slice(0, 8) : "API key"}</td>
                      <td>{new Date(v.created_at).toLocaleString()}</td>
                      <td>{v.change_note || "—"}</td>
                      <td>{v.variables.join(", ") || "none"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          {versions.length > 1 && (
            <section className="panel" aria-label="Prompt diff">
              <div className="section-title">
                <h2>Compare versions</h2>
                <div className="inline-controls">
                  <label>
                    From
                    <select
                      aria-label="Diff from version"
                      value={from}
                      onChange={(e) => setFrom(Number(e.target.value))}
                    >
                      {versions.map((v) => (
                        <option key={v.version} value={v.version}>
                          v{v.version}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label>
                    To
                    <select
                      aria-label="Diff to version"
                      value={to}
                      onChange={(e) => setTo(Number(e.target.value))}
                    >
                      {versions.map((v) => (
                        <option key={v.version} value={v.version}>
                          v{v.version}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
              </div>
              <div className="diff-grid">
                <div>
                  <h3>v{from}</h3>
                  <pre>{versions.find((v) => v.version === from)?.text}</pre>
                </div>
                <div>
                  <h3>v{to}</h3>
                  <pre>{versions.find((v) => v.version === to)?.text}</pre>
                </div>
              </div>
              <h3>Line changes</h3>
              <ol className="diff-lines">
                {lines.map((line, i) => (
                  <li className={`diff-${line.kind}`} key={`${i}-${line.kind}`}>
                    <b>
                      {line.kind === "added"
                        ? "Added"
                        : line.kind === "removed"
                          ? "Removed"
                          : "Unchanged"}
                      :
                    </b>{" "}
                    <code>{line.text || "(blank line)"}</code>
                  </li>
                ))}
              </ol>
            </section>
          )}
          <section className="panel">
            <h2>Labels</h2>
            <div className="label-grid">
              {(["development", "production"] as const).map((label) => (
                <div className="label-card" key={label}>
                  <h3>{label}</h3>
                  <p>Current: {labels[label] ? `v${labels[label]}` : "Unassigned"}</p>
                  {canEdit && (
                    <>
                      <label>
                        Promote version
                        <select
                          aria-label={`${label} version`}
                          value={labels[label] ?? ""}
                          onChange={(e) =>
                            e.target.value && void move(label, Number(e.target.value))
                          }
                        >
                          <option value="">Select version</option>
                          {versions.map((v) => (
                            <option key={v.version} value={v.version}>
                              v{v.version}
                            </option>
                          ))}
                        </select>
                      </label>
                      <button
                        className="quiet-button"
                        disabled={hist.filter((x) => x.label === label).length < 2}
                        onClick={() => void rollback(label)}
                      >
                        Rollback {label}
                      </button>
                    </>
                  )}
                </div>
              ))}
            </div>
            <h3>Label history</h3>
            {hist.length ? (
              <div className="data-card">
                <table>
                  <thead>
                    <tr>
                      <th>Label</th>
                      <th>From → to</th>
                      <th>When</th>
                      <th>Who</th>
                    </tr>
                  </thead>
                  <tbody>
                    {hist.map((h, i) => (
                      <tr key={`${h.label}-${h.created_at}-${i}`}>
                        <td>{h.label}</td>
                        <td>
                          {h.from_version ? `v${h.from_version}` : "Unassigned"} → v{h.to_version}
                        </td>
                        <td>{new Date(h.created_at).toLocaleString()}</td>
                        <td>{h.actor}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p className="muted">No label changes have been recorded yet.</p>
            )}
          </section>
          {canEdit && (
            <section className="panel">
              <h2>New version</h2>
              <form className="stack-form" onSubmit={(e) => void addVersion(e)}>
                <label>
                  Prompt text
                  <textarea
                    aria-label="New prompt text"
                    rows={7}
                    required
                    value={text}
                    onChange={(e) => setText(e.target.value)}
                  />
                </label>
                <p>Detected variables: {detectVariables(text).join(", ") || "none"}</p>
                <label>
                  Change note
                  <input
                    aria-label="Change note"
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                </label>
                <button className="button primary" disabled={busy}>
                  {busy ? "Saving…" : "Save new version"}
                </button>
              </form>
            </section>
          )}
        </>
      )}
    </section>
  );
}

export function ExperimentList() {
  const [rows, setRows] = useState<Experiment[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setRows((await api<{ items: Experiment[] }>("/v1/experiments?limit=50")).items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Experiments are unavailable.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    void load();
  }, [load]);
  return (
    <section className="workspace">
      <PageHeading
        title="Experiments"
        subtitle="Run frozen prompt and model configurations, then inspect paired outcomes."
      />
      <p>
        <Link className="button primary" href="/experiments/new">
          New experiment
        </Link>
      </p>
      {error && <ErrorNotice message={error} retry={() => void load()} />}
      {loading ? (
        <p role="status">Loading experiments…</p>
      ) : rows.length ? (
        <div className="data-card">
          <table>
            <thead>
              <tr>
                <th>Experiment</th>
                <th>Status</th>
                <th>Arms</th>
                <th>Primary calls</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>
                    <Link className="text-link" href={`/experiments/${r.id}`}>
                      {r.id.slice(0, 8)}
                    </Link>
                  </td>
                  <td>{r.status}</td>
                  <td>{r.work.configurations}</td>
                  <td>{r.work.primary_calls}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="empty-state">
          <h2>No experiments yet</h2>
          <p>Choose a frozen dataset snapshot and compare prompt versions.</p>
          <Link className="button" href="/experiments/new">
            Create an experiment
          </Link>
        </div>
      )}
    </section>
  );
}

export function NewExperiment() {
  const router = useRouter();
  const { canEdit, ready } = useRole();
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [prompts, setPrompts] = useState<Prompt[]>([]);
  const [evaluators, setEvaluators] = useState<Evaluator[]>([]);
  const [rubrics, setRubrics] = useState<Rubric[]>([]);
  const [dataset, setDataset] = useState("");
  const [selectedPrompts, setSelectedPrompts] = useState<string[]>([]);
  const [models, setModels] = useState<string[]>(["mock-support-v1", "mock-support-v2"]);
  const [selectedEvaluators, setSelectedEvaluators] = useState<string[]>(["task_completion"]);
  const [selectedRubrics, setSelectedRubrics] = useState<string[]>([]);
  const [seed, setSeed] = useState("1234");
  const [limit, setLimit] = useState("");
  const [preview, setPreview] = useState<Preview | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    Promise.all([
      api<{ items: Dataset[] }>("/v1/datasets?limit=100"),
      api<{ items: Prompt[] }>("/v1/prompts"),
      api<Evaluator[]>("/v1/evaluators"),
      api<Rubric[]>("/v1/judge-rubrics"),
    ])
      .then(([d, p, e, r]) => {
        if (!live) return;
        setDatasets(d.items.filter((x) => x.latest_snapshot));
        setPrompts(p.items);
        setEvaluators(e);
        setRubrics(r);
      })
      .catch((x) => {
        if (live) setError(x instanceof Error ? x.message : "Experiment inputs are unavailable.");
      })
      .finally(() => {
        if (live) setLoading(false);
      });
    return () => {
      live = false;
    };
  }, []);
  const evaluatorSpecs = useMemo(
    () =>
      selectedEvaluators.map((name) => ({
        name,
        version: evaluators.find((x) => x.name === name)?.version ?? "1",
        config: name === "task_completion" ? {} : {},
      })),
    [evaluators, selectedEvaluators],
  );
  const body = useMemo(
    () => ({
      dataset,
      provider: "mock",
      models,
      prompts: selectedPrompts,
      evaluators: evaluatorSpecs,
      judge_rubrics: selectedRubrics.map((name) => ({
        name,
        version: rubrics.find((r) => r.name === name)?.version ?? "1",
      })),
      seed: Number(seed),
      spending_limit: limit ? { amount: limit, currency: "USD" } : null,
    }),
    [dataset, evaluatorSpecs, limit, models, rubrics, seed, selectedPrompts, selectedRubrics],
  );
  useEffect(() => {
    if (!dataset || !selectedPrompts.length || !models.length) {
      setPreview(null);
      return;
    }
    const timer = setTimeout(() => {
      api<Preview>("/v1/experiments/preview", { method: "POST", body: json(body) })
        .then(setPreview)
        .catch((e) => {
          setPreview(null);
          setError(e instanceof Error ? e.message : "Preview failed.");
        });
    }, 250);
    return () => clearTimeout(timer);
  }, [body, dataset, models.length, selectedPrompts.length]);
  const validation = previewValidation(preview, limit);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!preview || validation) return;
    setBusy(true);
    setError("");
    try {
      const result = await api<{ id: string }>("/v1/experiments", {
        method: "POST",
        body: json({ ...body, name: "Prompt experiment" }),
      });
      router.push(`/experiments/${result.id}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Experiment submission failed.");
    } finally {
      setBusy(false);
    }
  }
  const toggle = (items: string[], set: (v: string[]) => void, value: string) =>
    set(items.includes(value) ? items.filter((x) => x !== value) : [...items, value]);
  return (
    <section className="workspace">
      <PageHeading
        title="New experiment"
        subtitle="Freeze the exact dataset, prompt versions, model choices, and evaluation settings."
      />
      <p>
        <Link className="text-link" href="/experiments">
          ← All experiments
        </Link>
      </p>
      {error && <ErrorNotice message={error} retry={() => setError("")} />}
      {loading ? (
        <p role="status">Loading experiment inputs…</p>
      ) : !canEdit && ready ? (
        <div className="notice">
          Your viewer role can inspect experiments but cannot submit them.
        </div>
      ) : (
        <form className="experiment-builder" onSubmit={(e) => void submit(e)}>
          <div className="panel stack-form">
            <label>
              Frozen dataset snapshot
              <select
                aria-label="Frozen dataset snapshot"
                required
                value={dataset}
                onChange={(e) => setDataset(e.target.value)}
              >
                <option value="">Choose snapshot</option>
                {datasets.map((d) => (
                  <option key={d.id} value={`${d.name}@${d.latest_snapshot!.version}`}>
                    {d.name}@{d.latest_snapshot!.version} · {d.latest_snapshot!.case_count} cases
                  </option>
                ))}
              </select>
            </label>
            <fieldset>
              <legend>Prompt versions</legend>
              {prompts
                .flatMap((p) =>
                  Array.from({ length: p.latest_version ?? 0 }, (_, i) => `${p.name}@${i + 1}`),
                )
                .map((ref) => (
                  <label className="check-row" key={ref}>
                    <input
                      type="checkbox"
                      checked={selectedPrompts.includes(ref)}
                      onChange={() => toggle(selectedPrompts, setSelectedPrompts, ref)}
                    />
                    {ref}
                  </label>
                ))}
            </fieldset>
            <fieldset>
              <legend>Models</legend>
              {["mock-support-v1", "mock-support-v2", "mock-support-v3"].map((model) => (
                <label className="check-row" key={model}>
                  <input
                    type="checkbox"
                    checked={models.includes(model)}
                    onChange={() => toggle(models, setModels, model)}
                  />
                  {model} · fictional offline model
                </label>
              ))}
              {["openai", "ollama"].map((provider) => (
                <label className="check-row disabled-option" key={provider}>
                  <input type="checkbox" disabled />
                  {provider} live provider · disabled; live providers are not enabled
                </label>
              ))}
            </fieldset>
            <fieldset>
              <legend>Evaluators</legend>
              {evaluators.map((item) => (
                <label className="check-row" key={item.name}>
                  <input
                    type="checkbox"
                    checked={selectedEvaluators.includes(item.name)}
                    onChange={() => toggle(selectedEvaluators, setSelectedEvaluators, item.name)}
                  />
                  {item.name} · {item.description}
                </label>
              ))}
            </fieldset>
            <fieldset>
              <legend>Optional judge rubrics (simulated offline judge)</legend>
              {rubrics.map((item) => (
                <label className="check-row" key={item.name}>
                  <input
                    type="checkbox"
                    checked={selectedRubrics.includes(item.name)}
                    onChange={() => toggle(selectedRubrics, setSelectedRubrics, item.name)}
                  />
                  {item.name} · simulated judge
                </label>
              ))}
            </fieldset>
            <label>
              Random seed
              <input
                aria-label="Random seed"
                type="number"
                min="0"
                value={seed}
                onChange={(e) => setSeed(e.target.value)}
              />
            </label>
            <label>
              Spending limit (USD, required if preview is paid)
              <input
                aria-label="Spending limit"
                type="number"
                min="0"
                step="0.01"
                value={limit}
                onChange={(e) => setLimit(e.target.value)}
              />
            </label>
          </div>
          <aside className="panel preview-panel" aria-label="Live preview">
            <p className="eyebrow">LIVE PREVIEW</p>
            <h2>Work estimate</h2>
            {!preview ? (
              <p role="status">
                {dataset ? "Calculating preview…" : "Select a frozen snapshot to preview work."}
              </p>
            ) : (
              <dl>
                <dt>Snapshot cases</dt>
                <dd>{preview.cases}</dd>
                <dt>Configurations</dt>
                <dd>{preview.configurations}</dd>
                <dt>Primary calls</dt>
                <dd>
                  {preview.cases} × {preview.configurations} = {preview.primary_calls}
                </dd>
                <dt>Expected judge calls</dt>
                <dd>{preview.judge_calls}</dd>
                <dt>Estimated cost</dt>
                <dd>
                  {preview.estimate.currency} {preview.estimate.amount}
                </dd>
              </dl>
            )}
            {preview?.estimate.unknown_prices.map((x) => (
              <p role="alert" key={x}>
                Unknown price: {x}
              </p>
            ))}
            {validation && <p className="notice error">{validation}</p>}
            <button
              className="button primary"
              disabled={!ready || !canEdit || busy || !preview || Boolean(validation)}
            >
              {busy ? "Submitting…" : "Create experiment"}
            </button>
          </aside>
        </form>
      )}
    </section>
  );
}

function useExperiment(id: string) {
  const [experiment, setExperiment] = useState<Experiment | null>(null);
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    try {
      setExperiment(await api<Experiment>(`/v1/experiments/${encodeURIComponent(id)}`));
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Experiment unavailable.");
    }
  }, [id]);
  useEffect(() => {
    void load();
    const timer = setInterval(() => void load(), 2000);
    return () => clearInterval(timer);
  }, [load]);
  return { experiment, error, reload: load };
}
export function ExperimentDetail() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { experiment, error, reload } = useExperiment(id);
  const { canEdit } = useRole();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  async function action(suffix: string) {
    setBusy(true);
    setMessage("");
    try {
      const r = await api<{ id?: string }>(`/v1/experiments/${id}/${suffix}`, {
        method: "POST",
        body: "{}",
      });
      setMessage(suffix === "rerun" && r.id ? `Rerun created: ${r.id}` : "Cancellation requested.");
      if (suffix === "rerun" && r.id) router.push(`/experiments/${r.id}`);
      else await reload();
    } catch (e) {
      setMessage(e instanceof Error ? e.message : "Action failed.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="workspace">
      <PageHeading
        title="Experiment details"
        subtitle="Live arm progress, frozen manifest, and sanitized outcome exports."
      />
      <p>
        <Link className="text-link" href="/experiments">
          ← All experiments
        </Link>
      </p>
      {error ? (
        <ErrorNotice message={error} retry={() => void reload()} />
      ) : !experiment ? (
        <p role="status">Loading experiment…</p>
      ) : (
        <>
          <div className="summary-strip">
            <div>
              <small>Status</small>
              <b>{experiment.status}</b>
            </div>
            <div>
              <small>Arms</small>
              <b>{experiment.arms.length}</b>
            </div>
            <div>
              <small>Primary calls</small>
              <b>{experiment.work.primary_calls}</b>
            </div>
          </div>
          <section className="panel">
            <div className="section-title">
              <h2>Arm progress</h2>
              <Link className="button secondary" href={`/experiments/${id}/compare`}>
                Compare arms
              </Link>
            </div>
            <div className="data-card">
              <table>
                <thead>
                  <tr>
                    <th>Arm</th>
                    <th>Status</th>
                    <th>Progress</th>
                    <th>Failed</th>
                  </tr>
                </thead>
                <tbody>
                  {experiment.arms.map((a) => (
                    <tr key={a.arm}>
                      <td>{a.arm}</td>
                      <td>{a.status}</td>
                      <td>
                        {a.succeeded + a.failed + a.cancelled + a.skipped} / {a.total_cases}
                      </td>
                      <td>{a.failed}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <h2>Experiment manifest</h2>
            <Manifest manifest={experiment.manifest ?? {}} />
          </section>
          <section className="panel actions-row">
            <Link
              className="button secondary"
              href={`/api/tp/v1/experiments/${id}/export.json`}
              download
            >
              Download JSON
            </Link>
            <a className="button secondary" href={csvDownloadUrl(id)} download>
              Download CSV
            </a>
            {canEdit && (
              <>
                <button
                  className="button"
                  disabled={
                    busy || ["succeeded", "failed", "cancelled"].includes(experiment.status)
                  }
                  onClick={() => void action("cancel")}
                >
                  Cancel experiment
                </button>
                <button className="button" disabled={busy} onClick={() => void action("rerun")}>
                  Rerun
                </button>
              </>
            )}
          </section>
          {message && <p role="status">{message}</p>}
        </>
      )}
    </section>
  );
}
function Manifest({ manifest }: { manifest: Record<string, unknown> }) {
  return (
    <dl className="manifest-grid">
      {Object.entries(manifest).map(([key, value]) => (
        <div key={key}>
          <dt>{key.replaceAll("_", " ")}</dt>
          <dd>
            <code>{typeof value === "string" ? value : JSON.stringify(value)}</code>
          </dd>
        </div>
      ))}
    </dl>
  );
}

export function ExperimentComparison() {
  const { id } = useParams<{ id: string }>();
  const search = useSearchParams();
  const { experiment } = useExperiment(id);
  const { role } = useRole();
  const [baseline, setBaseline] = useState(search.get("baseline") ?? "");
  const [candidate, setCandidate] = useState(search.get("candidate") ?? "");
  const [data, setData] = useState<Compare | null>(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);
  useEffect(() => {
    if (!experiment?.arms.length) return;
    setBaseline((v) => v || experiment.arms[0].arm);
    setCandidate((v) => v || experiment.arms[1]?.arm || experiment.arms[0].arm);
  }, [experiment]);
  const load = useCallback(async () => {
    if (!baseline || !candidate) return;
    setLoading(true);
    setError("");
    try {
      const result = await api<Compare>(
        `/v1/experiments/${id}/comparison?baseline=${encodeURIComponent(baseline)}&candidate=${encodeURIComponent(candidate)}`,
      );
      setData(result);
      const url = new URL(window.location.href);
      url.searchParams.set("baseline", baseline);
      url.searchParams.set("candidate", candidate);
      window.history.replaceState({}, "", url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Comparison unavailable.");
    } finally {
      setLoading(false);
    }
  }, [baseline, candidate, id]);
  useEffect(() => {
    if (baseline && candidate) void load();
  }, [baseline, candidate, load]);
  const metricRows: { label: string; key: keyof MetricSet; higher: boolean }[] = [
    { label: "Task completion", key: "task_completion", higher: true },
    { label: "Error rate", key: "error_rate", higher: false },
    { label: "p95 latency (ms)", key: "latency_p95_ms", higher: false },
    { label: "Quality mean", key: "quality_mean", higher: true },
    { label: "Cost", key: "cost", higher: false },
  ];
  const b = data?.arms.find((a) => a.arm === baseline)?.metrics;
  const c = data?.arms.find((a) => a.arm === candidate)?.metrics;
  return (
    <section className="workspace">
      <PageHeading
        title="Comparison"
        subtitle="Paired evidence across matching cases in two experiment arms."
      />
      <p>
        <Link className="text-link" href={`/experiments/${id}`}>
          ← Experiment details
        </Link>
      </p>
      {experiment && (
        <div className="panel comparison-selectors">
          <label>
            Baseline arm
            <select
              aria-label="Baseline arm"
              value={baseline}
              onChange={(e) => setBaseline(e.target.value)}
            >
              {experiment.arms.map((a) => (
                <option key={a.arm}>{a.arm}</option>
              ))}
            </select>
          </label>
          <label>
            Candidate arm
            <select
              aria-label="Candidate arm"
              value={candidate}
              onChange={(e) => setCandidate(e.target.value)}
            >
              {experiment.arms.map((a) => (
                <option key={a.arm}>{a.arm}</option>
              ))}
            </select>
          </label>
        </div>
      )}
      {error && <ErrorNotice message={error} retry={() => void load()} />}
      {loading && <p role="status">Loading comparison…</p>}
      {data && (
        <>
          {data.missing_evidence.length > 0 && (
            <div className="notice error" role="alert">
              <b>Missing evidence</b>
              <ul>
                {data.missing_evidence.map((x) => (
                  <li key={x}>{x}</li>
                ))}
              </ul>
            </div>
          )}
          <section className="panel">
            <h2>Metrics</h2>
            <div className="data-card">
              <table>
                <thead>
                  <tr>
                    <th>Metric</th>
                    <th>Baseline</th>
                    <th>Candidate</th>
                    <th>Change</th>
                  </tr>
                </thead>
                <tbody>
                  {metricRows.map((row) => {
                    const base = b?.[row.key] as number | null | undefined;
                    const cand = c?.[row.key] as number | null | undefined;
                    const delta = comparisonDelta(base ?? null, cand ?? null, row.higher);
                    return (
                      <tr key={row.key}>
                        <th>{row.label}</th>
                        <td>{base == null ? "—" : Number(base).toFixed(3)}</td>
                        <td>{cand == null ? "—" : Number(cand).toFixed(3)}</td>
                        <td>
                          <span className={`direction-${delta.direction}`}>
                            {delta.text} · {delta.direction}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>
          <section className="panel">
            <h2>Score distribution</h2>
            {Object.entries(data.score_distributions).map(([arm, distribution]) => (
              <div className="histogram" key={arm}>
                <h3>{arm}</h3>
                <ScoreHistogram arm={arm} buckets={distribution.buckets} />
                <details>
                  <summary>Score distribution data table</summary>
                  <table>
                    <thead>
                      <tr>
                        <th>Score range</th>
                        <th>Count</th>
                      </tr>
                    </thead>
                    <tbody>
                      {distribution.buckets.map((bucket) => (
                        <tr key={bucket.min}>
                          <td>
                            {bucket.min}–{bucket.max}
                          </td>
                          <td>{bucket.count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </details>
              </div>
            ))}
          </section>
          <section className="panel">
            <h2>Paired changes</h2>
            <p>
              Matched cases: {data.pair.matched} · unmatched baseline:{" "}
              {data.pair.unmatched_baseline} · unmatched candidate: {data.pair.unmatched_candidate}
            </p>
            <div className="paired-lists">
              <div>
                <h3>Regressed cases ({data.pair.regressed_case_ids.length})</h3>
                {data.pair.regressed_case_ids.length ? (
                  data.pair.regressed_case_ids.map((caseId) => (
                    <p key={caseId}>
                      <Link
                        className="text-link"
                        href={`/evaluations/${experiment?.arms.find((a) => a.arm === candidate)?.run_id}?case=${encodeURIComponent(caseId)}`}
                      >
                        {caseId}
                      </Link>
                      {role !== "viewer" && (
                        <span className="muted"> · raw outputs available in run details</span>
                      )}
                    </p>
                  ))
                ) : (
                  <p>No regressed cases.</p>
                )}
              </div>
              <div>
                <h3>Improved cases ({data.pair.improved_case_ids.length})</h3>
                {data.pair.improved_case_ids.length ? (
                  data.pair.improved_case_ids.map((caseId) => (
                    <p key={caseId}>
                      <Link
                        className="text-link"
                        href={`/evaluations/${experiment?.arms.find((a) => a.arm === candidate)?.run_id}?case=${encodeURIComponent(caseId)}`}
                      >
                        {caseId}
                      </Link>
                    </p>
                  ))
                ) : (
                  <p>No improved cases.</p>
                )}
              </div>
            </div>
          </section>
        </>
      )}
    </section>
  );
}

function ScoreHistogram({
  arm,
  buckets,
}: {
  arm: string;
  buckets: { min: number; max: number; count: number }[];
}) {
  const element = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!element.current) return;
    const chart = echarts.init(element.current, undefined, { renderer: "canvas" });
    chart.setOption({
      animation: false,
      aria: { enabled: true, description: `Score histogram for ${arm}.` },
      grid: { left: 38, right: 16, top: 20, bottom: 34 },
      xAxis: {
        type: "category",
        data: buckets.map((x) => `${x.min.toFixed(1)}–${x.max.toFixed(1)}`),
        name: "Score",
      },
      yAxis: { type: "value", name: "Cases", minInterval: 1 },
      tooltip: { trigger: "axis" },
      series: [
        {
          type: "bar",
          data: buckets.map((x) => x.count),
          itemStyle: { color: "#147d79" },
          barMaxWidth: 44,
        },
      ],
    });
    const observer = new ResizeObserver(() => chart.resize());
    observer.observe(element.current);
    return () => {
      observer.disconnect();
      chart.dispose();
    };
  }, [arm, buckets]);
  return (
    <div
      ref={element}
      role="img"
      aria-label={`Score histogram for ${arm}`}
      style={{ width: "100%", height: 220 }}
    />
  );
}
