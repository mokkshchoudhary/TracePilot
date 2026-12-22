import Link from "next/link";
export default function NotFound() {
  return (
    <main className="not-found">
      <span className="not-found-code">404</span>
      <h1>Session not found</h1>
      <p>This session does not exist in the selected project.</p>
      <Link className="button primary" href="/sessions">
        Back to sessions
      </Link>
    </main>
  );
}
