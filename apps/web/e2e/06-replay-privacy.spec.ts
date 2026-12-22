import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { csrfHeaders, ensureOwnerSession } from "./helpers";

const output = path.resolve(process.cwd(), "../../docs/screenshots");
const apiBase = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}`;

test("replay a synthetic case safely and manage snapshot privacy", async ({ page, browser }) => {
  test.setTimeout(240_000);
  mkdirSync(output, { recursive: true });
  await ensureOwnerSession(page);
  const suffix = Date.now().toString(36);

  await page.goto("/settings");
  await page.getByRole("tab", { name: "Projects" }).click();
  await page.getByLabel("Project name", { exact: true }).fill(`M6 replay ${suffix}`);
  await page.getByRole("button", { name: "Create project" }).click();
  const row = page.locator(".settings-row").filter({ hasText: `M6 replay ${suffix}` });
  await expect(row).toBeVisible();
  const projectId = (await row.locator("code").textContent())!;
  await page.request.post("/api/project", { form: { id: projectId } });
  await page
    .getByRole("combobox", { name: "Settings project", exact: true })
    .selectOption(projectId);
  await page.getByRole("tab", { name: "Project keys" }).click();
  await page.getByLabel("Key name").fill(`M6 replay writer ${suffix}`);
  await page.getByLabel("traces:write").check();
  await page.getByRole("button", { name: "Create key" }).click();
  const key = (await page.locator(".secret-panel code").textContent())!;

  const datasetResponse = await page.request.post("/api/tp/v1/datasets", {
    headers: await csrfHeaders(page),
    data: { name: `m6-replay-${suffix}`, description: "Synthetic replay fixture" },
  });
  expect(datasetResponse.ok()).toBeTruthy();
  const dataset = await datasetResponse.json();
  const caseResponse = await page.request.post(`/api/tp/v1/datasets/${dataset.id}/cases`, {
    headers: await csrfHeaders(page),
    data: {
      external_id: `m6-case-${suffix}`,
      task: "customer_support",
      input: { question: "Where is synthetic order ORD-2048?" },
      reference_answer: "Synthetic order ORD-2048 ships tomorrow.",
      expected_tools: [],
      expected_label: "pass",
      tags: ["m6-replay"],
    },
  });
  expect(caseResponse.ok()).toBeTruthy();
  const caseRecord = await caseResponse.json();

  const traceId = (Date.now() + 101).toString(16).padStart(32, "0");
  const now = Date.now();
  const traceResponse = await page.request.post(`${apiBase}/v1/traces`, {
    headers: { Authorization: `Bearer ${key}`, "X-TracePilot-Project": projectId },
    data: {
      trace_id: traceId,
      environment: "m6-replay",
      spans: [
        {
          span_id: "a".repeat(16),
          parent_span_id: null,
          name: "support.request",
          kind: "internal",
          started_at: new Date(now).toISOString(),
          ended_at: new Date(now + 80).toISOString(),
          status: "ok",
        },
        {
          span_id: "b".repeat(16),
          parent_span_id: "a".repeat(16),
          name: "reply.generate",
          kind: "llm",
          started_at: new Date(now + 5).toISOString(),
          ended_at: new Date(now + 70).toISOString(),
          status: "ok",
          model: "mock-small",
          input_tokens: 12,
          output_tokens: 8,
          prompt_version: "support-v1",
        },
      ],
    },
  });
  expect([200, 201]).toContain(traceResponse.status());

  await page.goto(`/traces/${traceId}`);
  await expect(page.getByRole("heading", { name: "Replay", exact: true })).toBeVisible();
  await page
    .getByRole("combobox", { name: "Dataset case", exact: true })
    .selectOption(caseRecord.id);
  await page.getByLabel("Candidate prompt version").fill("support-v2");
  await page.getByRole("button", { name: "Start replay" }).click();
  await expect(page.getByRole("heading", { name: "Recorded request" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "mock-medium" })).toBeVisible();
  await expect(page.getByText(/No real tools were executed/)).toBeVisible();
  await page.screenshot({ path: path.join(output, "m6-replay-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "m6-replay-mobile.png"), fullPage: true });

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.locator(".replay-links a").first().click();
  await expect(page.getByText(/This replay was created from/)).toBeVisible();
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Privacy" }).click();
  await expect(page.getByRole("heading", { name: "Privacy and retention" })).toBeVisible();
  await expect(page.getByLabel("Enable snapshot storage")).not.toBeChecked();
  await page.screenshot({ path: path.join(output, "m6-privacy-desktop.png"), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.screenshot({ path: path.join(output, "m6-privacy-mobile.png"), fullPage: true });

  await page.setViewportSize({ width: 1440, height: 1000 });
  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByRole("combobox", { name: "Role", exact: true }).selectOption("viewer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const invite = (await page.locator(".secret-panel code").textContent())!;
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(new URL(invite).pathname);
  await viewer.getByLabel("Display name").fill("M6 Replay Viewer");
  await viewer.getByLabel("Email").fill(`m6-replay-viewer-${suffix}@example.test`);
  await viewer.getByLabel("Password").fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await expect(viewer).toHaveURL(/\/overview/);
  await viewer.request.post("/api/project", { form: { id: projectId } });
  await viewer.goto(`/traces/${traceId}`);
  await expect(viewer.getByRole("button", { name: "Start replay" })).toHaveCount(0);
  await expect(viewer.getByText(/Replay is available to owners and developers/)).toBeVisible();
  await viewer.goto("/settings");
  await viewer.getByRole("tab", { name: "Privacy" }).click();
  await expect(viewer.getByText(/Privacy settings are read-only for your role/)).toBeVisible();
  await expect(viewer.getByRole("button", { name: "Save snapshot policy" })).toHaveCount(0);
  await viewerContext.close();
});
