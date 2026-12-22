export default function Loading() {
  return (
    <main className="loading-state" aria-label="Loading traces">
      <div className="skeleton title-skeleton" />
      <div className="skeleton filter-skeleton" />
      <div className="skeleton table-skeleton" />
      <div className="skeleton table-skeleton" />
    </main>
  );
}
