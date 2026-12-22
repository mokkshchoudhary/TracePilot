import Link from "next/link";

export function EmptyState({
  title = "No traces match these filters",
  children,
  isEmptyProject = false,
}: {
  title?: string;
  children?: React.ReactNode;
  isEmptyProject?: boolean;
}) {
  const heading = isEmptyProject ? "No traces yet" : title;
  const description = isEmptyProject
    ? "This project has not received any traces. Seed synthetic traces or run the support demo to get started."
    : (children ?? "Try changing the time range or clearing one or more filters.");

  return (
    <section className="state-card">
      <div className="state-icon">⌕</div>
      <h2>{heading}</h2>
      <p>{description}</p>
      <div className="command-card">
        <span>Seed synthetic traces</span>
        <code>
          uv run python -m tracepilot_api.seed --dev-keys-file .tracepilot/dev-projects.json
        </code>
        <span>Or run the support demo</span>
        <code>uv run python examples/support_demo.py</code>
      </div>
    </section>
  );
}

export function ApiErrorState({
  message,
  resetHref = "/traces",
}: {
  message: string;
  resetHref?: string;
}) {
  return (
    <section className="state-card error-state">
      <div className="state-icon">!</div>
      <h2>Couldn’t load traces</h2>
      <p>{message}</p>
      <div className="state-actions">
        <Link className="button primary" href={resetHref}>
          Retry
        </Link>
        <Link className="button" href="/traces">
          Reset filters
        </Link>
      </div>
    </section>
  );
}
