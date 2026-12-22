import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AggregateTable, CaseFromTrace, ImportSummary } from "./evaluation-workspace";

vi.mock("next/navigation", () => ({
  useParams: () => ({ id: "11111111111111111111111111111111" }),
  useRouter: () => ({ push: vi.fn() }),
}));

describe("evaluation workspace displays", () => {
  afterEach(() => vi.unstubAllGlobals());
  it("shows scored and skipped denominators and judge errors separately", () => {
    render(
      <AggregateTable
        items={[
          {
            kind: "judge",
            name: "groundedness",
            mean: 3.5,
            pass_rate: 0.5,
            scored: 2,
            skipped: 1,
            judge_errors: 3,
          },
        ]}
      />,
    );
    expect(screen.getByText("scored 2, skipped 1")).toBeInTheDocument();
    expect(screen.getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Simulated judge")).toBeInTheDocument();
  });
  it("renders JSONL import counts and line-numbered row errors", () => {
    render(
      <ImportSummary
        result={{
          imported: 2,
          skipped: 1,
          replaced: 0,
          row_errors: [{ line: 4, message: "Case is invalid." }],
        }}
      />,
    );
    expect(screen.getByText("Imported 2 · skipped 1 · replaced 0")).toBeInTheDocument();
    expect(screen.getByText("Line 4: Case is invalid.")).toBeInTheDocument();
  });
  it("requires a manually supplied sanitised input in the trace case form", async () => {
    const payloads: Record<string, unknown> = {
      "/api/tp/v1/auth/me": { memberships: [{ organization_id: "org", role: "developer" }] },
      "/api/tp/v1/project": { id: "project-1" },
      "/api/tp/v1/projects": [{ id: "project-1", organization_id: "org" }],
      "/api/tp/v1/datasets?limit=100": {
        items: [{ id: "dataset-1", name: "support", case_count: 0 }],
      },
      "/api/tp/v1/traces/11111111111111111111111111111111/case-template": {
        trace: { root_name: "support.request", status: "error" },
        case: { task: "customer_support" },
      },
    };
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async (input: RequestInfo | URL) =>
          new Response(JSON.stringify(payloads[String(input)] ?? {}), {
            status: 200,
            headers: { "content-type": "application/json" },
          }),
      ),
    );
    render(<CaseFromTrace />);
    await screen.findByDisplayValue("trace-111111111111");
    const submit = screen.getByRole("button", { name: "Create case" });
    expect(submit).toBeDisabled();
    fireEvent.change(screen.getByLabelText("Sanitised synthetic input"), {
      target: { value: '{"question":"sample"}' },
    });
    expect(submit).toBeEnabled();
  });
});
