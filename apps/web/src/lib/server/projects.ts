import "server-only";
import { readFile } from "node:fs/promises";
import path from "node:path";

export type DevProject = { id: string; name: string; key: string };

export async function devProjects(): Promise<DevProject[]> {
  const file = process.env.TRACEPILOT_DEV_KEYS_FILE ?? "../../.tracepilot/dev-projects.json";
  try {
    const parsed = JSON.parse(
      await readFile(path.resolve(/* turbopackIgnore: true */ process.cwd(), file), "utf8"),
    ) as { projects?: DevProject[] };
    return (parsed.projects ?? []).filter(
      (p) =>
        p && typeof p.id === "string" && typeof p.name === "string" && typeof p.key === "string",
    );
  } catch {
    return [];
  }
}

export async function selectedProjectId() {
  const { cookies } = await import("next/headers");
  return (await cookies()).get("tp_project")?.value;
}

export async function selectedProject() {
  const projects = await devProjects();
  const chosen = await selectedProjectId();
  return projects.find((p) => p.id === chosen) ?? projects[0] ?? null;
}
