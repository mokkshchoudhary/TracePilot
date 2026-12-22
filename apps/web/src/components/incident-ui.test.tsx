import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { AlertRuleForm } from "./alert-workspace";
import { IncidentActions } from "./incident-actions";
import { NotificationBell } from "./notification-bell";
import { alertRuleValid } from "@/lib/incidents";

const incident = {
  id: "i1",
  rule_id: "r1",
  rule_name: "Errors",
  previous_incident_id: null,
  status: "open" as const,
  opened_at: "2026-01-01T00:00:00Z",
  acknowledged_at: null,
  resolved_at: null,
  resolved_reason: null,
  last_value: "25",
  peak_value: "25",
  breach_count: 1,
};
describe("incident UI", () => {
  it("validates alert rule boundaries before submitting", () => {
    expect(
      alertRuleValid({
        name: " ",
        threshold: "10",
        window_minutes: 5,
        min_samples: 1,
        cooldown_minutes: 0,
      }),
    ).toBe(false);
    expect(
      alertRuleValid({
        name: "Errors",
        threshold: "10",
        window_minutes: 5,
        min_samples: 1,
        cooldown_minutes: 0,
      }),
    ).toBe(true);
    render(<AlertRuleForm onSaved={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "   " } });
    fireEvent.click(screen.getByRole("button", { name: "Create alert rule" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Enter a name");
  });
  it("shows incident actions only to owner and developer on active incidents", () => {
    const { rerender } = render(<IncidentActions incident={incident} role="viewer" />);
    expect(screen.queryByRole("button", { name: "Acknowledge" })).toBeNull();
    rerender(<IncidentActions incident={incident} role="developer" />);
    expect(screen.getByRole("button", { name: "Acknowledge" })).toBeVisible();
    rerender(<IncidentActions incident={{ ...incident, status: "resolved" }} role="owner" />);
    expect(screen.queryByRole("button", { name: "Resolve" })).toBeNull();
  });
  it("renders the unread notification badge count", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      new Response(JSON.stringify({ items: [], unread_count: 4, next_cursor: null }), {
        status: 200,
      }),
    );
    render(<NotificationBell />);
    expect(await screen.findByRole("button", { name: "Notifications, 4 unread" })).toBeVisible();
    vi.restoreAllMocks();
  });
});
