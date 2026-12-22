import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { ensureOwnerSession } from "./helpers";

const api = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}`;
const screenshots = path.resolve(process.cwd(), "../../docs/screenshots");

test("project analytics, price management, filters and chart alternatives", async ({
  page,
  browser,
}) => {
  test.setTimeout(120_000);
  await ensureOwnerSession(page);
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Projects" }).click();
  const projectName = `Analytics ${Date.now()}`;
  await page.getByLabel("Project name", { exact: true }).fill(projectName);
  await page.getByRole("button", { name: "Create project" }).click();
  const projectRow = page.locator(".settings-row").filter({ hasText: projectName });
  const projectId = (await projectRow.locator("code").textContent())!;
  await page.request.post("/api/project", { form: { id: projectId } });
  // Keys are issued for the project chosen in the settings panel, not the header selection.
  await page.getByLabel("Settings project", { exact: true }).selectOption(projectId);
  await page.getByRole("tab", { name: "Project keys" }).click();
  await page.getByLabel("Key name", { exact: true }).fill("Analytics fixture");
  await page.getByLabel("traces:write", { exact: true }).check();
  await page.getByRole("button", { name: "Create key" }).click();
  const key = (await page.locator(".secret-panel code").textContent())!;
  const rootStart = new Date(Date.now() - 120_000);
  const rootEnd = (d: Date, ms: number) => new Date(d.getTime() + ms).toISOString();
  const writeTrace = async (
    suffix: number,
    environment: string,
    status: "ok" | "error",
    model: string,
    prompt: string,
    addPriceFields: boolean,
  ) => {
    const start = new Date(rootStart.getTime() + suffix * 1000);
    const spans = [
      {
        span_id: suffix.toString(16).padStart(16, "a"),
        parent_span_id: null,
        name: "support.request",
        kind: "internal",
        started_at: start.toISOString(),
        ended_at: rootEnd(start, 450 + suffix * 20),
        status,
      },
      {
        span_id: (suffix + 100).toString(16).padStart(16, "a"),
        parent_span_id: suffix.toString(16).padStart(16, "a"),
        name: "reply.generate",
        kind: "llm",
        started_at: rootEnd(start, 30),
        ended_at: rootEnd(start, 340),
        status,
        provider: "mock",
        model,
        prompt_version: prompt,
        input_tokens: 120,
        cached_input_tokens: 20,
        output_tokens: 28,
        ...(addPriceFields ? {} : {}),
      },
    ];
    const response = await page.request.post(`${api}/v1/traces`, {
      headers: { Authorization: `Bearer ${key}`, "X-TracePilot-Project": projectId },
      data: {
        trace_id: suffix.toString(16).padStart(32, "0"),
        environment,
        service: "support-api",
        spans,
      },
    });
    expect([200, 201]).toContain(response.status());
  };
  await writeTrace(1, "production", "ok", "mock-priced", "support-v2", true);
  await writeTrace(2, "production", "error", "mock-unpriced", "support-v2", false);
  await writeTrace(3, "staging", "ok", "mock-priced", "support-v1", true);

  await page.goto("/overview");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Requests" }).first()).toBeVisible();
  await expect(page.locator(".kpi-card").first()).toContainText("3");
  await expect(page.getByText("No evaluation scores yet")).toBeVisible();
  await expect(page.getByRole("img", { name: /Requests and errors line chart/ })).toBeVisible();
  await expect(page.getByText("View chart data table").first()).toBeVisible();
  await page.getByText("View chart data table").first().click();
  await page.getByRole("link", { name: "requests ↗" }).first().click();
  await expect(page).toHaveURL(/\/traces\?start_from=/);
  await expect(page).toHaveURL(/start_to=/);

  await page.goto("/models");
  await expect(page.getByRole("heading", { name: "Models" })).toBeVisible();
  const modelLink = page.getByRole("link", { name: "mock / mock-priced" });
  await expect(modelLink).toBeVisible();
  await modelLink.click();
  await expect(page).toHaveURL(/provider=mock/);
  await expect(page).toHaveURL(/model=mock-priced/);

  await page.goto("/costs?group_by=prompt_version");
  await expect(page.getByLabel("Group by", { exact: true })).toHaveValue("prompt_version");
  await expect(page.getByText("Partial / unknown").first()).toBeVisible();
  await expect(page.getByText("Unknown cost").first()).toBeVisible();
  // No group has a known price yet, so only the data table (no chart) is expected here.
  await expect(page.locator(".table-card table").first()).toBeVisible();

  await page.goto("/settings");
  await page.getByRole("tab", { name: "Pricing" }).click();
  await expect(page.getByText("Fictional demo price", { exact: false }).first()).toBeVisible();
  await page.getByLabel("Provider", { exact: true }).fill("mock");
  await page.getByLabel("Model", { exact: true }).fill("mock-priced");
  await page.getByLabel("Currency", { exact: true }).fill("USD");
  await page.getByLabel("Input / million", { exact: true }).fill("1");
  await page.getByLabel("Cached input / million", { exact: true }).fill("0.5");
  await page.getByLabel("Output / million", { exact: true }).fill("2");
  await page
    .getByLabel("Effective from UTC", { exact: true })
    .fill(new Date(Date.now() - 86_400_000).toISOString().slice(0, 16));
  await page.getByRole("button", { name: "Add organisation price" }).click();
  await expect(page.locator(".pricing-list")).toContainText("mock-priced");
  // The form resets after a successful save; enter the overlapping interval in full.
  await page.getByLabel("Provider", { exact: true }).fill("mock");
  await page.getByLabel("Model", { exact: true }).fill("mock-priced");
  await page.getByLabel("Currency", { exact: true }).fill("USD");
  await page
    .getByLabel("Effective from UTC", { exact: true })
    .fill(new Date(Date.now() - 86_400_000).toISOString().slice(0, 16));
  await page.getByLabel("Input / million", { exact: true }).fill("3");
  await page.getByLabel("Cached input / million", { exact: true }).fill("1");
  await page.getByLabel("Output / million", { exact: true }).fill("4");
  await page.getByRole("button", { name: "Add organisation price" }).click();
  await expect(page.getByRole("alert").filter({ hasText: "overlaps" })).toBeVisible();

  const inviteTab = page.getByRole("tab", { name: "Invitations" });
  await inviteTab.click();
  await page.getByLabel("Role").selectOption("viewer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const inviteUrl = (await page.locator(".secret-panel code").textContent())!;
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(new URL(inviteUrl).pathname);
  await viewer.getByLabel("Display name", { exact: true }).fill("Analytics Viewer");
  await viewer.getByLabel("Email", { exact: true }).fill(`viewer-${Date.now()}@example.test`);
  await viewer.getByLabel("Password", { exact: true }).fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await expect(viewer).toHaveURL(/\/overview/);
  await viewer.goto("/settings");
  await viewer.getByRole("tab", { name: "Pricing" }).click();
  await expect(viewer.getByRole("button", { name: "Add organisation price" })).toHaveCount(0);
  await viewerContext.close();

  await page.goto("/overview?environment=production");
  await expect(page.locator(".kpi-card").first()).toContainText("2");
  await page.goto("/overview?environment=empty");
  await expect(page.getByText("No traffic in this range")).toBeVisible();
  await expect(page.locator(".kpi-card").first()).toContainText("0");
  await expect(page.locator(".kpi-card").nth(2)).toContainText("—");

  mkdirSync(screenshots, { recursive: true });
  await page.goto("/overview");
  // Capture real data, not the loading skeleton.
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await expect(page.locator(".kpi-card").first()).toBeVisible();
  await expect(page.getByRole("img", { name: /Requests and errors line chart/ })).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.screenshot({
    path: path.join(screenshots, "m3-overview-desktop.png"),
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(screenshots, "m3-overview-mobile.png"), fullPage: true });
  await page.goto("/costs?group_by=prompt_version");
  await expect(page.locator(".table-card table").first()).toBeVisible();
  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.screenshot({ path: path.join(screenshots, "m3-costs-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(screenshots, "m3-costs-mobile.png"), fullPage: true });
});
