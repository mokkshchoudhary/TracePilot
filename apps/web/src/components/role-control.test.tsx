import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { RoleControl } from "./role-control";

describe("role controls", () => {
  it("hides owner-only controls from developers and viewers", () => {
    const { rerender } = render(
      <RoleControl role="viewer" permission="owner">
        <button>Rotate key</button>
      </RoleControl>,
    );
    expect(screen.queryByRole("button", { name: "Rotate key" })).toBeNull();
    rerender(
      <RoleControl role="developer" permission="owner">
        <button>Rotate key</button>
      </RoleControl>,
    );
    expect(screen.queryByRole("button", { name: "Rotate key" })).toBeNull();
  });
  it("shows developer operations to developers", () => {
    render(
      <RoleControl role="developer" permission="developer">
        <button>Run evaluation</button>
      </RoleControl>,
    );
    expect(screen.getByRole("button", { name: "Run evaluation" })).toBeVisible();
  });
});
