"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";

type HeaderControlsProps = {
  projects: {
    id: string;
    name: string;
    organizationId: string;
    organizationName: string;
    role: string;
  }[];
  selected: string;
  environments: string[];
  environment?: string;
  range?: string;
  startFrom?: string;
  startTo?: string;
  service?: string;
};

export function HeaderControls({
  projects,
  selected,
  environments,
  environment,
  range,
  startFrom,
  startTo,
  service,
}: HeaderControlsProps) {
  const router = useRouter();

  useEffect(() => {
    if (selected || !projects[0]) return;
    const body = new FormData();
    body.set("id", projects[0].id);
    void fetch("/api/project", { method: "POST", body }).then(() => router.refresh());
  }, [projects, router, selected]);

  function update(values: Record<string, string>) {
    const params = new URLSearchParams(location.search);
    for (const [key, value] of Object.entries(values)) {
      if (value) params.set(key, value);
      else params.delete(key);
    }
    params.delete("cursor");
    router.push(`${location.pathname}?${params}`);
  }

  const localInput = (value?: string) => (value ? new Date(value).toISOString().slice(0, 16) : "");

  return (
    <div className="header-control-wrap">
      <div className="header-controls">
        {/* A plain form so switching works before hydration; JS submits it on change. */}
        <form className="control-label" method="post" action="/api/project">
          <label htmlFor="project-select">Project</label>
          <select
            id="project-select"
            name="id"
            aria-label="Project"
            defaultValue={selected || projects[0]?.id || ""}
            onChange={(event) => event.currentTarget.form?.requestSubmit()}
          >
            {Array.from(new Set(projects.map((project) => project.organizationId))).map(
              (organizationId) => (
                <optgroup
                  key={organizationId}
                  label={
                    projects.find((project) => project.organizationId === organizationId)
                      ?.organizationName ?? organizationId
                  }
                >
                  {projects
                    .filter((project) => project.organizationId === organizationId)
                    .map((project) => (
                      <option key={project.id} value={project.id}>
                        {project.name} · {project.role}
                      </option>
                    ))}
                </optgroup>
              ),
            )}
          </select>
          <noscript>
            <button type="submit">Switch project</button>
          </noscript>
        </form>
        <label className="control-label">
          Environment
          <select
            aria-label="Environment"
            value={environment ?? "all"}
            onChange={(event) =>
              update({ environment: event.target.value === "all" ? "" : event.target.value })
            }
          >
            <option value="all">All environments</option>
            {environments.map((env) => (
              <option key={env}>{env}</option>
            ))}
          </select>
        </label>
        <label className="control-label">
          Time range
          <select
            aria-label="Time range"
            value={range ?? "all"}
            onChange={(event) => {
              const now = Date.now();
              const value = event.target.value;
              const offsets: Record<string, number> = {
                "1h": 3_600_000,
                "24h": 86_400_000,
                "7d": 604_800_000,
              };
              update({
                range: value === "all" ? "" : value,
                start_from: offsets[value] ? new Date(now - offsets[value]).toISOString() : "",
                start_to: "",
              });
            }}
          >
            <option value="all">All time</option>
            <option value="1h">Last 1 hour</option>
            <option value="24h">Last 24 hours</option>
            <option value="7d">Last 7 days</option>
            <option value="custom">Custom UTC</option>
          </select>
        </label>
      </div>
      <label className="control-label service-filter">
        Service
        <input
          aria-label="Service filter"
          defaultValue={service ?? ""}
          placeholder="All services"
          onBlur={(event) => update({ service: event.target.value.trim() })}
          onKeyDown={(event) => {
            if (event.key === "Enter") {
              event.preventDefault();
              update({ service: event.currentTarget.value.trim() });
            }
          }}
        />
      </label>
      {range === "custom" && (
        <div className="custom-range">
          <span>UTC range</span>
          <input
            aria-label="From UTC"
            type="datetime-local"
            step="0.001"
            value={localInput(startFrom)}
            onChange={(event) =>
              update({
                range: "custom",
                start_from: event.target.value
                  ? new Date(`${event.target.value}Z`).toISOString()
                  : "",
              })
            }
          />
          <span>to</span>
          <input
            aria-label="To UTC"
            type="datetime-local"
            step="0.001"
            value={localInput(startTo)}
            onChange={(event) =>
              update({
                range: "custom",
                start_to: event.target.value
                  ? new Date(`${event.target.value}Z`).toISOString()
                  : "",
              })
            }
          />
        </div>
      )}
    </div>
  );
}
