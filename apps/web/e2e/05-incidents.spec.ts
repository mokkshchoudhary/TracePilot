import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { ensureOwnerSession } from "./helpers";

const output = path.resolve(process.cwd(), "../../docs/screenshots");
const apiBase = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}`;

test("alert evaluation opens, acknowledges and recovers one incident with notifications", async ({
  page,
  browser,
}) => {
  test.setTimeout(240_000);
  mkdirSync(output, { recursive: true });
  await ensureOwnerSession(page);

  const suffix = Date.now().toString(36);
  const projectName = `M6 incident ${suffix}`;
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Projects" }).click();
  await page.getByLabel("Project name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Create project" }).click();
  const projectRow = page.locator(".settings-row").filter({ hasText: projectName });
  await expect(projectRow).toBeVisible();
  const projectId = (await projectRow.locator("code").textContent())!;
  await page.request.post("/api/project", { form: { id: projectId } });
  await page
    .getByRole("combobox", { name: "Settings project", exact: true })
    .selectOption(projectId);
  await page.getByRole("tab", { name: "Project keys" }).click();
  await page.getByLabel("Key name").fill(`M6 writer ${suffix}`);
  await page.getByLabel("traces:write").check();
  await page.getByRole("button", { name: "Create key" }).click();
  const key = (await page.locator(".secret-panel code").textContent())!;

  const ruleName = `m6-error-${suffix}`;
  await page.goto("/alerts");
  await page.getByRole("button", { name: "Create alert rule" }).click();
  await page.getByLabel("Name", { exact: true }).fill(ruleName);
  await page.getByRole("combobox", { name: "Metric", exact: true }).selectOption("error_rate");
  await page.getByRole("combobox", { name: "Comparator", exact: true }).selectOption("gt");
  await page.getByLabel("Threshold", { exact: true }).fill("10");
  await page.getByLabel("Window (minutes)").fill("5");
  await page.getByLabel("Minimum samples").fill("1");
  await page.getByRole("textbox", { name: "Environment", exact: true }).fill(`m6-${suffix}`);
  await page.getByRole("button", { name: "Create alert rule" }).last().click();
  await expect(page.getByRole("link", { name: ruleName, exact: true })).toBeVisible();

  const sendTrace = async (index: number, status: "ok" | "error") => {
    const now = new Date();
    const start = now.toISOString();
    const end = new Date(now.getTime() + 10).toISOString();
    const id = index.toString(16).padStart(32, "0");
    const response = await page.request.post(`${apiBase}/v1/traces`, {
      headers: {
        Authorization: `Bearer ${key}`,
        "X-TracePilot-Project": projectId,
        "Content-Type": "application/json",
      },
      data: {
        trace_id: id,
        environment: `m6-${suffix}`,
        spans: [
          {
            span_id: index.toString(16).padStart(16, "a"),
            parent_span_id: null,
            name: "incident.synthetic",
            kind: "internal",
            started_at: start,
            ended_at: end,
            status,
            ...(status === "error" ? { error_type: "SyntheticFailure" } : {}),
          },
        ],
      },
    });
    expect([200, 201]).toContain(response.status());
  };
  await sendTrace(11, "error");
  execFileSync(process.execPath, [path.join(process.cwd(), "e2e/evaluate-once.mjs")], {
    cwd: path.resolve(process.cwd(), "../.."),
    timeout: 90_000,
    env: process.env,
  });
  await page.goto("/incidents?status=open");
  const activeRow = page.getByRole("row").filter({ hasText: ruleName });
  await expect(activeRow).toHaveCount(1);
  await page.getByRole("button", { name: /Notifications/ }).click();
  await expect(page.locator(".notification-count")).toHaveText("1");
  const incidentHref = await activeRow.getByRole("link", { name: ruleName }).getAttribute("href");
  expect(incidentHref).toMatch(/^\/incidents\//);

  await page.goto("/settings");
  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByRole("combobox", { name: "Role", exact: true }).selectOption("viewer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const invite = (await page.locator(".secret-panel code").textContent())!;
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(new URL(invite).pathname);
  await viewer.getByLabel("Display name").fill("M6 Incident Viewer");
  await viewer.getByLabel("Email").fill(`m6-viewer-${suffix}@example.test`);
  await viewer.getByLabel("Password").fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await viewer.request.post("/api/project", { form: { id: projectId } });
  await viewer.goto(incidentHref!);
  await expect(viewer.getByRole("button", { name: "Acknowledge" })).toHaveCount(0);
  await expect(viewer.getByRole("button", { name: "Resolve" })).toHaveCount(0);

  await page.goto(incidentHref!);
  await page.getByRole("button", { name: "Acknowledge" }).click();
  await expect(page.getByText("acknowledged", { exact: true })).toBeVisible();

  // The same unique environment now contains one failed and nine healthy requests, which is below 10%.
  for (let i = 12; i < 21; i++) await sendTrace(i, "ok");
  execFileSync(process.execPath, [path.join(process.cwd(), "e2e/evaluate-once.mjs")], {
    cwd: path.resolve(process.cwd(), "../.."),
    timeout: 90_000,
    env: process.env,
  });
  await page.goto("/incidents?status=resolved");
  const resolvedRow = page.getByRole("row").filter({ hasText: ruleName });
  await expect(resolvedRow).toHaveCount(1);
  await expect(resolvedRow).toContainText("resolved");
  await page.screenshot({ path: path.join(output, "m6-incidents-desktop.png"), fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "m6-incidents-mobile.png"), fullPage: true });

  await viewerContext.close();
});
