"use client";

import { utc } from "@/lib/format";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { csrfHeader } from "@/lib/csrf";
import { useRunProgress, type RunProgress } from "@/lib/run-progress";

type Json = Record<string, unknown>;
type Dataset = {
  id: string;
  name: string;
  description?: string | null;
  case_count: number;
  latest_snapshot?: Snapshot | null;
};
type Snapshot = {
  id: string;
  name: string;
  version: number;
  case_count: number;
  created_at: string;
  content_digest: string;
  note?: string | null;
};
type Case = {
  id: string;
  external_id: string;
  task: string;
  input: Json;
  expected_label?: string | null;
  tags: string[];
  [key: string]: unknown;
};
type Evaluator = {
  name: string;
  version: string;
  description: string;
  required_inputs: string[];
  score_range: number[];
  default_threshold: number;
  config_schema: Json;
};
type Run = RunProgress & {
  name: string;
  snapshot_id: string;
  created_at: string;
  started_at?: string | null;
  finished_at?: string | null;
};
type RunItem = {
  id: string;
  external_id: string;
  status: string;
  attempts: number;
  attempt_history?: unknown[];
  latency_ms?: number | null;
  error_type?: string | null;
  results?: {
    kind: string;
    name: string;
    score?: number | null;
    passed?: boolean | null;
    skipped: boolean;
    skip_reason?: string | null;
    explanation?: string | null;
    simulated: boolean;
    judge_error?: string | null;
  }[];
  content?: Json;
  output?: string | Record<string, unknown> | null;
};

