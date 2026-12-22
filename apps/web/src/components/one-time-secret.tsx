"use client";

import { useState } from "react";

export function OneTimeSecret({ value, label = "Secret" }: { value: string; label?: string }) {
  const [copied, setCopied] = useState(false);
  return (
    <section className="secret-panel" aria-label={`${label} shown once`}>
      <strong>{label} shown once</strong>
      <p>Copy and store this value now. It will not be available after you leave this page.</p>
      <code>{value}</code>
      <button
        type="button"
        onClick={() => void navigator.clipboard.writeText(value).then(() => setCopied(true))}
      >
        {copied ? "Copied" : `Copy ${label.toLowerCase()}`}
      </button>
    </section>
  );
}
