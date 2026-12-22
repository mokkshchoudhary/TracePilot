import "server-only";
import type { components } from "@/lib/api-types";
import { devProjects, selectedProject } from "./projects";

type ApiError = { error: { code: string; message: string; details?: unknown } };
export type ApiResult<T> =
  | { ok: true; data: T }
  | { ok: false; kind: "error"; status: number; error: ApiError["error"] }
  | { ok: false; kind: "unavailable"; message: string };
type GetPath =
  "/v1/project" | "/v1/traces" | `/v1/traces/${string}` | "/v1/sessions" | `/v1/sessions/${string}`;
type ResponseFor<P extends GetPath> = P extends "/v1/project"
  ? components["schemas"]["ProjectOut"]
  : P extends "/v1/traces"
    ? components["schemas"]["TraceList"]
    : P extends `/v1/traces/${string}`
      ? components["schemas"]["TraceDetail"]
      : P extends "/v1/sessions"
        ? components["schemas"]["SessionList"]
        : components["schemas"]["SessionDetail"];
export async function apiGet<P extends GetPath>(
  endpoint: P,
  query?: URLSearchParams,
): Promise<ApiResult<ResponseFor<P>>> {
  const project = await selectedProject();
  if (!project)
    return {
      ok: false,
      kind: "error",
      status: 401,
      error: {
        code: "unauthorized",
        message: "No local development project is configured. Run the seed command.",
      },
    };
  try {
    const base = process.env.TRACEPILOT_API_URL ?? "http://127.0.0.1:8000";
    const url = new URL(endpoint, base);
    query?.forEach((value, key) => url.searchParams.set(key, value));
    const response = await fetch(url, {
      headers: { Authorization: `Bearer ${project.key}`, Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    const payload = await response.json();
    if (!response.ok)
      return {
        ok: false,
        kind: "error",
        status: response.status,
        error: payload?.error ?? { code: "api_error", message: "The API request failed." },
      };
    return { ok: true, data: payload as ResponseFor<P> };
  } catch {
    return {
      ok: false,
      kind: "unavailable",
      message: "TracePilot API is unavailable. Check that the API is running, then retry.",
    };
  }
}

export async function apiKeyForSelectedProject() {
  const selected = await selectedProject();
  return selected?.key;
}

export async function projectExists(id: string) {
  return (await devProjects()).some((p) => p.id === id);
}
