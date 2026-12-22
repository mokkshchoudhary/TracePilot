import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";

const output = path.resolve(process.cwd(), "../../docs/screenshots");
const owner = {
  email: "owner@example.test",
  display_name: "TracePilot Owner",
  password: "LocalOwnerPassword2026!",
  organization_name: "Owner Org",
};
const apiBase = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}`;

test("first run, session identity, project keys, invite and session-backed explorer", async ({
  page,
  browser,
}) => {
  const scriptBodies: string[] = [];
  page.on("response", async (response) => {
    if (
      response.url().includes("/_next/static/") &&
      response.request().resourceType() === "script"
    ) {
      try {
        scriptBodies.push(await response.text());
      } catch {
        // A navigation can cancel a bundle response after the browser has already received it.
      }
    }
  });
  await page.goto("/");
  await expect(page).toHaveURL(/\/setup/);
  await page.getByLabel("Display name").fill(owner.display_name);
  await page.getByLabel("Email").fill(owner.email);
  await page.getByLabel("Password").fill(owner.password);
  await page.getByLabel("Organisation name").fill(owner.organization_name);
  await page.getByRole("button", { name: "Create workspace" }).click();
  await expect(page).toHaveURL(/\/traces/);
  expect(await page.evaluate(() => document.cookie)).not.toContain("tp_session");

  await page.getByRole("link", { name: "Settings" }).click();
  await page.getByRole("tab", { name: "Projects" }).click();
  await page.getByLabel("Project name").fill("Owner project");
  await page.getByRole("button", { name: "Create project" }).click();
  await expect(page.locator(".settings-row").filter({ hasText: "Owner project" })).toBeVisible();
  const projectId = await page
    .locator(".settings-row")
    .filter({ hasText: "Owner project" })
    .locator("code")
    .textContent();
  expect(projectId).toBeTruthy();
  await page.request.post("/api/project", { form: { id: projectId! } });

  await page.getByRole("tab", { name: "Project keys" }).click();
  await page.getByLabel("Key name").fill("E2E client");
  await page.getByLabel("traces:read").check();
  await page.getByLabel("traces:write").check();
  await page.getByRole("button", { name: "Create key" }).click();
  const secret = page.locator(".secret-panel code");
  await expect(secret).toContainText("tp_");
  const secretText = await secret.textContent();
  const writeTrace = async (id: string, status: "ok" | "error") => {
    const response = await fetch(`${apiBase}/v1/traces`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${secretText}`,
        "X-TracePilot-Project": projectId!,
        "Content-Type": "application/json",
      },
      body: JSON.stringify({
        trace_id: id.padStart(32, "0"),
        environment: "staging",
        spans: [
          {
            span_id: id.padStart(16, "a"),
            parent_span_id: null,
            name: "support.request",
            kind: "internal",
            started_at: "2026-01-01T12:00:00.000Z",
            ended_at: "2026-01-01T12:00:00.450Z",
            status,
            ...(status === "error" ? { error_type: "TimeoutError" } : {}),
          },
        ],
      }),
    });
    expect([200, 201]).toContain(response.status);
  };
  await writeTrace("f", "ok");
  await page.reload();
  await expect(page.locator(".secret-panel")).toHaveCount(0);
  await expect(page.locator("body")).not.toContainText(secretText!);
  const ownerHtml = await page.content();
  expect(ownerHtml).not.toContain(secretText!);
  for (const script of scriptBodies) expect(script).not.toContain(secretText!);

  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByLabel("Role").selectOption("viewer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const invite = page.locator(".secret-panel code");
  await expect(invite).toContainText("/invite/");
  const inviteUrl = (await invite.textContent())!;
  const token = new URL(inviteUrl).pathname.split("/").at(-1)!;

  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(`/invite/${token}`);
  await viewer.getByLabel("Display name").fill("Read Only Viewer");
  await viewer.getByLabel("Email").fill("viewer@example.test");
  await viewer.getByLabel("Password").fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await expect(viewer).toHaveURL(/\/traces/);
  await expect(viewer.locator("tbody a.trace-link").first()).toBeVisible();
  await viewer.goto("/settings");
  await viewer.getByRole("tab", { name: "Projects" }).click();
  await expect(viewer.getByRole("button", { name: "Create project" })).toHaveCount(0);
  const mutation = await viewer.evaluate(async () => {
    const orgs = (await (await fetch("/api/tp/v1/organizations")).json()) as { id: string }[];
    const csrf =
      document.cookie
        .split(";")
        .map((part) => part.trim())
        .find((part) => part.startsWith("tp_csrf="))
        ?.slice(8) ?? "";
    const response = await fetch("/api/tp/v1/projects", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
      body: JSON.stringify({
        organization_id: orgs[0]?.id,
        name: "forbidden",
      }),
    });
    return response.status;
  });
  expect(mutation).toBe(403);
  await viewerContext.close();

  await page.getByRole("tab", { name: "Members" }).click();
  await page.getByLabel("Role for viewer@example.test").selectOption("developer");
  await expect(page.getByLabel("Role for viewer@example.test")).toHaveValue("developer");
  await page.getByLabel(`Role for ${owner.email}`).selectOption("viewer");
  await expect(
    page.getByRole("alert").filter({ hasText: "last organization owner" }),
  ).toBeVisible();

  // Use the separately issued scoped write key for synthetic test data.
  await page.goto("/traces");
  await expect(page.getByRole("heading", { name: "Traces" })).toBeVisible();
  for (let i = 1; i <= 6; i++) await writeTrace(String(i), i % 2 ? "error" : "ok");
  await page.goto("/traces?status=error&limit=100");
  const rows = page.locator("tbody tr");
  await expect(rows.first()).toBeVisible();
  for (const row of await rows.all())
    await expect(row.getByText("error", { exact: true })).toBeVisible();
  await rows.first().locator("a.trace-link").click();
  await expect(page.getByRole("heading", { name: "Span timeline" })).toBeVisible();
  await page.getByRole("button", { name: "support.request" }).click();
  const deepLink = page.url();
  await page.reload();
  await expect(page).toHaveURL(deepLink);
  await page.getByRole("link", { name: "Table view" }).click();
  await expect(page.getByRole("columnheader", { name: "DEPTH" })).toBeVisible();

  await page.goto("/traces?environment=staging&limit=2");
  const visited: string[] = [];
  for (let index = 0; index < 3; index++) {
    const traceLinks = page.locator("tbody a.trace-link");
    await expect(traceLinks.first()).toBeVisible();
    visited.push(
      ...(await traceLinks.evaluateAll((nodes) =>
        nodes.map((node) => (node as HTMLAnchorElement).title),
      )),
    );
    if (index < 2) {
      const previousFirst = await traceLinks.first().getAttribute("title");
      await page.getByRole("link", { name: /Next page/ }).click();
      await expect(page).toHaveURL(/cursor=/);
      await expect(traceLinks.first()).not.toHaveAttribute("title", previousFirst!);
    }
  }
  expect(visited).toHaveLength(6);
  expect(new Set(visited).size).toBe(6);

  await page.goto("/settings");
  await page.getByLabel("New organisation").fill("Isolated Org");
  await page.getByRole("button", { name: "Create organisation" }).click();
  await page
    .getByLabel("Organisation", { exact: true })
    .selectOption({ label: "Isolated Org · owner" });
  await page.getByRole("tab", { name: "Projects" }).click();
  await page.getByLabel("Project name").fill("Isolated project");
  await page.getByRole("button", { name: "Create project" }).click();
  const isolatedId = await page
    .locator(".settings-row")
    .filter({ hasText: "Isolated project" })
    .locator("code")
    .textContent();
  await page.locator("#project-select").selectOption(isolatedId!);
  await expect(page).toHaveURL(/\/traces$/);
  await page.goto(deepLink);
  await expect(page.getByRole("heading", { name: "Trace not found" })).toBeVisible();

  mkdirSync(output, { recursive: true });
  await page.goto("/settings");
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: path.join(output, "m3-settings-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "m3-settings-mobile.png"), fullPage: true });
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.screenshot({ path: path.join(output, "m3-login-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "m3-login-mobile.png"), fullPage: true });
  await page.getByLabel("Email").fill(owner.email);
  await page.getByLabel("Password").fill(owner.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/traces/);
  expect(await page.evaluate(() => document.cookie)).not.toContain("tp_session");
});
