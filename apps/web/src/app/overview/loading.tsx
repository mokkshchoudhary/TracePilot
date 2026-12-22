export default function Loading() {
  return (
    <main className="main-content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ANALYTICS</div>
          <h1>Loading overview…</h1>
          <p>Fetching metrics for the selected project and time range.</p>
        </div>
      </div>
      <div className="kpi-grid">
        {Array.from({ length: 6 }, (_, i) => (
          <div className="kpi-card loading-card" key={i} aria-hidden="true" />
        ))}
      </div>
      <p role="status">Loading analytics data</p>
    </main>
  );
}
