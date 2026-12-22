import { redirect } from "next/navigation";
import { apiGet } from "@/lib/server/api";
import { AuthPanel } from "@/components/auth-panel";
export const instant = false;
export default async function SetupPage() {
  const result = await apiGet("/v1/auth/status", undefined, false);
  if (result.ok && result.data.demo_mode) redirect("/login");
  if (result.ok && !result.data.setup_required) redirect(result.data.user ? "/overview" : "/login");
  return (
    <main className="auth-page">
      <section className="auth-card">
        <div className="brand">
          <span className="brand-mark">T</span>tracepilot
        </div>
        <p className="eyebrow">FIRST RUN</p>
        <h1>Create your workspace</h1>
        <p>Set up the owner account and organisation for this TracePilot instance.</p>
        <AuthPanel mode="setup" />
      </section>
    </main>
  );
}
