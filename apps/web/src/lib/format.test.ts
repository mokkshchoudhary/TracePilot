import { describe, it, expect } from "vitest";
import { duration, shortId, tokens, utc, queryString } from "./format";
describe("display formatting", () => {
  it("keeps durations in milliseconds with one decimal and separators", () =>
    expect(duration(1234.56)).toBe("1,234.6 ms"));
  it("formats UTC timestamps with milliseconds", () =>
    expect(utc("2026-01-02T03:04:05.006Z")).toBe("2026-01-02 03:04:05.006 UTC"));
  it("shows unknown token counts and abbreviated ids", () => {
    expect(tokens(null)).toBe("Unknown");
    expect(shortId("1234567890abcdef1234567890abcdef")).toBe("12345678…abcdef");
  });
});
describe("URL filter serialization", () => {
  it("preserves active filters and omits cursor when requested", () =>
    expect(queryString({ q: "Timeout", status: "error", cursor: "abc" }, ["cursor"])).toBe(
      "q=Timeout&status=error",
    ));
});
