import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { IncompleteTraceBanner } from "@/components/incomplete-trace-banner";
describe("incomplete trace banner", () => {
  it("shows the finalisation reason only for incomplete traces", () => {
    const { rerender } = render(<IncompleteTraceBanner incomplete reason="grace_period_expired" />);
    expect(screen.getByRole("status", { name: "Incomplete trace" })).toHaveTextContent(
      "grace_period_expired",
    );
    rerender(<IncompleteTraceBanner incomplete={false} reason={null} />);
    expect(screen.queryByRole("status", { name: "Incomplete trace" })).toBeNull();
  });
});
