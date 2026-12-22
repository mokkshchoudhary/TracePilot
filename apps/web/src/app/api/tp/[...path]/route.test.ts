import { describe, expect, it } from "vitest";
import { isAllowedApiPath, proxyHeaders } from "./route";

describe("proxy header filtering", () => {
  it("forwards session and approved headers, never browser authorization", () => {
    const request = new Request("http://localhost:3010/api/tp/v1/traces", {
      headers: {
        Cookie: "tp_session=abc; tp_csrf=xyz",
        Authorization: "Bearer leaked",
        "X-CSRF-Token": "xyz",
        "Content-Type": "application/json",
      },
    });
    const headers = proxyHeaders(request, "project-id");
    expect(headers.get("authorization")).toBeNull();
    expect(headers.get("cookie")).toContain("tp_session=abc");
    expect(headers.get("x-tracepilot-project")).toBe("project-id");
    expect(headers.get("origin")).toBe("http://localhost:3010");
  });
  it("forwards the browser origin instead of the server bind address", () => {
    const request = new Request("http://localhost:3010/api/tp/v1/projects", {
      method: "POST",
      headers: { Origin: "http://127.0.0.1:3010", Host: "127.0.0.1:3010" },
    });
    expect(proxyHeaders(request).get("origin")).toBe("http://127.0.0.1:3010");
  });
  it("accepts only versioned API paths", () => {
    expect(isAllowedApiPath(["v1", "traces"])).toBe(true);
    expect(isAllowedApiPath(["api", "project"])).toBe(false);
    expect(isAllowedApiPath(["v1", "..", "auth"])).toBe(false);
  });
});
