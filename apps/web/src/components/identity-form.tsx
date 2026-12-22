"use client";

import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { csrfHeader } from "@/lib/csrf";
import { OneTimeSecret } from "./one-time-secret";

type Field = {
  name: string;
  label: string;
  type?: string;
  required?: boolean;
  defaultValue?: string;
  options?: string[];
};
export function IdentityForm({
  endpoint,
  method = "POST",
  fields,
  submit,
  afterSuccess,
}: {
  endpoint: string;
  method?: string;
  fields: Field[];
  submit: string;
  afterSuccess?: () => void;
}) {
  const router = useRouter();
  const [error, setError] = useState("");
  const [secret, setSecret] = useState("");
  const [success, setSuccess] = useState("");
  async function send(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSuccess("");
    const data: Record<string, unknown> = Object.fromEntries(new FormData(event.currentTarget));
    const response = await fetch(endpoint.startsWith("/") ? endpoint : `/api/tp${endpoint}`, {
      method,
      headers: { "Content-Type": "application/json", ...csrfHeader(document.cookie) },
      body: method === "GET" || method === "DELETE" ? undefined : JSON.stringify(data),
    });
    const body = await response.json().catch(() => ({}));
    if (response.status === 401) {
      router.push(
        `/login?next=${encodeURIComponent(location.pathname + location.search)}&expired=1`,
      );
      return;
    }
    if (!response.ok) {
      setError(body?.error?.message ?? body?.detail ?? "The request could not be completed.");
      return;
    }
    if (typeof body.key === "string") setSecret(body.key);
    else if (typeof body.invite_path === "string")
      setSecret(new URL(body.invite_path, location.origin).toString());
    else setSuccess("Saved successfully.");
    afterSuccess?.();
  }
  return (
    <>
      <form className="identity-form" onSubmit={send}>
        {fields.map((field) => (
          <label key={field.name}>
            {field.label}
            {field.options ? (
              <select name={field.name} defaultValue={field.defaultValue ?? field.options[0]}>
                {field.options.map((value) => (
                  <option key={value} value={value}>
                    {value}
                  </option>
                ))}
              </select>
            ) : (
              <input
                name={field.name}
                type={field.type ?? "text"}
                required={field.required ?? true}
                defaultValue={field.defaultValue}
              />
            )}
          </label>
        ))}
        <button className="button primary" type="submit">
          {submit}
        </button>
      </form>
      {error && (
        <p className="form-error" role="alert">
          {error}
        </p>
      )}
      {success && (
        <p className="form-success" role="status">
          {success}
        </p>
      )}
      {secret && (
        <OneTimeSecret
          label={secret.startsWith("http") ? "Invite link" : "API key"}
          value={secret}
        />
      )}
    </>
  );
}
