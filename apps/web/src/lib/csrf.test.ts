import { describe, expect, it } from "vitest";
import { csrfHeader } from "./csrf";

describe("csrfHeader", () => {
  it("reads and decodes the readable CSRF cookie", () => {
    expect(csrfHeader("other=1; tp_csrf=abc%2F123")).toEqual({ "X-CSRF-Token": "abc/123" });
  });
  it("returns no header when the cookie is absent", () =>
    expect(csrfHeader(undefined)).toEqual({}));
});
