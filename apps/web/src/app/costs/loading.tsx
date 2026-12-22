export default function Loading() {
  return (
    <main className="main-content">
      <div className="page-heading">
        <div>
          <div className="eyebrow">ANALYTICS</div>
          <h1>Loading costs…</h1>
          <p>Fetching priced and unpriced model usage.</p>
        </div>
      </div>
      <div className="chart-card loading-card" aria-hidden="true" />
      <p role="status">Loading cost data</p>
    </main>
  );
}
