import Link from "next/link";
import { devProjects, selectedProject } from "@/lib/server/projects";
import { apiGet } from "@/lib/server/api";
import { HeaderControls } from "./header-controls";

export async function Shell({
  children,
  page,
  query = {},
}: {
  children: React.ReactNode;
  page: string;
  query?: Record<string, string | undefined>;
}) {
  const [projects, chosen, projectResult] = await Promise.all([
    devProjects(),
    selectedProject(),
    apiGet("/v1/project"),
  ]);
  const envs = projectResult.ok ? projectResult.data.environments : [];
  const withQuery = (href: string) => {
    const q = new URLSearchParams();
    Object.entries(query).forEach(([k, v]) => {
      if (v && k !== "cursor") q.set(k, v);
    });
    const suffix = q.toString();
    return suffix ? `${href}?${suffix}` : href;
  };
  return (
    <div className="app-shell">
      <header className="topbar">
        <Link className="brand" href="/traces">
          <span className="brand-mark">T</span>
          <span>tracepilot</span>
        </Link>
        <HeaderControls
          projects={projects.map(({ id, name }) => ({ id, name }))}
          selected={chosen?.id ?? ""}
          environments={envs}
          environment={query.environment}
          range={query.range ?? (query.start_from ? "custom" : undefined)}
          startFrom={query.start_from}
          startTo={query.start_to}
        />
      </header>
      <div className="work-area">
        <aside className="sidebar">
          <div className="side-caption">WORKSPACE</div>
          <Link
            className={page.startsWith("traces") ? "nav-link active" : "nav-link"}
            href={withQuery("/traces")}
          >
            <span className="nav-icon">◫</span>Traces
          </Link>
          <Link
            className={page.startsWith("sessions") ? "nav-link active" : "nav-link"}
            href={withQuery("/sessions")}
          >
            <span className="nav-icon">◷</span>Sessions
          </Link>
          <div className="sidebar-note">
            <span className="live-dot" />
            Local development
            <br />
            <small>Connected to TracePilot API</small>
          </div>
        </aside>
        <main className="main-content">
          <div className="breadcrumb">
            <Link href={withQuery("/traces")}>Workspace</Link>
            <span>/</span>
            <span>{page}</span>
          </div>
          {children}
        </main>
      </div>
    </div>
  );
}
