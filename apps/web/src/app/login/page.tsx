import Link from "next/link";
import { redirect } from "next/navigation";
import { apiGet } from "@/lib/server/api";
import { AuthPanel } from "@/components/auth-panel";
export const instant = false;
export default async function LoginPage({
  searchParams,
}: {
  searchParams: Promise<{ next?: string; expired?: string }>;
}) {
  const query = await searchParams;
  const status = await apiGet("/v1/auth/status");
  if (status.ok && status.data.setup_required && !status.data.demo_mode) redirect("/setup");
  if (status.ok && status.data.user)
    redirect(query.next?.startsWith("/") ? query.next : "/overview");
  const next = query.next?.startsWith("/") ? query.next : "/overview";
  return (
    <main className="auth-page">
      <section className="auth-card">
        <div className="brand">
          <span className="brand-mark">T</span>tracepilot
        </div>
        <p className="eyebrow">ACCOUNT</p>
        <h1>Welcome back</h1>
        {query.expired && (
          <p className="form-error" role="status">
            Your session expired. Sign in to continue.
          </p>
        )}
        {status.ok && status.data.demo_mode ? (
          <AuthPanel mode="login" next="/overview" demoMode />
        ) : (
          <AuthPanel mode="login" next={next} />
        )}
        {!(status.ok && status.data.demo_mode) && (
          <p className="muted">
            <Link href="/setup">First run setup</Link>
          </p>
        )}
      </section>
    </main>
  );
}
