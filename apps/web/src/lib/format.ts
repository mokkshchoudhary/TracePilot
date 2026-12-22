export function duration(ms: number) {
  return `${new Intl.NumberFormat("en-US", { minimumFractionDigits: 1, maximumFractionDigits: 1 }).format(ms)} ms`;
}
export function tokens(value: number | null | undefined) {
  return value == null ? "Unknown" : new Intl.NumberFormat("en-US").format(value);
}
export function utc(value: string | Date) {
  const d = new Date(value);
  return `${d.getUTCFullYear()}-${String(d.getUTCMonth() + 1).padStart(2, "0")}-${String(d.getUTCDate()).padStart(2, "0")} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")}:${String(d.getUTCSeconds()).padStart(2, "0")}.${String(d.getUTCMilliseconds()).padStart(3, "0")} UTC`;
}
export function shortId(id: string) {
  return `${id.slice(0, 8)}…${id.slice(-6)}`;
}
export function queryString(values: Record<string, string | undefined>, omit: string[] = []) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(values)) if (v && !omit.includes(k)) p.set(k, v);
  return p.toString();
}
