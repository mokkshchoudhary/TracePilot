import { apiGet, resolveProjectId } from "@/lib/server/api";

export async function selectedProjectRole(): Promise<string> {
  const [projects, me, selected] = await Promise.all([
    apiGet("/v1/projects"),
    apiGet("/v1/auth/me"),
    resolveProjectId(),
  ]);
  if (!projects.ok || !me.ok || !selected) return "viewer";
  const project = projects.data.find((x) => x.id === selected);
  return project
    ? (me.data.memberships.find((x) => x.organization_id === project.organization_id)?.role ??
        "viewer")
    : "viewer";
}
