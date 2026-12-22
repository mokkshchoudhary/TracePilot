import Link from "next/link";
export default function NotFound() {
  return (
    <main className="not-found">
      <span className="not-found-code">404</span>
      <h1>Trace not found</h1>
      <p>This trace may not exist in the selected project, or it may have been removed.</p>
      <Link className="button primary" href="/traces">
        Back to traces
      </Link>
    </main>
  );
}
