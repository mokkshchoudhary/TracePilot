import { projectExists } from "@/lib/server/api";
import { cookies } from "next/headers";

// Temporary Milestone 2 project selection. Cookie contains only the project ID; Milestone 3 uses sessions.
export async function POST(request: Request) {
  const isForm = !(request.headers.get("content-type") ?? "").includes("application/json");
  let id: unknown;
  try {
    id = isForm ? (await request.formData()).get("id") : (await request.json()).id;
  } catch {
    return Response.json({ error: "Invalid project request." }, { status: 400 });
  }
  if (typeof id !== "string" || !(await projectExists(id)))
    return Response.json({ error: "Unknown project." }, { status: 400 });
  (await cookies()).set("tp_project", id, {
    httpOnly: true,
    sameSite: "lax",
    secure: new URL(request.url).protocol === "https:",
    path: "/",
  });
  // Form posts (the header switcher) go back to the trace list of the newly selected project.
  if (isForm) return new Response(null, { status: 303, headers: { Location: "/traces" } });
  return Response.json({ ok: true });
}
