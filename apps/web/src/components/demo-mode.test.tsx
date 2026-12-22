import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { DemoBanner } from "./demo-banner";
import { AuthPanel } from "./auth-panel";
import { RoleControl } from "./role-control";

const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace, refresh: vi.fn() }) }));

describe("read-only demo entry and shell banner", () => {
  beforeEach(() => vi.clearAllMocks());
  afterEach(() => cleanup());

  it("shows the demo action when auth status enables demo mode", () => {
    // LoginPage passes status.demo_mode directly to this panel.
    render(<AuthPanel mode="login" demoMode />);
    expect(screen.getByRole("button", { name: "Explore the read-only demo" })).toBeVisible();
    expect(screen.queryByLabelText("Email")).toBeNull();
  });

  it("hides the demo action when auth status leaves private login active", () => {
    render(<AuthPanel mode="login" demoMode={false} />);
    expect(screen.queryByRole("button", { name: "Explore the read-only demo" })).toBeNull();
    expect(screen.getByRole("button", { name: "Sign in" })).toBeVisible();
  });

  it("renders the persistent demo banner only for demo sessions", () => {
    const { rerender } = render(<DemoBanner active />);
    expect(screen.getByRole("status")).toHaveTextContent("Read-only demo · synthetic data");
    rerender(<DemoBanner active={false} />);
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("hides mutation controls for the demo viewer role", () => {
    render(
      <RoleControl role="viewer" permission="developer">
        <button>Run evaluation</button>
      </RoleControl>,
    );
    expect(screen.queryByRole("button", { name: "Run evaluation" })).toBeNull();
  });

  it("uses the demo endpoint and lands on overview", async () => {
    const fetchMock = vi
      .spyOn(globalThis, "fetch")
      .mockResolvedValue(new Response("{}", { status: 200 }));
    render(<AuthPanel mode="login" demoMode />);
    fireEvent.click(screen.getByRole("button", { name: "Explore the read-only demo" }));
    await vi.waitFor(() => expect(replace).toHaveBeenCalledWith("/overview"));
    expect(fetchMock).toHaveBeenCalledWith("/api/tp/v1/auth/demo", { method: "POST" });
    fetchMock.mockRestore();
  });
});
