export function IncompleteTraceBanner({
  incomplete,
  reason,
}: {
  incomplete: boolean;
  reason: string | null | undefined;
}) {
  return incomplete ? (
    <section className="incomplete-banner" role="status" aria-label="Incomplete trace">
      <strong>Incomplete trace</strong>
      <p>{reason ?? "Some spans were unavailable when the trace was finalised."}</p>
    </section>
  ) : null;
}
