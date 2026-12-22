import Link from "next/link";
import { apiGet, resolveProjectId } from "@/lib/server/api";
import { HeaderControls } from "./header-controls";
import { SignOutButton } from "./sign-out-button";
import { NotificationBell } from "./notification-bell";
import { DemoBanner } from "./demo-banner";

export async function Shell({
  children,
  page,
  query = {},
  next = "/traces",
}: {
  children: React.ReactNode;
  page: string;
  query?: Record<string, string | undefined>;
  next?: string;
}) {
  const [projectsResult, meResult, projectResult] = await Promise.all([
    apiGet("/v1/projects", undefined, true, next),
    apiGet("/v1/auth/me", undefined, true, next),
    apiGet("/v1/project", undefined, true, next),
  ]);
  const projects = projectsResult.ok ? projectsResult.data : [];
  const demoMode = meResult.ok && meResult.data.email === "demo-viewer@example.invalid";
  const selectedId = await awaitProjectCookie(projects);
  const envs = projectResult.ok ? projectResult.data.environments : [];
  const roleByOrg = new Map(
    meResult.ok ? meResult.data.memberships.map((m) => [m.organization_id, m.role]) : [],
  );
  const nameByOrg = new Map(
    meResult.ok
      ? meResult.data.memberships.map((m) => [m.organization_id, m.organization_name])
      : [],
  );
  const withQuery = (href: string) => {
    const params = new URLSearchParams();
    Object.entries(query).forEach(([key, value]) => {
      if (value && key !== "cursor") params.set(key, value);
    });
    const suffix = params.toString();
    return suffix ? `${href}?${suffix}` : href;
  };
  return (
    <div className="app-shell">
      <header className="topbar">
        <Link className="brand" href="/overview">
          <span className="brand-mark">T</span>
          <span>tracepilot</span>
        </Link>
        <HeaderControls
          projects={projects.map((p) => ({
            id: p.id,
            name: p.name,
            organizationId: p.organization_id,
            organizationName: nameByOrg.get(p.organization_id) ?? "Organisation",
            role: roleByOrg.get(p.organization_id) ?? "viewer",
          }))}
          selected={selectedId}
          environments={envs}
          environment={query.environment}
          range={query.range ?? (query.start_from ? "custom" : undefined)}
          startFrom={query.start_from}
          startTo={query.start_to}
          service={query.service}
        />
        <div className="user-menu">
          <NotificationBell />
          <span>{meResult.ok ? meResult.data.display_name : "Account"}</span>
          <SignOutButton />
        </div>
      </header>
      <DemoBanner active={demoMode} />
      <div className="work-area">
        <aside className="sidebar">
          <div className="side-caption">WORKSPACE</div>
          <Link
            className={page === "Overview" ? "nav-link active" : "nav-link"}
            href={withQuery("/overview")}
          >
            ◫ Overview
          </Link>
          <Link
            className={page === "Models" ? "nav-link active" : "nav-link"}
            href={withQuery("/models")}
          >
            ◷ Models
          </Link>
          <Link
            className={page === "Costs" ? "nav-link active" : "nav-link"}
            href={withQuery("/costs")}
          >
            ◈ Costs
          </Link>
          <Link
            className={page.startsWith("traces") ? "nav-link active" : "nav-link"}
            href={withQuery("/traces")}
          >
            ◫ Traces
          </Link>
          <Link
            className={page.startsWith("sessions") ? "nav-link active" : "nav-link"}
            href={withQuery("/sessions")}
          >
            ◷ Sessions
          </Link>
          <Link
            className={page.startsWith("Alerts") ? "nav-link active" : "nav-link"}
            href="/alerts"
          >
            ◉ Alerts
          </Link>
          <Link
            className={page.startsWith("Incidents") ? "nav-link active" : "nav-link"}
            href="/incidents"
          >
            ◉ Incidents
          </Link>
          <Link
            className={page.startsWith("datasets") ? "nav-link active" : "nav-link"}
            href="/datasets"
          >
            ▤ Datasets
          </Link>
          <Link
            className={page.startsWith("evaluations") ? "nav-link active" : "nav-link"}
            href="/evaluations"
          >
            ◷ Evaluations
          </Link>
          <Link
            className={page.startsWith("prompts") ? "nav-link active" : "nav-link"}
            href="/prompts"
          >
            ✎ Prompts
          </Link>
          <Link
            className={page.startsWith("experiments") ? "nav-link active" : "nav-link"}
            href="/experiments"
          >
            ⚖ Experiments
          </Link>
          {!demoMode && (
            <Link className={page === "Settings" ? "nav-link active" : "nav-link"} href="/settings">
              ⚙ Settings
            </Link>
          )}
          <div className="sidebar-note">
            <span className="live-dot" />
            Connected to TracePilot API
          </div>
        </aside>
        <main className="main-content">
          <div className="breadcrumb">
            <Link href="/traces">Workspace</Link>
            <span>/</span>
            <span>{page}</span>
          </div>
          {children}
        </main>
      </div>
    </div>
  );
}

// The switcher is submitted to a same-origin route which validates membership with the API.
async function awaitProjectCookie(projects: { id: string }[]) {
  const value = await resolveProjectId();
  return value && projects.some((p) => p.id === value) ? value : "";
}
