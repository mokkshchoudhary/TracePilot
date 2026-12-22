import { resolveProjectId } from "@/lib/server/api";

export function proxyHeaders(request: Request, projectId?: string): Headers {
  const headers = new Headers();
  const cookie = request.headers.get("cookie");
  const csrf = request.headers.get("x-csrf-token");
  const contentType = request.headers.get("content-type");
  if (cookie) headers.set("cookie", cookie);
  if (csrf) headers.set("x-csrf-token", csrf);
  if (contentType) headers.set("content-type", contentType);
  if (projectId) headers.set("x-tracepilot-project", projectId);
  // Forward the browser's real origin so the API's allowed-origin check sees who initiated the
  // request; fall back to the Host header (request.url uses the server bind address).
  const host = request.headers.get("host");
  const origin =
    request.headers.get("origin") ??
    (host ? `${new URL(request.url).protocol}//${host}` : new URL(request.url).origin);
  headers.set("origin", origin);
  headers.set("accept", request.headers.get("accept") ?? "application/json");
  return headers;
}
export function isAllowedApiPath(path: string[] | undefined): boolean {
  return Boolean(
    path?.length && path[0] === "v1" && path.every((part) => part !== ".." && !part.includes("/")),
  );
}

async function forward(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!isAllowedApiPath(path))
    return Response.json(
      { error: { code: "not_found", message: "Route not found." } },
      { status: 404 },
    );
  const method = request.method.toUpperCase();
  if (!["GET", "POST", "PUT", "PATCH", "DELETE"].includes(method))
    return Response.json(
      { error: { code: "method_not_allowed", message: "Method not allowed." } },
      { status: 405 },
    );
  // An explicit project header (e.g. settings for a chosen project) wins; the API authorises it.
  const projectId = request.headers.get("x-tracepilot-project") ?? (await resolveProjectId());
  const target = new URL(
    `/${path.map(encodeURIComponent).join("/")}`,
    process.env.TRACEPILOT_API_URL ?? "http://127.0.0.1:8000",
  );
  new URL(request.url).searchParams.forEach((value, key) => target.searchParams.set(key, value));
  try {
    const upstream = await fetch(target, {
      method,
      headers: proxyHeaders(request, projectId),
      body: method === "GET" ? undefined : request.body,
      // Streaming request and response bodies allow the later SSE endpoints to pass through.
      duplex: method === "GET" ? undefined : "half",
      cache: "no-store",
      signal: request.headers.get("accept")?.includes("text/event-stream")
        ? undefined
        : AbortSignal.timeout(30000),
    } as RequestInit & { duplex?: "half" });
    const headers = new Headers();
    for (const name of ["content-type", "cache-control", "content-disposition"]) {
      const value = upstream.headers.get(name);
      if (value) headers.set(name, value);
    }
    const cookiesOut = upstream.headers.getSetCookie?.() ?? [];
    for (const value of cookiesOut) headers.append("set-cookie", value);
    headers.set("cache-control", "no-store");
    return new Response(upstream.body, { status: upstream.status, headers });
  } catch {
    return Response.json(
      { error: { code: "unavailable", message: "TracePilot API is unavailable." } },
      { status: 503 },
    );
  }
}

export const GET = forward;
export const POST = forward;
export const PUT = forward;
export const PATCH = forward;
export const DELETE = forward;
