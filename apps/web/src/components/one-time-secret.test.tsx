import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { OneTimeSecret } from "./one-time-secret";

describe("OneTimeSecret", () => {
  it("displays the one-time value with a copy control", () => {
    render(<OneTimeSecret label="API key" value="tp_example_secret" />);
    expect(screen.getByText("tp_example_secret")).toBeVisible();
    expect(screen.getByRole("button", { name: "Copy api key" })).toBeVisible();
  });
});
