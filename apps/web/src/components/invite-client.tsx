"use client";
import { utc } from "@/lib/format";
import { FormEvent, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { csrfHeader } from "@/lib/csrf";
type Info = { organization_name: string; role: string; expires_at: string; state: string };
export function InviteClient({ token }: { token: string }) {
  const router = useRouter();
  const [info, setInfo] = useState<Info | null>(null);
  const [error, setError] = useState("");
  const [signedIn, setSignedIn] = useState(false);
  useEffect(() => {
    void (async () => {
      const [lookup, status] = await Promise.all([
        fetch(`/api/tp/v1/invitations/${encodeURIComponent(token)}`),
        fetch("/api/tp/v1/auth/status"),
      ]);
      const data = await lookup.json().catch(() => ({}));
      if (!lookup.ok) setError("This invitation has expired, been used, or was revoked.");
      else {
        setInfo(data);
        if (data.state !== "pending") setError(`This invitation is ${data.state}.`);
      }
      const auth = await status.json().catch(() => ({}));
      setSignedIn(Boolean(auth.user));
    })();
  }, [token]);
  async function accept(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const payload = Object.fromEntries(new FormData(event.currentTarget));
    const response = await fetch(`/api/tp/v1/invitations/${encodeURIComponent(token)}/accept`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...csrfHeader(document.cookie) },
      body: signedIn ? undefined : JSON.stringify(payload),
    });
    const body = await response.json().catch(() => ({}));
    if (response.status === 401 && signedIn) {
      router.push(
        `/login?next=${encodeURIComponent(location.pathname + location.search)}&expired=1`,
      );
      return;
    }
    if (!response.ok) {
      setError(body?.error?.message ?? "The invitation could not be accepted.");
      return;
    }
    router.replace("/overview");
    router.refresh();
  }
  return (
    <main className="auth-page">
      <section className="auth-card">
        <div className="brand">
          <span className="brand-mark">T</span>tracepilot
        </div>
        <h1>Join an organisation</h1>
        {info && (
          <p>
            Invitation to <b>{info.organization_name}</b> as <b>{info.role}</b>. Expires{" "}
            {utc(info.expires_at)}.
          </p>
        )}
        {!signedIn && info?.state === "pending" && (
          <form className="auth-form" onSubmit={accept}>
            <label>
              Display name
              <input name="display_name" required />
            </label>
            <label>
              Email
              <input name="email" type="email" required />
            </label>
            <label>
              Password
              <input name="password" type="password" minLength={12} required />
            </label>
            <button className="button primary">Create account and accept</button>
          </form>
        )}
        {signedIn && info?.state === "pending" && (
          <form onSubmit={accept}>
            <button className="button primary">Accept as signed-in user</button>
          </form>
        )}
        {error && (
          <p className="form-error" role="alert">
            {error}
          </p>
        )}
      </section>
    </main>
  );
}
