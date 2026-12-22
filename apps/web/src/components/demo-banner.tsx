export function DemoBanner({ active }: { active: boolean }) {
  return active ? (
    <div className="demo-banner" role="status">
      Read-only demo · synthetic data
    </div>
  ) : null;
}
