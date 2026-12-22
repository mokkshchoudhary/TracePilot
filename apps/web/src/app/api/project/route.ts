import { cookies } from "next/headers";

export async function POST(request: Request) {
  // Same-origin only: the selection is a UI preference, but cross-site posts have no business here.
  const origin = request.headers.get("origin");
  if (origin && new URL(origin).host !== request.headers.get("host"))
    return Response.json({ error: "Cross-origin request rejected." }, { status: 403 });
  let id: unknown;
  try {
    id = (await request.formData()).get("id");
  } catch {
    return Response.json({ error: "Invalid project request." }, { status: 400 });
  }
  if (typeof id !== "string") return Response.json({ error: "Unknown project." }, { status: 400 });
  const jar = await cookies();
  const base = process.env.TRACEPILOT_API_URL ?? "http://127.0.0.1:8000";
  let response: Response;
  try {
    response = await fetch(new URL("/v1/projects", base), {
      headers: {
        Cookie: [
          `tp_session=${jar.get("tp_session")?.value ?? ""}`,
          `tp_csrf=${jar.get("tp_csrf")?.value ?? ""}`,
        ].join("; "),
        Accept: "application/json",
      },
      cache: "no-store",
    });
  } catch {
    return Response.json({ error: "TracePilot API is unavailable." }, { status: 503 });
  }
  if (!response.ok)
    return Response.json(
      { error: "Unable to verify project access." },
      { status: response.status },
    );
  const projects = (await response.json()) as { id: string }[];
  if (!projects.some((project) => project.id === id))
    return Response.json({ error: "Unknown project." }, { status: 404 });
  jar.set("tp_project", id, {
    httpOnly: true,
    sameSite: "lax",
    secure: new URL(request.url).protocol === "https:",
    path: "/",
  });
  // Relative Location keeps the browser on the host it used (request.url is the bind address).
  return new Response(null, { status: 303, headers: { Location: "/traces" } });
}
