export default function Loading() {
  return (
    <main className="main-content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ANALYTICS</div>
          <h1>Loading models…</h1>
          <p>Fetching provider and model usage.</p>
        </div>
      </div>
      <div className="chart-card loading-card" aria-hidden="true" />
      <p role="status">Loading model data</p>
    </main>
  );
}
