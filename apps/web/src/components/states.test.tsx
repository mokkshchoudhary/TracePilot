import { render, screen } from "@testing-library/react";
import { describe, it, expect } from "vitest";
import { EmptyState, ApiErrorState } from "./states";
describe("trace state components", () => {
  it("gives the empty project commands that help populate it", () => {
    render(<EmptyState />);
    expect(screen.getByText(/No traces match/)).toBeInTheDocument();
    expect(screen.getByText(/tracepilot_api.seed/)).toBeInTheDocument();
    expect(screen.getByText(/support_demo.py/)).toBeInTheDocument();
  });
  it("shows an API error and retry link", () => {
    render(<ApiErrorState message="API is offline" />);
    expect(screen.getByText("API is offline")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Retry" })).toHaveAttribute("href", "/traces");
  });
});
