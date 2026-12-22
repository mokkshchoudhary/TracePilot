import { expect, type Page } from "@playwright/test";

export async function ensureOwnerSession(page: Page) {
  // Ask the API directly; navigating first would race with the login redirect.
  const response = await page.request.get("/api/tp/v1/auth/status");
  const status = await response.json();
  if (status.setup_required) {
    await page.goto("/setup");
    await page.getByLabel("Display name", { exact: true }).fill("TracePilot Owner");
    await page.getByLabel("Email", { exact: true }).fill("owner@example.test");
    await page.getByLabel("Password", { exact: true }).fill("LocalOwnerPassword2026!");
    await page.getByLabel("Organisation name", { exact: true }).fill("Owner Org");
    await page.getByRole("button", { name: "Create workspace" }).click();
  } else if (!status.user) {
    await page.goto("/login");
    await page.getByLabel("Email", { exact: true }).fill("owner@example.test");
    await page.getByLabel("Password", { exact: true }).fill("LocalOwnerPassword2026!");
    await page.getByRole("button", { name: "Sign in" }).click();
  }
  await expect(page).toHaveURL(/\/overview|\/traces/);
}

// Session mutations through the proxy need the double-submit CSRF header, like the UI sends.
export async function csrfHeaders(page: Page): Promise<Record<string, string>> {
  const cookies = await page.context().cookies();
  const csrf = cookies.find((cookie) => cookie.name === "tp_csrf")?.value ?? "";
  return { "X-CSRF-Token": decodeURIComponent(csrf) };
}
