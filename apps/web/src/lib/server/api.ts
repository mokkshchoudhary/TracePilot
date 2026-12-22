import { cache } from "react";
import "server-only";
import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import type { components } from "@/lib/api-types";

type ApiError = { code: string; message: string; details?: unknown };
export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; kind: "error"; status: number; error: ApiError }
  | { ok: false; kind: "unavailable"; message: string };
type Schemas = components["schemas"];
type Path = `/v1/${string}`;
type DataFor<P extends Path> = P extends "/v1/projects"
  ? Schemas["ProjectIdentityOut"][]
  : P extends "/v1/project"
    ? Schemas["ProjectOut"]
    : P extends "/v1/auth/status"
      ? Schemas["AuthStatusOut"]
      : P extends "/v1/auth/me"
        ? Schemas["MeOut"]
        : P extends "/v1/organizations"
          ? Schemas["OrganizationOut"][]
          : P extends `/v1/traces/${string}`
            ? Schemas["TraceDetail"]
            : P extends "/v1/traces"
              ? Schemas["TraceList"]
              : P extends "/v1/sessions"
                ? Schemas["SessionList"]
                : P extends `/v1/sessions/${string}`
                  ? Schemas["SessionDetail"]
                  : unknown;

const apiBase = () => process.env.TRACEPILOT_API_URL ?? "http://127.0.0.1:8000";

function sessionCookieHeader(jar: Awaited<ReturnType<typeof cookies>>): string {
  return ["tp_session", "tp_csrf"]
    .map((name) => {
      const value = jar.get(name)?.value;
      return value ? `${name}=${value}` : "";
    })
    .filter(Boolean)
    .join("; ");
}

// The selected project for this request: the tp_project cookie if the user can still access it,
// otherwise the first project they can access (new users have no cookie yet). Cached per request.
export const resolveProjectId = cache(async (): Promise<string | undefined> => {
  const jar = await cookies();
  const cookieHeader = sessionCookieHeader(jar);
  if (!cookieHeader) return undefined;
  try {
    const response = await fetch(new URL("/v1/projects", apiBase()), {
      headers: { Cookie: cookieHeader, Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    if (!response.ok) return jar.get("tp_project")?.value;
    const projects = (await response.json()) as { id: string }[];
    const chosen = jar.get("tp_project")?.value;
    return projects.find((project) => project.id === chosen)?.id ?? projects[0]?.id;
  } catch {
    return jar.get("tp_project")?.value;
  }
});

export async function apiGet<P extends Path>(
  endpoint: P,
  query?: URLSearchParams,
  redirectOnSetup = true,
  next = "/traces",
): Promise<ApiResult<DataFor<P>>> {
  const jar = await cookies();
  const url = new URL(endpoint, apiBase());
  query?.forEach((value, key) => url.searchParams.set(key, value));
  const cookieHeader = sessionCookieHeader(jar);
  const projectId = (endpoint as string) === "/v1/projects" ? undefined : await resolveProjectId();
  try {
    const response = await fetch(url, {
      headers: {
        ...(cookieHeader ? { Cookie: cookieHeader } : {}),
        ...(projectId ? { "X-TracePilot-Project": projectId } : {}),
        Accept: "application/json",
      },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    const payload = await response.json().catch(() => null);
    if ((endpoint as string) !== "/v1/auth/status" && response.status === 401) {
      redirect(`/login?next=${encodeURIComponent(next)}&expired=1`);
    }
    if (
      response.ok &&
      redirectOnSetup &&
      (endpoint as string) === "/v1/auth/status" &&
      payload?.setup_required
    )
      redirect("/setup");
    if (!response.ok)
      return {
        ok: false,
        kind: "error",
        status: response.status,
        error: payload?.error ?? { code: "api_error", message: "The API request failed." },
      };
    return { ok: true, data: payload as DataFor<P> };
  } catch (error) {
    if (error instanceof Error && error.message === "NEXT_REDIRECT") throw error;
    return {
      ok: false,
      kind: "unavailable",
      message: "TracePilot API is unavailable. Check that the API is running, then retry.",
    };
  }
}