async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch(`/api/tp${path}`, {
    ...init,
    headers: {
      ...(init.body instanceof FormData
        ? {}
        : init.body
          ? { "Content-Type": "application/json" }
          : {}),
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
const body = (value: unknown) => JSON.stringify(value);
const shortDate = (value: string) => utc(value);
const evaluatorConfig = (name: string): Json => {
  if (name === "json_schema") return { schema: { type: "object" } };
  if (name === "keyword") return { keywords: ["synthetic"], mode: "any", case_insensitive: true };
  if (name === "pattern") return { pattern: "synthetic", timeout_seconds: 0.05 };
  if (name === "length") return { unit: "words", min: 1, max: 200 };
  if (name === "task_completion" || name.includes("precision") || name.includes("recall"))
    return { k: 5 };
  return {};
};

function useWorkspaceRole() {
  const [role, setRole] = useState("viewer");
  useEffect(() => {
    let live = true;
    // /v1/project identifies the selected project; /v1/projects maps it to its organisation.
    Promise.all([
      api<{ memberships: { organization_id: string; role: string }[] }>("/v1/auth/me"),
      api<{ id: string }>("/v1/project"),
      api<{ id: string; organization_id: string }[]>("/v1/projects"),
    ])
      .then(([me, project, projects]) => {
        const organizationId = projects.find((p) => p.id === project.id)?.organization_id;
        if (live)
          setRole(
            me.memberships.find((x) => x.organization_id === organizationId)?.role ?? "viewer",
          );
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
    canManage: role === "owner" || role === "developer",
    roleReady: role !== "viewer",
  };
}

function ErrorState({ message, retry }: { message: string; retry?: () => void }) {
  return (
    <div className="notice error" role="alert">
      <span>{message}</span>
      {retry && (
        <button className="button secondary" onClick={retry}>
          Retry
        </button>
      )}
    </div>
  );
}

export function DatasetList() {
  const router = useRouter();
  const { canManage, roleReady } = useWorkspaceRole();
  const [rows, setRows] = useState<Dataset[]>([]);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setRows((await api<{ items: Dataset[] }>("/v1/datasets?limit=100")).items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Datasets are unavailable.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  async function create(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    try {
      const created = await api<Dataset>("/v1/datasets", {
        method: "POST",
        body: body({ name: name.trim(), description: description.trim() || null }),
      });
      router.push(`/datasets/${created.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Dataset could not be created.");
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">EVALUATION WORKSPACE</p>
          <h1>Datasets</h1>
          <p>Keep sanitised examples versioned for repeatable evaluation runs.</p>
        </div>
      </div>
      {error && <ErrorState message={error} retry={load} />}
      {canManage && (
        <form className="panel inline-form dataset-create" onSubmit={create}>
          <label>
            Dataset name
            <input
              aria-label="Dataset name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              pattern="[a-z0-9][a-z0-9_.\-]{0,63}"
              required
            />
          </label>
          <label>
            Description
            <input
              aria-label="Dataset description"
              value={description}
              maxLength={512}
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <button className="button" disabled={!roleReady}>
            Create dataset
          </button>
        </form>
      )}
      <section className="panel">
        <div className="section-heading">
          <h2>Project datasets</h2>
          <span>{rows.length} shown</span>
        </div>
        {loading ? (
          <p className="muted">Loading datasets…</p>
        ) : rows.length === 0 ? (
          <div className="empty-state">
            <h3>No datasets yet</h3>
            <p>Create a dataset, add sanitised cases, then freeze a snapshot before a run.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Dataset</th>
                  <th>Cases</th>
                  <th>Latest snapshot</th>
                  <th>Updated</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {rows.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <Link href={`/datasets/${row.id}`} className="table-link">
                        {row.name}
                      </Link>
                      <small>{row.description || "No description"}</small>
                    </td>
                    <td>{row.case_count}</td>
                    <td>
                      {row.latest_snapshot ? (
                        <span>
                          {row.latest_snapshot.name} · {row.latest_snapshot.case_count} cases
                        </span>
                      ) : (
                        <span className="muted">None</span>
                      )}
                    </td>
                    <td>{row.latest_snapshot ? shortDate(row.latest_snapshot.created_at) : "—"}</td>
                    <td>
                      <Link className="button secondary small" href={`/datasets/${row.id}`}>
                        Open
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

const emptyCase = {
  external_id: "",
  task: "customer_support",
  input: {},
  reference_answer: null,
  expected_tools: null,
  documents: null,
  tags: [],
  source_trace_id: null,
  expected_label: null,
  metadata: {},
};
export function DatasetDetail() {
  const { id } = useParams<{ id: string }>();
  const { canManage } = useWorkspaceRole();
  const [dataset, setDataset] = useState<Dataset | null>(null);
  const [cases, setCases] = useState<Case[]>([]);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [cursor, setCursor] = useState<string | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [filter, setFilter] = useState({ task: "", tag: "", label: "", q: "" });
  const [editor, setEditor] = useState("");
  const [editing, setEditing] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [importResult, setImportResult] = useState<{
    imported: number;
    skipped: number;
    replaced: number;
    row_errors: { line: number; message: string }[];
  } | null>(null);
  const [loading, setLoading] = useState(true);
  const load = useCallback(
    async (after: string | null = null) => {
      setLoading(true);
      setError("");
      try {
        const params = new URLSearchParams({ limit: "50" });
        if (after) params.set("cursor", after);
        Object.entries(filter).forEach(([key, value]) => {
          if (value) params.set(key, value);
        });
        const [d, c, s] = await Promise.all([
          api<Dataset>(`/v1/datasets/${id}`),
          api<{ items: Case[]; next_cursor: string | null }>(`/v1/datasets/${id}/cases?${params}`),
          api<{ items: Snapshot[] }>(`/v1/datasets/${id}/snapshots?limit=50`),
        ]);
        setDataset(d);
        setCases(c.items);
        setNext(c.next_cursor);
        setSnapshots(s.items);
        setCursor(after);
      } catch (e) {
        setError(e instanceof Error ? e.message : "Dataset is unavailable.");
      } finally {
        setLoading(false);
      }
    },
    [filter, id],
  );
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  const startNew = () => {
    setEditing(null);
    setEditor(JSON.stringify(emptyCase, null, 2));
  };
  const saveCase = async (event: React.FormEvent) => {
    event.preventDefault();
    setError("");
    try {
      const value = JSON.parse(editor);
      await api(`/v1/datasets/${id}/cases${editing ? `/${editing}` : ""}`, {
        method: editing ? "PUT" : "POST",
        body: body(value),
      });
      setEditor("");
      setEditing(null);
      await load(cursor);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Case JSON is invalid.");
    }
  };
  async function startEdit(item: Case) {
    setEditing(item.id);
    setEditor(
      JSON.stringify(
        Object.fromEntries(
          Object.entries(item).filter(([key]) => !["id", "created_at", "updated_at"].includes(key)),
        ),
        null,
        2,
      ),
    );
  }
  async function importFile(file: File | undefined) {
    if (!file) return;
    setError("");
    setImportResult(null);
    try {
      const text = await file.text();
      const result = await api<typeof importResult>(
        `/v1/datasets/${id}/import?on_conflict=error&atomic=false`,
        { method: "POST", headers: { "Content-Type": "application/x-ndjson" }, body: text },
      );
      setImportResult(result);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Import failed.");
    }
  }
  async function download() {
    try {
      const text = await api<string>(`/v1/datasets/${id}/export`);
      const url = URL.createObjectURL(new Blob([text], { type: "application/x-ndjson" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${dataset?.name ?? "dataset"}.jsonl`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Export failed.");
    }
  }
  async function snapshot() {
    setError("");
    try {
      await api(`/v1/datasets/${id}/snapshots`, {
        method: "POST",
        body: body({ note: "Created from dataset workspace" }),
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Snapshot failed.");
    }
  }
  async function remove(idValue: string) {
    if (!confirm("Delete this case?")) return;
    try {
      await api(`/v1/datasets/${id}/cases/${idValue}`, { method: "DELETE" });
      await load(cursor);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Delete failed.");
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            <Link href="/datasets">DATASETS</Link> / DETAIL
          </p>
          <h1>{dataset?.name ?? (loading ? "Loading dataset…" : "Dataset unavailable")}</h1>
          <p>
            {dataset?.description ?? "Manage sanitised cases and immutable evaluation snapshots."}
          </p>
        </div>
        <div className="heading-actions">
          <button className="button secondary" onClick={() => void download()}>
            Export JSONL
          </button>
          {canManage && (
            <button className="button" onClick={() => void snapshot()}>
              Create snapshot
            </button>
          )}
        </div>
      </div>
      {error && <ErrorState message={error} retry={() => void load(cursor)} />}
      {loading && !dataset ? <div className="panel">Loading dataset and cases…</div> : null}
      {importResult && <ImportSummary result={importResult} />}
      <section className="panel">
        <div className="section-heading">
          <div>
            <h2>
              Cases <span className="count-pill">{dataset?.case_count ?? cases.length}</span>
            </h2>
            <p>
              Raw application inputs are not collected from traces. Use synthetic, sanitised
              examples.
            </p>
          </div>
          <div className="heading-actions">
            {canManage && (
              <label className="button secondary file-button">
                Import JSONL
                <input
                  aria-label="Import JSONL"
                  type="file"
                  accept=".jsonl,.ndjson,application/x-ndjson"
                  onChange={(e) => void importFile(e.target.files?.[0])}
                />
              </label>
            )}
            {canManage && (
              <button className="button" onClick={startNew}>
                Add case
              </button>
            )}
          </div>
        </div>
        {editor && (
          <form className="case-editor" onSubmit={(e) => void saveCase(e)}>
            <div className="section-heading">
              <h3>{editing ? "Edit case" : "New case"}</h3>
              <button
                type="button"
                className="button secondary small"
                onClick={() => {
                  setEditor("");
                  setEditing(null);
                }}
              >
                Close
              </button>
            </div>
            <label>
              Case JSON
              <textarea
                aria-label="Case JSON"
                spellCheck={false}
                rows={16}
                value={editor}
                onChange={(e) => setEditor(e.target.value)}
              />
            </label>
            <p className="muted">
              The API validates case structure, size and source trace. Errors are shown here.
            </p>
            <button className="button">Save case</button>
          </form>
        )}
        <div className="filters-row">
          <label>
            Search ID
            <input
              aria-label="Search external id"
              value={filter.q}
              onChange={(e) => setFilter({ ...filter, q: e.target.value })}
            />
          </label>
          <label>
            Task
            <input
              aria-label="Task filter"
              value={filter.task}
              onChange={(e) => setFilter({ ...filter, task: e.target.value })}
            />
          </label>
          <label>
            Tag
            <input
              aria-label="Tag filter"
              value={filter.tag}
              onChange={(e) => setFilter({ ...filter, tag: e.target.value })}
            />
          </label>
          <label>
            Label
            <select
              aria-label="Label filter"
              value={filter.label}
              onChange={(e) => setFilter({ ...filter, label: e.target.value })}
            >
              <option value="">Any label</option>
              <option value="pass">Pass</option>
              <option value="fail">Fail</option>
            </select>
          </label>
        </div>
        {loading ? (
          <p className="muted">Loading cases…</p>
        ) : cases.length === 0 ? (
          <div className="empty-state">
            <h3>No cases match</h3>
            <p>Adjust filters or add a sanitised case.</p>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>External ID</th>
                  <th>Task</th>
                  <th>Label</th>
                  <th>Tags</th>
                  <th>Source trace</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {cases.map((item) => (
                  <tr key={item.id}>
                    <td className="mono">{item.external_id}</td>
                    <td>{item.task}</td>
                    <td>{item.expected_label ?? "—"}</td>
                    <td>{item.tags.join(", ") || "—"}</td>
                    <td>
                      {typeof item.source_trace_id === "string" ? (
                        <Link href={`/traces/${item.source_trace_id}`}>View trace</Link>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td>
                      {canManage && (
                        <>
                          <button className="text-button" onClick={() => void startEdit(item)}>
                            Edit
                          </button>
                          <button
                            className="text-button danger-text"
                            onClick={() => void remove(item.id)}
                          >
                            Delete
                          </button>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="pagination">
          <span>{cursor ? "Filtered page" : "First page"}</span>
          {next && (
            <button className="button secondary" onClick={() => void load(next)}>
              Next cases
            </button>
          )}
        </div>
      </section>
      <section className="panel">
        <div className="section-heading">
          <div>
            <h2>Snapshots</h2>
            <p>Runs use a frozen snapshot, so later edits do not change their inputs.</p>
          </div>
        </div>
        {snapshots.length === 0 ? (
          <p className="muted">No snapshots yet. Create one to run an evaluation.</p>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Version</th>
                  <th>Cases</th>
                  <th>Created</th>
                  <th>Digest</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {snapshots.map((s) => (
                  <tr key={s.id}>
                    <td>{s.name}</td>
                    <td>{s.case_count}</td>
                    <td>{shortDate(s.created_at)}</td>
                    <td className="mono">{s.content_digest.slice(0, 16)}…</td>
                    <td>
                      <Link
                        className="button secondary small"
                        href={`/evaluations/new?snapshot=${s.id}`}
                      >
                        Evaluate
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

export function ImportSummary({
  result,
}: {
  result: {
    imported: number;
    skipped: number;
    replaced: number;
    row_errors: { line: number; message: string }[];
  };
}) {
  return (
    <section className="notice success" aria-label="Import results">
      <strong>Import complete</strong>
      <span>
        Imported {result.imported} · skipped {result.skipped} · replaced {result.replaced}
      </span>
      {result.row_errors.length > 0 && (
        <ul className="row-errors">
          {result.row_errors.map((error, index) => (
            <li key={`${error.line}-${index}`}>
              Line {error.line}: {error.message}
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}

export function EvaluationsList() {
  const [runs, setRuns] = useState<Run[]>([]);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setRuns((await api<{ items: Run[] }>("/v1/runs?limit=100")).items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Runs unavailable.");
    } finally {
      setLoading(false);
    }
  }, []);
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">QUALITY WORKSPACE</p>
          <h1>Evaluations</h1>
          <p>Run versioned checks against frozen dataset snapshots.</p>
        </div>
        <Link href="/evaluations/new" className="button">
          New run
        </Link>
      </div>
      {error && <ErrorState message={error} retry={load} />}
      <section className="panel">
        <div className="section-heading">
          <h2>Runs</h2>
          <span>Latest first</span>
        </div>
        {loading ? (
          <p className="muted">Loading runs…</p>
        ) : runs.length === 0 ? (
          <div className="empty-state">
            <h3>No evaluation runs</h3>
            <p>Choose a dataset snapshot to start a reproducible run.</p>
            <Link className="button" href="/datasets">
              Browse datasets
            </Link>
          </div>
        ) : (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Run</th>
                  <th>Status</th>
                  <th>Progress</th>
                  <th>Failed</th>
                  <th>Created</th>
                  <th />
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.id}>
                    <td>
                      <Link className="table-link" href={`/evaluations/${run.id}`}>
                        {run.name}
                      </Link>
                    </td>
                    <td>
                      <StatusBadge value={run.status} />
                    </td>
                    <td>
                      {run.succeeded + run.failed + run.cancelled + run.skipped}/{run.total_cases}
                    </td>
                    <td>{run.failed}</td>
                    <td>{shortDate(run.created_at)}</td>
                    <td>
                      <Link className="button secondary small" href={`/evaluations/${run.id}`}>
                        Details
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}

function StatusBadge({ value }: { value: string }) {
  return <span className={`status-badge ${value}`}>{value}</span>;
}

export function AggregateTable({
  items,
}: {
  items: {
    kind: string;
    name: string;
    mean: number | null;
    pass_rate: number | null;
    scored: number;
    skipped: number;
    judge_errors: number;
  }[];
}) {
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <th>Evaluator</th>
            <th>Mean score</th>
            <th>Pass rate</th>
            <th>Coverage</th>
            <th>Judge errors</th>
          </tr>
        </thead>
        <tbody>
          {items.map((a) => (
            <tr key={`${a.kind}-${a.name}`}>
              <td>
                {a.name}
                {a.kind === "judge" && <small>Simulated judge</small>}
              </td>
              <td>{a.mean == null ? "—" : a.mean.toFixed(2)}</td>
              <td>{a.pass_rate == null ? "—" : `${(a.pass_rate * 100).toFixed(1)}%`}</td>
              <td>
                scored {a.scored}, skipped {a.skipped}
              </td>
              <td>{a.judge_errors}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function NewRun() {
  const router = useRouter();
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [evaluators, setEvaluators] = useState<Evaluator[]>([]);
  const [rubrics, setRubrics] = useState<{ name: string; version: string; criteria: string }[]>([]);
  const [snapshotId, setSnapshotId] = useState("");
  const [selected, setSelected] = useState<string[]>([]);
  const [selectedRubrics, setSelectedRubrics] = useState<string[]>([]);
  const [name, setName] = useState("Support evaluation");
  const [model, setModel] = useState("mock-support-v1");
  const [prompt, setPrompt] = useState(
    "Answer the customer using the supplied synthetic order context. Be concise and accurate.",
  );
  const [seed, setSeed] = useState("20261222");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const { canManage } = useWorkspaceRole();
  useEffect(() => {
    let live = true;
    Promise.all([
      api<{ items: Dataset[] }>("/v1/datasets?limit=100"),
      api<Evaluator[]>("/v1/evaluators"),
      api<{ name: string; version: string; criteria: string }[]>("/v1/judge-rubrics"),
    ])
      .then(async ([d, e, j]) => {
        if (!live) return;
        setEvaluators(e);
        setRubrics(j);
        const requested = new URLSearchParams(location.search).get("snapshot") ?? "";
        const all = (
          await Promise.all(
            d.items.map((x) =>
              api<{ items: Snapshot[] }>(`/v1/datasets/${x.id}/snapshots?limit=100`).then(
                (r) => r.items,
              ),
            ),
          )
        ).flat();
        if (!live) return;
        setSnapshots(all);
        setSnapshotId(all.find((s) => s.id === requested)?.id ?? all[0]?.id ?? "");
        setSelected(e.slice(0, Math.min(3, e.length)).map((x) => x.name));
      })
      .catch((e) => {
        if (live) setError(e instanceof Error ? e.message : "Run configuration is unavailable.");
      });
    return () => {
      live = false;
    };
  }, []);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      const result = await api<{ id: string }>("/v1/runs", {
        method: "POST",
        body: body({
          snapshot_id: snapshotId,
          name,
          provider: "mock",
          model,
          params: {},
          prompt_text: prompt,
          evaluators: selected.map((n) => ({
            name: n,
            version: evaluators.find((x) => x.name === n)?.version ?? "1",
            config: evaluatorConfig(n),
            threshold: evaluators.find((x) => x.name === n)?.default_threshold,
          })),
          judge_rubrics: selectedRubrics.map((n) => ({
            name: n,
            version: rubrics.find((x) => x.name === n)?.version ?? "1",
            config: {},
          })),
          seed: Number(seed),
        }),
      });
      router.push(`/evaluations/${result.id}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Run could not be started.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            <Link href="/evaluations">EVALUATIONS</Link> / CONFIGURE
          </p>
          <h1>New evaluation run</h1>
          <p>
            Runs are frozen against a selected snapshot. This project is configured for offline mock
            evaluation.
          </p>
        </div>
      </div>
      {error && <ErrorState message={error} />}
      <form className="panel run-form" onSubmit={(e) => void submit(e)}>
        <label>
          Run name
          <input value={name} onChange={(e) => setName(e.target.value)} required maxLength={128} />
        </label>
        <label>
          Dataset snapshot
          <select value={snapshotId} onChange={(e) => setSnapshotId(e.target.value)} required>
            <option value="">Choose a snapshot</option>
            {snapshots.map((s) => (
              <option key={s.id} value={s.id}>
                {s.name} · {s.case_count} cases
              </option>
            ))}
          </select>
        </label>
        {snapshots.length === 0 && (
          <p className="field-help">Create a snapshot from a dataset before starting a run.</p>
        )}
        <div className="two-col">
          <label>
            Provider
            <select value="mock" disabled>
              <option value="mock">Mock · offline and deterministic</option>
              <option disabled>OpenAI · disabled: live providers are not enabled</option>
              <option disabled>Ollama · disabled: adapter unavailable</option>
            </select>
          </label>
          <label>
            Model
            <input value={model} onChange={(e) => setModel(e.target.value)} required />
          </label>
        </div>
        <label>
          Prompt text
          <textarea
            rows={5}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            required
            maxLength={20000}
          />
        </label>
        <div>
          <h2>Evaluators</h2>
          <p className="field-help">
            Choose registry evaluators; each stores its version and threshold with the run.
          </p>
          <div className="choice-list">
            {evaluators.map((item) => (
              <label className="choice-card" key={item.name}>
                <input
                  type="checkbox"
                  checked={selected.includes(item.name)}
                  onChange={(e) =>
                    setSelected(
                      e.target.checked
                        ? [...selected, item.name]
                        : selected.filter((x) => x !== item.name),
                    )
                  }
                />
                <span>
                  <strong>
                    {item.name}{" "}
                    <small>
                      v{item.version} · threshold {item.default_threshold}
                    </small>
                  </strong>
                  <small>{item.description}</small>
                  <small>Inputs: {item.required_inputs.join(", ")}</small>
                </span>
              </label>
            ))}
          </div>
        </div>
        <div>
          <h2>Optional judge rubrics</h2>
          <p className="notice warning">
            Simulated judge — not human. Generated scores are model fixtures and must not be
            reported as human labels.
          </p>
          <div className="choice-list">
            {rubrics.map((item) => (
              <label className="choice-card" key={item.name}>
                <input
                  type="checkbox"
                  checked={selectedRubrics.includes(item.name)}
                  onChange={(e) =>
                    setSelectedRubrics(
                      e.target.checked
                        ? [...selectedRubrics, item.name]
                        : selectedRubrics.filter((x) => x !== item.name),
                    )
                  }
                />
                <span>
                  <strong>{item.name}</strong>
                  <small>{item.criteria}</small>
                </span>
              </label>
            ))}
          </div>
        </div>
        <label>
          Random seed
          <input type="number" value={seed} onChange={(e) => setSeed(e.target.value)} />
        </label>
        <div className="form-actions">
          <Link className="button secondary" href="/evaluations">
            Cancel
          </Link>
          <button
            className="button"
            disabled={busy || !canManage || !snapshotId || selected.length === 0}
          >
            {busy ? "Starting…" : "Start run"}
          </button>
        </div>
        {!canManage && (
          <p className="field-help">
            Your role is read-only. A developer or owner can start a run.
          </p>
        )}
      </form>
    </div>
  );
}

export function RunDetail() {
  const { id } = useParams<{ id: string }>();
  const { canManage } = useWorkspaceRole();
  const [run, setRun] = useState<Run | null>(null);
  const [items, setItems] = useState<RunItem[]>([]);
  const [selected, setSelected] = useState<RunItem | null>(null);
  const [filter, setFilter] = useState("all");
  const [evaluator, setEvaluator] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setError("");
    try {
      const r = await api<
        Run & {
          aggregates: {
            kind: string;
            name: string;
            mean: number | null;
            pass_rate: number | null;
            scored: number;
            skipped: number;
            judge_errors: number;
          }[];
          latency_ms: { p50: number | null; p95: number | null };
          tokens: { input: number; output: number };
        }
      >(`/v1/runs/${id}`);
      setRun(r);
      const q = new URLSearchParams({ limit: "100" });
      if (filter === "failed") q.set("passed", "false");
      if (filter === "passed") q.set("passed", "true");
      if (evaluator) q.set("evaluator", evaluator);
      setItems((await api<{ items: RunItem[] }>(`/v1/runs/${id}/items?${q}`)).items);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Run unavailable.");
    } finally {
      setLoading(false);
    }
  }, [evaluator, filter, id]);
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  const progress = useCallback(
    (value: RunProgress) => {
      setRun((old) => (old ? { ...old, ...value } : null));
      if (["succeeded", "failed", "cancelled"].includes(value.status)) void load();
    },
    [load],
  );
  useRunProgress(
    id,
    run ?? {
      id,
      status: "queued",
      total_cases: 0,
      succeeded: 0,
      failed: 0,
      cancelled: 0,
      skipped: 0,
    },
    progress,
  );
  const data = run as
    | (Run & {
        aggregates?: {
          kind: string;
          name: string;
          mean: number | null;
          pass_rate: number | null;
          scored: number;
          skipped: number;
          judge_errors: number;
        }[];
        latency_ms?: { p50: number | null; p95: number | null };
        tokens?: { input: number; output: number };
      })
    | null;
  async function action(path: string) {
    setError("");
    try {
      await api(`/v1/runs/${id}/${path}`, { method: "POST" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Action failed.");
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            <Link href="/evaluations">EVALUATIONS</Link> / RUN
          </p>
          <h1>{run?.name ?? (loading ? "Loading run…" : "Run unavailable")}</h1>
          <p className="mono">{id}</p>
        </div>
        <div className="heading-actions">
          {(run?.failed ?? 0) > 0 ||
          items.some((item) => (item.results ?? []).some((result) => result.passed === false)) ? (
            <button
              className="button secondary"
              disabled={!canManage}
              onClick={() => void action("retry-failed")}
            >
              Retry failed
            </button>
          ) : null}
          {run && !["succeeded", "failed", "cancelled"].includes(run.status) && (
            <button
              className="button danger"
              disabled={!canManage}
              onClick={() => void action("cancel")}
            >
              Cancel run
            </button>
          )}
          <Link className="button secondary" href={`/evaluations/${id}/review`}>
            Human review
          </Link>
        </div>
      </div>
      {error && <ErrorState message={error} retry={() => void load()} />}
      {run && (
        <>
          <section className="panel run-overview">
            <div className="run-title">
              <StatusBadge value={run.status} />
              <span>Created {shortDate(run.created_at)}</span>
            </div>
            <div
              className="progress-track"
              role="progressbar"
              aria-valuenow={run.succeeded + run.failed + run.cancelled + run.skipped}
              aria-valuemax={run.total_cases}
            >
              <span
                style={{
                  width: `${run.total_cases ? Math.min(100, ((run.succeeded + run.failed + run.cancelled + run.skipped) / run.total_cases) * 100) : 0}%`,
                }}
              />
            </div>
            <p>
              {run.succeeded + run.failed + run.cancelled + run.skipped} of {run.total_cases} cases
              · {run.failed} failed · {run.skipped} skipped
            </p>
            <div className="metric-grid">
              <Metric label="Succeeded" value={run.succeeded} />
              <Metric label="Failed" value={run.failed} />
              <Metric
                label="Latency p50 / p95"
                value={`${data?.latency_ms?.p50?.toFixed(0) ?? "—"} / ${data?.latency_ms?.p95?.toFixed(0) ?? "—"} ms`}
              />
              <Metric
                label="Tokens in / out"
                value={`${data?.tokens?.input ?? 0} / ${data?.tokens?.output ?? 0}`}
              />
            </div>
          </section>
          <section className="panel">
            <div className="section-heading">
              <div>
                <h2>Evaluator aggregates</h2>
                <p>
                  Skipped outcomes are excluded from score and pass-rate denominators. Judge errors
                  are counted separately.
                </p>
              </div>
            </div>
            {data?.aggregates?.length ? (
              <AggregateTable items={data.aggregates} />
            ) : (
              <p className="muted">Results will appear as cases finish.</p>
            )}
          </section>
          <section className="panel">
            <div className="section-heading">
              <div>
                <h2>Cases</h2>
                <p>Open a row for case content, output, explanations and attempt history.</p>
              </div>
              <div className="filters-row compact">
                <label>
                  Case outcome
                  <select value={filter} onChange={(e) => setFilter(e.target.value)}>
                    <option value="all">All cases</option>
                    <option value="failed">Failed</option>
                    <option value="passed">Passed</option>
                  </select>
                </label>
                <label>
                  Evaluator
                  <input
                    value={evaluator}
                    onChange={(e) => setEvaluator(e.target.value)}
                    placeholder="optional exact name"
                  />
                </label>
              </div>
            </div>
            {items.length === 0 ? (
              <p className="muted">No matching cases yet.</p>
            ) : (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Case</th>
                      <th>Status</th>
                      <th>Attempts</th>
                      <th>Results</th>
                      <th>Latency</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((item) => (
                      <tr key={item.id}>
                        <td>
                          <button
                            type="button"
                            className="table-link link-button"
                            onClick={() => setSelected(item)}
                          >
                            {item.external_id}
                          </button>
                        </td>
                        <td>
                          <StatusBadge value={item.status} />
                        </td>
                        <td>{item.attempts}</td>
                        <td>{(item.results ?? []).filter((x) => !x.skipped).length} scored</td>
                        <td>
                          {item.latency_ms == null ? "—" : `${item.latency_ms.toFixed(0)} ms`}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
      {selected && (
        <div className="drawer-backdrop" onClick={() => setSelected(null)}>
          <aside
            className="detail-drawer"
            aria-label={`Case ${selected.external_id}`}
            onClick={(e) => e.stopPropagation()}
          >
            <div className="section-heading">
              <h2>{selected.external_id}</h2>
              <button className="button secondary small" onClick={() => setSelected(null)}>
                Close
              </button>
            </div>
            <button
              className="button secondary small"
              onClick={() =>
                void api<RunItem>(`/v1/runs/${id}/items/${selected.id}`)
                  // Ignore late responses: the drawer may have been closed or switched meanwhile.
                  .then((item) =>
                    setSelected((current) => (current && current.id === item.id ? item : current)),
                  )
                  .catch((e) => setError(e.message))
              }
            >
              Load case details
            </button>
            <h3>Case content</h3>
            <pre>
              {JSON.stringify(
                selected.content ?? {
                  private_content: "Content is available after loading details.",
                },
                null,
                2,
              )}
            </pre>
            <h3>Candidate output</h3>
            <pre>
              {selected.output == null
                ? "Load details to view candidate output."
                : formatOutput(selected.output)}
            </pre>
            <h3>Evaluator results</h3>
            {(selected.results ?? []).map((r, i) => (
              <div className="result-card" key={`${r.kind}-${r.name}-${i}`}>
                <strong>
                  {r.name} {r.kind === "judge" && "· simulated"}
                </strong>
                <p>
                  {r.skipped
                    ? `Skipped: ${r.skip_reason ?? "unsupported case"}`
                    : `Score ${r.score ?? "—"} · ${r.passed === true ? "pass" : r.passed === false ? "fail" : "not thresholded"}`}
                </p>
                <p>{r.explanation}</p>
                {r.judge_error && <p className="danger-text">Judge error: {r.judge_error}</p>}
              </div>
            ))}
            <h3>Attempt history</h3>
            <p>{selected.attempts} attempts</p>
            <pre>{JSON.stringify(selected.attempt_history ?? [], null, 2)}</pre>
          </aside>
        </div>
      )}
    </div>
  );
}
// Candidate outputs are structured objects from the API; React cannot render them directly.
export function formatOutput(value: unknown): string {
  return typeof value === "string" ? value : JSON.stringify(value, null, 2);
}

function Metric({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="metric">
      <small>{label}</small>
      <strong>{value}</strong>
    </div>
  );
}

export function HumanReview() {
  const { id } = useParams<{ id: string }>();
  const [queue, setQueue] = useState<
    {
      run_result_id: string;
      item_id: string;
      external_id: string;
      content?: Json;
      output?: unknown;
      rubric: string;
      score: number | null;
      simulated: boolean;
    }[]
  >([]);
  const [agreements, setAgreements] = useState<
    {
      rubric: string;
      paired_count: number;
      percent_agreement: number | null;
      cohens_kappa: number | null;
      reason?: string | null;
    }[]
  >([]);
  const [selected, setSelected] = useState("");
  const [score, setScore] = useState("3");
  const [note, setNote] = useState("");
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const [loading, setLoading] = useState(true);
  const load = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      const [q, a] = await Promise.all([
        api<{ items: typeof queue }>(`/v1/runs/${id}/review-queue`),
        api<{ items: typeof agreements }>(`/v1/runs/${id}/agreement`),
      ]);
      setQueue(q.items);
      setAgreements(a.items);
      setSelected((old) =>
        q.items.some((x) => x.run_result_id === old) ? old : (q.items[0]?.run_result_id ?? ""),
      );
    } catch (e) {
      setError(e instanceof Error ? e.message : "Review queue unavailable.");
    } finally {
      setLoading(false);
    }
  }, [id]);
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  const item = queue.find((x) => x.run_result_id === selected);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!item) return;
    setError("");
    try {
      await api("/v1/review-labels", {
        method: "POST",
        body: body({
          run_result_id: item.run_result_id,
          score: Number(score),
          note: note.trim() || null,
        }),
      });
      setMessage("Human review label saved.");
      setNote("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Label could not be saved.");
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">
            <Link href={`/evaluations/${id}`}>RUN DETAILS</Link> / REVIEW
          </p>
          <h1>Human review</h1>
          <p>
            Review generated judge results with an independent human score. Simulated labels are
            never human labels.
          </p>
        </div>
      </div>
      {error && <ErrorState message={error} retry={() => void load()} />}
      {message && (
        <p className="notice success" role="status">
          {message}
        </p>
      )}
      <div className="review-layout">
        <section className="panel">
          <div className="section-heading">
            <div>
              <h2>Review queue</h2>
              <p>One task per simulated judge result without your label.</p>
            </div>
          </div>
          {loading ? (
            <p>Loading review queue…</p>
          ) : queue.length === 0 ? (
            <div className="empty-state">
              <h3>No cases waiting for your review</h3>
              <p>Add a simulated judge rubric to a run, then label its queued results.</p>
            </div>
          ) : (
            <>
              <label>
                Case
                <select
                  aria-label="Review case"
                  value={selected}
                  onChange={(e) => setSelected(e.target.value)}
                >
                  {queue.map((x) => (
                    <option key={x.run_result_id} value={x.run_result_id}>
                      {x.external_id} · {x.rubric}
                    </option>
                  ))}
                </select>
              </label>
              {item && (
                <>
                  <div className="review-content">
                    <h3>{item.external_id}</h3>
                    <p>
                      <strong>Rubric:</strong> {item.rubric} · simulated judge score{" "}
                      {item.score ?? "—"}
                    </p>
                    <pre>{JSON.stringify(item.content, null, 2)}</pre>
                    <h4>Candidate output</h4>
                    <pre>
                      {item.output == null ? "No output recorded." : formatOutput(item.output)}
                    </pre>
                  </div>
                  <form className="review-form" onSubmit={(e) => void submit(e)}>
                    <label>
                      Your score (1–5)
                      <select value={score} onChange={(e) => setScore(e.target.value)}>
                        {[1, 2, 3, 4, 5].map((n) => (
                          <option key={n}>{n}</option>
                        ))}
                      </select>
                    </label>
                    <label>
                      Review note
                      <textarea
                        maxLength={500}
                        value={note}
                        onChange={(e) => setNote(e.target.value)}
                      />
                    </label>
                    <button className="button">Submit human label</button>
                  </form>
                </>
              )}
            </>
          )}
        </section>
        <section className="panel">
          <div className="section-heading">
            <div>
              <h2>Agreement</h2>
              <p>Computed from paired human reviews for each judge rubric.</p>
            </div>
          </div>
          {agreements.length === 0 ||
          agreements.every((x) => x.reason === "no human labels yet") ? (
            <p className="notice info">No human labels yet — agreement cannot be computed</p>
          ) : agreements.every((x) => x.paired_count === 0) ? (
            <p className="notice info">
              Human labels exist, but paired reviews are needed before agreement can be computed.
            </p>
          ) : (
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Rubric</th>
                    <th>Paired count</th>
                    <th>Agreement</th>
                    <th>Cohen’s kappa</th>
                  </tr>
                </thead>
                <tbody>
                  {agreements.map((a) => (
                    <tr key={a.rubric}>
                      <td>{a.rubric}</td>
                      <td>{a.paired_count}</td>
                      <td>
                        {a.percent_agreement == null
                          ? "—"
                          : `${(a.percent_agreement * 100).toFixed(1)}%`}
                      </td>
                      <td>{a.cohens_kappa == null ? "—" : a.cohens_kappa.toFixed(3)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export function CaseFromTrace() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { canManage } = useWorkspaceRole();
  const [datasets, setDatasets] = useState<Dataset[]>([]);
  const [template, setTemplate] = useState<{ trace: Json; case: Json } | null>(null);
  const [datasetId, setDatasetId] = useState("");
  const [input, setInput] = useState("");
  const [externalId, setExternalId] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    Promise.all([
      api<{ items: Dataset[] }>("/v1/datasets?limit=100"),
      api<{ trace: Json; case: Json }>(`/v1/traces/${id}/case-template`),
    ])
      .then(([d, t]) => {
        if (!live) return;
        setDatasets(d.items);
        setDatasetId(d.items[0]?.id ?? "");
        setTemplate(t);
        setExternalId(`trace-${id.slice(0, 12)}`);
      })
      .catch((e) => live && setError(e.message));
    return () => {
      live = false;
    };
  }, [id]);
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError("");
    let value: Json;
    try {
      value = JSON.parse(input);
      if (!input.trim() || Object.keys(value).length === 0)
        throw new Error("Enter a sanitised synthetic input object.");
    } catch (e) {
      setError(e instanceof Error ? e.message : "Input must be valid JSON.");
      return;
    }
    setBusy(true);
    try {
      await api(`/v1/datasets/${datasetId}/cases`, {
        method: "POST",
        body: body({
          external_id: externalId,
          task: template?.case.task ?? "customer_support",
          input: value,
          source_trace_id: id,
          tags: ["from-trace"],
        }),
      });
      router.push(`/datasets/${datasetId}`);
    } catch (e) {
      setError(e instanceof Error ? e.message : "Case could not be created.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="page-stack">
      <div className="page-heading">
        <div>
          <p className="eyebrow">TRACE / SYNTHETIC DATASET</p>
          <h1>Create test case</h1>
          <p>Only safe trace metadata is prefilled. Raw inputs and outputs were never collected.</p>
        </div>
      </div>
      {error && <ErrorState message={error} />}
      <form className="panel trace-case-form" onSubmit={(e) => void submit(e)}>
        <div className="notice info">
          A trace can provide operation names, status and timing only. Add a manually written
          sanitised synthetic example to create a usable case.
        </div>
        <label>
          Safe trace metadata{" "}
          <textarea
            readOnly
            rows={8}
            value={template ? JSON.stringify(template.trace, null, 2) : "Loading safe metadata…"}
          />
        </label>
        <label>
          Target dataset
          <select value={datasetId} onChange={(e) => setDatasetId(e.target.value)} required>
            <option value="">Choose dataset</option>
            {datasets.map((d) => (
              <option value={d.id} key={d.id}>
                {d.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          External case ID
          <input value={externalId} onChange={(e) => setExternalId(e.target.value)} required />
        </label>
        <label>
          Sanitised synthetic input (JSON)
          <textarea
            aria-label="Sanitised synthetic input"
            rows={8}
            value={input}
            onChange={(e) => setInput(e.target.value)}
            placeholder={'{"question":"Where is the sample order?"}'}
          />
        </label>
        <p className="field-help">
          Required. Do not paste personal data, credentials or original trace content.
        </p>
        <button className="button" disabled={busy || !canManage || !datasetId || !input.trim()}>
          {busy ? "Saving…" : "Create case"}
        </button>
      </form>
    </div>
  );
}
