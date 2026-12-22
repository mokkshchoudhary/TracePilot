"use client";
import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { csrfHeader } from "@/lib/csrf";
import { OneTimeSecret } from "./one-time-secret";
import { RoleControl } from "./role-control";
import { PrivacySettings } from "./privacy-settings";

type Org = { id: string; name: string; role: string };
type Project = { id: string; organization_id: string; name: string };
type Member = { user_id: string; email: string; display_name: string; role: string };
type KeyItem = { id: string; name: string | null; scopes: string[]; revoked_at: string | null };
type Invitation = { id: string; role: string; expires_at: string; state: string };
type Audit = { id: string; action: string; target_type: string; created_at: string };
type Price = {
  id: string;
  provider: string;
  model: string;
  currency: string;
  input_per_million: string;
  cached_input_per_million: string;
  output_per_million: string;
  effective_from: string;
  effective_to: string | null;
  is_fictional: boolean;
};
const tabs = [
  "Members",
  "Invitations",
  "Projects",
  "Project keys",
  "Pricing",
  "Privacy",
  "Audit log",
];
export function SettingsPanel() {
  const router = useRouter();
  const [orgs, setOrgs] = useState<Org[]>([]);
  const [projects, setProjects] = useState<Project[]>([]);
  const [tab, setTab] = useState("Members");
  const [orgId, setOrgId] = useState("");
  const [projectId, setProjectId] = useState("");
  const [members, setMembers] = useState<Member[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [keys, setKeys] = useState<KeyItem[]>([]);
  const [audit, setAudit] = useState<Audit[]>([]);
  const [prices, setPrices] = useState<Price[]>([]);
  const [auditCursor, setAuditCursor] = useState("");
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  const request = useCallback(
    async function request<T>(path: string, method = "GET", body?: unknown): Promise<T | null> {
      const response = await fetch(`/api/tp${path}`, {
        method,
        headers: {
          ...(body ? { "Content-Type": "application/json" } : {}),
          ...csrfHeader(document.cookie),
        },
        body: body ? JSON.stringify(body) : undefined,
      });
      const value = await response.json().catch(() => ({}));
      if (response.status === 401) {
        router.push(
          `/login?next=${encodeURIComponent(location.pathname + location.search)}&expired=1`,
        );
        return null;
      }
      if (!response.ok) {
        setError(value?.error?.message ?? "The API request failed.");
        return null;
      }
      // Only a successful change clears a previous error; background reloads must not hide it.
      if (method !== "GET") setError("");
      return value as T;
    },
    [router],
  );
  const load = useCallback(
    async function load() {
      const [o, p, me] = await Promise.all([
        request<Org[]>("/v1/organizations"),
        request<Project[]>("/v1/projects"),
        request<{ csrf_token: string }>("/v1/auth/me"),
      ]);
      if (o) {
        setOrgs(o);
        setOrgId((current) => current || o[0]?.id || "");
      }
      if (p) {
        setProjects(p);
        setProjectId((current) => current || p[0]?.id || "");
      }
      void me;
    },
    [request],
  );
  useEffect(() => {
    queueMicrotask(() => void load());
  }, [load]);
  // Loads the data behind the active tab; also re-run after every mutation so lists never go stale.
  const loadTab = useCallback(
    function loadTab() {
      if (projectId && tab === "Project keys")
        void request<KeyItem[]>(`/v1/projects/${projectId}/keys`).then((v) => v && setKeys(v));
      if (!orgId) return;
      if (tab === "Members")
        void request<Member[]>(`/v1/organizations/${orgId}/members`).then(
          (v) => v && setMembers(v),
        );
      if (tab === "Invitations")
        void request<Invitation[]>(`/v1/organizations/${orgId}/invitations`).then(
          (v) => v && setInvitations(v),
        );
      if (tab === "Audit log")
        void request<{ items: Audit[]; next_cursor: string | null }>(
          `/v1/audit?organization_id=${orgId}`,
        ).then((v) => {
          if (v) {
            setAudit(v.items);
            setAuditCursor(v.next_cursor ?? "");
          }
        });
      if (tab === "Pricing") void request<Price[]>("/v1/pricing").then((v) => v && setPrices(v));
    },
    [tab, orgId, projectId, request],
  );
  useEffect(() => {
    queueMicrotask(loadTab);
  }, [loadTab]);
  const role = orgs.find((org) => org.id === orgId)?.role ?? "viewer";
  async function action(path: string, method: string, body?: unknown) {
    const result = await request<Record<string, unknown>>(path, method, body);
    if (!result) return;
    if (result?.key && typeof result.key === "string") setSecret(result.key);
    else if (result?.invite_path && typeof result.invite_path === "string")
      setSecret(new URL(result.invite_path, location.origin).toString());
    await load();
    loadTab();
    // Server-rendered parts (the header project switcher) must see new projects and roles too.
    router.refresh();
  }
  return (
    <section className="settings-card">
      <div className="settings-toolbar">
        <label>
          Organisation
          <select
            aria-label="Organisation"
            value={orgId}
            onChange={(e) => setOrgId(e.target.value)}
          >
            {orgs.map((org) => (
              <option key={org.id} value={org.id}>
                {org.name} · {org.role}
              </option>
            ))}
          </select>
        </label>
        <label>
          Project
          <select
            aria-label="Settings project"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
          >
            {projects.map((project) => (
              <option key={project.id} value={project.id}>
                {project.name}
              </option>
            ))}
          </select>
        </label>
      </div>
      <RoleControl role={role} permission="owner">
        <form
          className="inline-form"
          onSubmit={(e) => {
            e.preventDefault();
            const data = new FormData(e.currentTarget);
            void action("/v1/organizations", "POST", { name: data.get("organization_name") });
          }}
        >
          <label>
            New organisation
            <input name="organization_name" required />
          </label>
          <button className="button">Create organisation</button>
        </form>
      </RoleControl>
      <div className="settings-tabs" role="tablist">
        {tabs.map((name) => (
          <button
            role="tab"
            aria-selected={tab === name}
            className={tab === name ? "selected" : ""}
            key={name}
            onClick={() => {
              setTab(name);
              setSecret("");
            }}
          >
            {name}
          </button>
        ))}
      </div>
      {error && (
        <p role="alert" className="form-error">
          {error}
        </p>
      )}
      {secret && (
        <OneTimeSecret
          label={secret.startsWith("http") ? "Invite link" : "API key"}
          value={secret}
        />
      )}
      {tab === "Members" && (
        <>
          <h2>Organisation members</h2>
          <RoleControl role={role} permission="owner">
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void action(`/v1/organizations/${orgId}/invitations`, "POST", {
                  role: data.get("role"),
                  expires_in_hours: Number(data.get("hours")),
                });
              }}
            >
              <label>
                Invite role
                <select name="role">
                  <option>viewer</option>
                  <option>developer</option>
                  <option>owner</option>
                </select>
              </label>
              <label>
                Expires in hours
                <input name="hours" type="number" defaultValue="72" min="1" max="168" />
              </label>
              <button className="button primary">Create invitation</button>
            </form>
          </RoleControl>
          <div className="settings-list">
            {members.map((member) => (
              <div className="settings-row" key={member.user_id}>
                <div>
                  <b>{member.display_name}</b>
                  <small>{member.email}</small>
                </div>
                <span>{member.role}</span>
                <RoleControl role={role} permission="owner">
                  <select
                    aria-label={`Role for ${member.email}`}
                    value={member.role}
                    onChange={(e) =>
                      void action(`/v1/organizations/${orgId}/members/${member.user_id}`, "PATCH", {
                        role: e.target.value,
                      })
                    }
                  >
                    <option>owner</option>
                    <option>developer</option>
                    <option>viewer</option>
                  </select>
                  <button
                    className="quiet-button"
                    onClick={() =>
                      void action(`/v1/organizations/${orgId}/members/${member.user_id}`, "DELETE")
                    }
                  >
                    Remove
                  </button>
                </RoleControl>
              </div>
            ))}
          </div>
        </>
      )}
      {tab === "Invitations" && (
        <>
          <h2>Invitations</h2>
          <RoleControl role={role} permission="owner">
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void action(`/v1/organizations/${orgId}/invitations`, "POST", {
                  role: data.get("role"),
                  expires_in_hours: Number(data.get("hours")),
                });
              }}
            >
              <label>
                Role
                <select name="role">
                  <option>viewer</option>
                  <option>developer</option>
                  <option>owner</option>
                </select>
              </label>
              <label>
                Expires in hours
                <input name="hours" type="number" defaultValue="72" min="1" max="168" />
              </label>
              <button className="button primary">Create invite link</button>
            </form>
          </RoleControl>
          <div className="settings-list">
            {invitations.map((invite) => (
              <div className="settings-row" key={invite.id}>
                <b>{invite.role}</b>
                <span>
                  {invite.state} · expires {new Date(invite.expires_at).toLocaleString()}
                </span>
                <RoleControl role={role} permission="owner">
                  <button
                    className="quiet-button"
                    onClick={() =>
                      void action(`/v1/organizations/${orgId}/invitations/${invite.id}`, "DELETE")
                    }
                  >
                    Revoke
                  </button>
                </RoleControl>
              </div>
            ))}
          </div>
        </>
      )}
      {tab === "Projects" && (
        <>
          <h2>Projects</h2>
          <RoleControl role={role} permission="owner">
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void action("/v1/projects", "POST", {
                  organization_id: orgId,
                  name: data.get("name"),
                });
              }}
            >
              <label>
                Project name
                <input name="name" required />
              </label>
              <button className="button primary">Create project</button>
            </form>
          </RoleControl>
          <div className="settings-list">
            {projects
              .filter((p) => p.organization_id === orgId)
              .map((p) => (
                <div className="settings-row" key={p.id}>
                  <b>{p.name}</b>
                  <code>{p.id}</code>
                </div>
              ))}
          </div>
        </>
      )}
      {tab === "Project keys" && (
        <>
          <h2>Project keys</h2>
          <RoleControl role={role} permission="owner">
            <form
              className="inline-form"
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void action(`/v1/projects/${projectId}/keys`, "POST", {
                  name: data.get("name"),
                  scopes: data.getAll("scopes"),
                });
              }}
            >
              <label>
                Key name
                <input name="name" required />
              </label>
              <fieldset>
                <legend>Scopes</legend>
                {["traces:write", "traces:read", "prompts:read", "evaluations:run"].map((scope) => (
                  <label key={scope}>
                    <input type="checkbox" name="scopes" value={scope} />
                    {scope}
                  </label>
                ))}
              </fieldset>
              <button className="button primary">Create key</button>
            </form>
          </RoleControl>
          <div className="settings-list">
            {keys.map((key) => (
              <div className="settings-row" key={key.id}>
                <div>
                  <b>{key.name ?? "Unnamed key"}</b>
                  <small>{key.scopes.join(", ")}</small>
                </div>
                <span>{key.revoked_at ? "Revoked" : "Active"}</span>
                <RoleControl role={role} permission="owner">
                  {!key.revoked_at && (
                    <>
                      <button
                        className="quiet-button"
                        onClick={() =>
                          void action(`/v1/projects/${projectId}/keys/${key.id}/rotate`, "POST", {})
                        }
                      >
                        Rotate
                      </button>
                      <button
                        className="quiet-button"
                        onClick={() =>
                          void action(`/v1/projects/${projectId}/keys/${key.id}`, "DELETE")
                        }
                      >
                        Revoke
                      </button>
                    </>
                  )}
                </RoleControl>
              </div>
            ))}
          </div>
        </>
      )}
      {tab === "Audit log" && (
        <>
          <h2>Audit log</h2>
          {role !== "owner" ? (
            <p>Audit history is available to organisation owners.</p>
          ) : (
            <div className="settings-list">
              {audit.map((event) => (
                <div className="settings-row" key={event.id}>
                  <b>{event.action}</b>
                  <span>{event.target_type}</span>
                  <time>{new Date(event.created_at).toLocaleString()}</time>
                </div>
              ))}
              {auditCursor && (
                <button
                  className="button"
                  onClick={() =>
                    void request<{ items: Audit[]; next_cursor: string | null }>(
                      `/v1/audit?organization_id=${orgId}&cursor=${encodeURIComponent(auditCursor)}`,
                    ).then((v) => {
                      if (v) {
                        setAudit((items) => [...items, ...v.items]);
                        setAuditCursor(v.next_cursor ?? "");
                      }
                    })
                  }
                >
                  Load more audit events
                </button>
              )}
            </div>
          )}
        </>
      )}
      {tab === "Pricing" && (
        <>
          <h2>Model pricing</h2>
          <p className="muted">
            Rates are decimal amounts per million tokens. Built-in fictional demo prices are
            read-only.
          </p>
          <RoleControl role={role} permission="owner">
            <form
              className="inline-form pricing-form"
              onSubmit={(e) => {
                e.preventDefault();
                const data = new FormData(e.currentTarget);
                void action("/v1/pricing", "POST", {
                  provider: data.get("provider"),
                  model: data.get("model"),
                  currency: data.get("currency"),
                  input_per_million: data.get("input_per_million"),
                  cached_input_per_million: data.get("cached_input_per_million"),
                  output_per_million: data.get("output_per_million"),
                  effective_from: new Date(String(data.get("effective_from"))).toISOString(),
                });
              }}
            >
              <label>
                Provider
                <input name="provider" required pattern="[a-z0-9][a-z0-9_.\-]{0,63}" />
              </label>
              <label>
                Model
                <input name="model" required maxLength={128} />
              </label>
              <label>
                Currency
                <input name="currency" required pattern="[A-Z]{3}" defaultValue="USD" />
              </label>
              <label>
                Input / million
                <input name="input_per_million" type="number" min="0" step="0.000001" required />
              </label>
              <label>
                Cached input / million
                <input
                  name="cached_input_per_million"
                  type="number"
                  min="0"
                  step="0.000001"
                  required
                />
              </label>
              <label>
                Output / million
                <input name="output_per_million" type="number" min="0" step="0.000001" required />
              </label>
              <label>
                Effective from UTC
                <input name="effective_from" type="datetime-local" required />
              </label>
              <button className="button primary">Add organisation price</button>
            </form>
          </RoleControl>
          <div className="settings-list pricing-list">
            {prices.map((price) => (
              <div className="settings-row pricing-row" key={price.id}>
                <div>
                  <b>
                    {price.provider} / {price.model}
                  </b>
                  <small>
                    {price.currency} · input {price.input_per_million} / cached{" "}
                    {price.cached_input_per_million} / output {price.output_per_million} per million
                  </small>
                </div>
                <span>
                  {price.is_fictional ? (
                    <span className="fictional-badge">Fictional demo price · built-in</span>
                  ) : (
                    "Organisation price"
                  )}
                </span>
                <time>
                  {new Date(price.effective_from).toLocaleString()} –{" "}
                  {price.effective_to ? new Date(price.effective_to).toLocaleString() : "open"}
                </time>
                <RoleControl role={role} permission="owner">
                  {!price.is_fictional && !price.effective_to && (
                    <button
                      className="quiet-button"
                      onClick={() =>
                        void action(`/v1/pricing/${price.id}/close`, "POST", {
                          effective_to: new Date().toISOString(),
                        }).then(() => loadTab())
                      }
                    >
                      Close interval
                    </button>
                  )}
                </RoleControl>
              </div>
            ))}
          </div>
        </>
      )}
      {tab === "Privacy" && <PrivacySettings projectId={projectId} role={role} />}
      <button className="button" onClick={() => void load()}>
        Retry / refresh
      </button>
    </section>
  );
}
