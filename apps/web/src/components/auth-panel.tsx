"use client";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";

export function AuthPanel({
  mode,
  next = "/overview",
}: {
  mode: "setup" | "login";
  next?: string;
}) {
  const router = useRouter();
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    const payload = Object.fromEntries(new FormData(event.currentTarget));
    const response = await fetch(`/api/tp/v1/auth/${mode}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      setError(result?.error?.message ?? "Unable to sign in.");
      return;
    }
    router.replace(next);
    router.refresh();
  }
  return (
    <form className="auth-form" onSubmit={submit}>
      {mode === "setup" && (
        <label>
          Display name
          <input name="display_name" autoComplete="name" required />
        </label>
      )}
      <label>
        Email
        <input name="email" type="email" autoComplete="email" required />
      </label>
      <label>
        Password
        <input
          name="password"
          type="password"
          autoComplete={mode === "login" ? "current-password" : "new-password"}
          minLength={mode === "setup" ? 12 : 1}
          required
        />
      </label>
      {mode === "setup" && (
        <>
          <label>
            Organisation name
            <input name="organization_name" required />
          </label>
          <p className="muted">Use at least 12 characters for the password.</p>
        </>
      )}
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      <button className="button primary" type="submit">
        {mode === "setup" ? "Create workspace" : "Sign in"}
      </button>
    </form>
  );
}
