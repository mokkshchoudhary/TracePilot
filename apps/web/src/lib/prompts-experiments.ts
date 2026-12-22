export type DiffLine = { kind: "added" | "removed" | "unchanged"; text: string };
export function detectVariables(text: string): string[] {
  return [
    ...new Set([...text.matchAll(/\{\{\s*([a-z_][a-z0-9_]{0,63})\s*\}\}/g)].map((m) => m[1])),
  ].sort();
}
export function renderDiff(diff: string): DiffLine[] {
  return diff
    .split("\n")
    .filter(
      (line) => !line.startsWith("@@") && !line.startsWith("--- ") && !line.startsWith("+++ "),
    )
    .map((line) => {
      if (line.startsWith("+")) return { kind: "added", text: line.slice(1) };
      if (line.startsWith("-")) return { kind: "removed", text: line.slice(1) };
      return { kind: "unchanged", text: line.startsWith(" ") ? line.slice(1) : line };
    });
}
export function previewValidation(
  preview: { estimate?: { amount?: string; unknown_prices?: string[] } } | null,
  limit: string,
): string | null {
  if (!preview) return "Waiting for a valid preview.";
  const paid =
    Number(preview.estimate?.amount ?? 0) > 0 || Boolean(preview.estimate?.unknown_prices?.length);
  if (paid && (!limit.trim() || !Number.isFinite(Number(limit)) || Number(limit) <= 0))
    return "A positive spending limit is required for paid or unpriced configurations.";
  if (preview.estimate?.unknown_prices?.length)
    return "Submission is blocked because one or more selected models have unknown prices.";
  return null;
}
export function comparisonDelta(
  baseline: number | null,
  candidate: number | null,
  higherIsBetter: boolean,
) {
  if (
    baseline === null ||
    candidate === null ||
    !Number.isFinite(baseline) ||
    !Number.isFinite(candidate)
  )
    return { text: "Evidence unavailable", direction: "neutral" as const };
  const delta = candidate - baseline;
  const direction =
    Math.abs(delta) < 1e-9 ? "neutral" : delta > 0 === higherIsBetter ? "better" : "worse";
  return { text: `${delta > 0 ? "+" : ""}${delta.toFixed(3)}`, direction };
}
export function csvDownloadUrl(id: string) {
  return `/api/tp/v1/experiments/${encodeURIComponent(id)}/export.csv`;
}
