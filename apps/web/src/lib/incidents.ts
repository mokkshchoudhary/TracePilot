export type AlertRule = {
  id: string;
  name: string;
  metric: string;
  comparator: "gt" | "lt";
  threshold: string;
  window_minutes: number;
  min_samples: number;
  cooldown_minutes: number;
  environment: string | null;
  enabled: boolean;
  muted_until: string | null;
  notify_webhook?: boolean;
};
export type AlertEvaluation = {
  id: string;
  evaluated_at: string;
  window_start: string;
  window_end: string;
  value: string | null;
  samples: number;
  breached: boolean;
  outcome: string;
};
export type Incident = {
  id: string;
  rule_id: string;
  rule_name: string;
  previous_incident_id: string | null;
  status: "open" | "acknowledged" | "resolved";
  opened_at: string;
  acknowledged_at: string | null;
  resolved_at: string | null;
  resolved_reason: string | null;
  last_value: string | null;
  peak_value: string | null;
  breach_count: number;
};
export type Notification = {
  id: string;
  incident_id: string;
  event: string;
  created_at: string;
  read_at: string | null;
};
export type Page<T> = { items: T[]; next_cursor: string | null };

export function alertRuleValid(
  rule: Pick<
    AlertRule,
    "name" | "threshold" | "window_minutes" | "min_samples" | "cooldown_minutes"
  >,
) {
  return (
    Boolean(rule.name.trim()) &&
    Number.isFinite(Number(rule.threshold)) &&
    Number(rule.window_minutes) >= 5 &&
    Number.isInteger(Number(rule.min_samples)) &&
    Number(rule.min_samples) >= 1 &&
    Number.isInteger(Number(rule.cooldown_minutes)) &&
    Number(rule.cooldown_minutes) >= 0
  );
}
