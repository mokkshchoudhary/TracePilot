import { apiKeyForSelectedProject } from "@/lib/server/api";

// Temporary Milestone 2 development proxy. Milestone 3 replaces project-key proxying with sessions.
export async function GET(request: Request, context: { params: Promise<{ path: string[] }> }) {
  const { path } = await context.params;
  if (!path || path[0] !== "v1" || path.some((part) => part === ".."))
    return Response.json(
      { error: { code: "not_found", message: "Route not found." } },
      { status: 404 },
    );
  const key = await apiKeyForSelectedProject();
  if (!key)
    return Response.json(
      { error: { code: "unauthorized", message: "No development project selected." } },
      { status: 401 },
    );
  const target = new URL(
    `/${path.map(encodeURIComponent).join("/")}`,
    process.env.TRACEPILOT_API_URL ?? "http://127.0.0.1:8000",
  );
  new URL(request.url).searchParams.forEach((value, name) => target.searchParams.set(name, value));
  try {
    const upstream = await fetch(target, {
      headers: { Authorization: `Bearer ${key}`, Accept: "application/json" },
      cache: "no-store",
      signal: AbortSignal.timeout(5000),
    });
    return new Response(await upstream.text(), {
      status: upstream.status,
      headers: {
        "content-type": upstream.headers.get("content-type") ?? "application/json",
        "cache-control": "no-store",
      },
    });
  } catch {
    return Response.json(
      { error: { code: "unavailable", message: "TracePilot API is unavailable." } },
      { status: 503 },
    );
  }
}
