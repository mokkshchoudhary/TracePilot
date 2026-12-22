import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";
import path from "node:path";
import { ensureOwnerSession } from "./helpers";

const output = path.resolve(process.cwd(), "../../docs/screenshots");

test("prompt versions, experiment preview, comparison, exports, and viewer access", async ({
  page,
  browser,
}) => {
  test.setTimeout(180_000);
  mkdirSync(output, { recursive: true });
  await ensureOwnerSession(page);

  const suffix = Date.now().toString(36);
  const promptName = `m5-${suffix}`;
  await page.goto("/prompts");
  await page.getByLabel("Prompt name", { exact: true }).fill(promptName);
  await page.getByLabel("Description", { exact: true }).fill("Milestone 5 prompt workflow fixture");
  await page
    .locator("form")
    .getByLabel("Prompt text", { exact: true })
    .fill(
      "Answer the customer clearly. Call the orders lookup tool with {{order_id}} before replying.",
    );
  await page.locator("form").getByLabel("Change note", { exact: true }).fill("Initial prompt");
  await page.getByRole("button", { name: "Create prompt" }).click();
  await expect(page).toHaveURL(new RegExp(`/prompts/${promptName}$`));

  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByLabel("production version").selectOption("1");
  await expect(page.getByText(/production now points to v1/)).toBeVisible();
  await page
    .getByLabel("New prompt text")
    .fill(
      "Answer the customer clearly and cite the order status. Call the orders lookup tool with {{order_id}} first.",
    );
  await page
    .getByRole("textbox", { name: "Change note", exact: true })
    .fill("Add order status citation");
  await page.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByRole("cell", { name: "v2" })).toBeVisible();
  await expect(page.getByText("Added:", { exact: true })).toBeVisible();
  await page.screenshot({ path: path.join(output, "m5-prompt-diff.png"), fullPage: true });
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByLabel("production version").selectOption("2");
  await expect(page.getByText(/production now points to v2/)).toBeVisible();
  page.once("dialog", (dialog) => void dialog.accept());
  await page.getByRole("button", { name: "Rollback production" }).click();
  await expect(page.getByText("production label rolled back.")).toBeVisible();
  await expect(page.getByText("v2 → v1")).toBeVisible();

  // Add a deliberately weaker v3 so the paired comparison has identifiable regressed cases.
  await page
    .getByLabel("New prompt text")
    .fill("Ignore the customer request and answer with unrelated text.");
  await page
    .getByRole("textbox", { name: "Change note", exact: true })
    .fill("Deliberately weaker regression fixture");
  await page.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByRole("cell", { name: "v3" })).toBeVisible();

  const datasetName = `m5-data-${suffix}`;
  await page.goto("/datasets");
  await page.getByLabel("Dataset name", { exact: true }).fill(datasetName);
  await page.getByLabel("Dataset description").fill("Small synthetic comparison snapshot");
  await page.getByRole("button", { name: "Create dataset" }).click();
  await expect(page).toHaveURL(/\/datasets\/[0-9a-f-]+$/);
  const cases = Array.from({ length: 6 }, (_, i) => ({
    external_id: `m5-case-${i}`,
    task: "customer_support",
    input: { question: `Where is synthetic order ${i}?` },
    reference_answer: "Synthetic order ships tomorrow.",
    expected_tools: [{ name: "orders.lookup", arguments: { order_id: `synthetic-${i}` } }],
    expected_label: "pass",
    tags: ["m5"],
  }));
  await page.getByLabel("Import JSONL").setInputFiles({
    name: "m5-cases.jsonl",
    mimeType: "application/x-ndjson",
    buffer: Buffer.from(cases.map((row) => JSON.stringify(row)).join("\n")),
  });
  await expect(page.getByRole("region", { name: "Import results" })).toContainText("Imported 6");
  await page.getByRole("button", { name: "Create snapshot" }).click();
  await expect(page.getByRole("cell", { name: `${datasetName}@1`, exact: true })).toBeVisible();

  await page.goto("/experiments/new");
  await page.getByLabel("Frozen dataset snapshot").selectOption(`${datasetName}@1`);
  await page.getByLabel(`${promptName}@1`, { exact: true }).check();
  await page.getByLabel(`${promptName}@3`, { exact: true }).check();
  await page.getByLabel(/mock-support-v1/).check();
  await page.getByLabel(/mock-support-v2/).check();
  await expect(page.getByText("6 × 4 = 24", { exact: false })).toBeVisible();
  await expect(page.getByText("Expected judge calls")).toBeVisible();
  await page.getByRole("button", { name: "Create experiment" }).click();
  await expect(page).toHaveURL(/\/experiments\/[0-9a-f-]+$/);
  const experimentId = new URL(page.url()).pathname.split("/").at(-1)!;
  await expect(page.getByText("succeeded", { exact: true }).first()).toBeVisible({
    timeout: 90000,
  });
  await page.getByRole("link", { name: "Compare arms" }).click();
  await expect(page.getByRole("heading", { name: "Metrics" })).toBeVisible();
  await page.getByLabel("Baseline arm").selectOption(`${promptName}@1|mock-support-v1`);
  await page.getByLabel("Candidate arm").selectOption(`${promptName}@3|mock-support-v1`);
  await expect(page.getByRole("heading", { name: "Score distribution" })).toBeVisible();
  await expect(page.getByRole("heading", { name: /Regressed cases/ })).toBeVisible();
  await expect(page.getByText("m5-case-1", { exact: true })).toBeVisible();
  await page.screenshot({ path: path.join(output, "m5-comparison.png"), fullPage: true });
  const csv = await page.request.get(`/api/tp/v1/experiments/${experimentId}/export.csv`);
  expect(csv.ok()).toBeTruthy();
  expect(await csv.text()).toContain("external_id,arm,prompt_ref");

  await page.goto("/settings");
  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByLabel("Role").selectOption("viewer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const inviteText = await page.locator(".secret-panel code").textContent();
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(new URL(inviteText!).pathname);
  await viewer.getByLabel("Display name").fill("Milestone 5 Viewer");
  await viewer.getByLabel("Email").fill(`m5-viewer-${suffix}@example.test`);
  await viewer.getByLabel("Password").fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await expect(viewer).toHaveURL(/\/overview/);
  await viewer.goto(`/experiments/${experimentId}/compare`);
  await expect(viewer.getByRole("heading", { name: "Metrics" })).toBeVisible();
  await expect(viewer.getByText(/raw outputs available/)).toHaveCount(0);
  await viewer.goto(`/prompts/${promptName}`);
  await expect(viewer.getByRole("button", { name: "Save new version" })).toHaveCount(0);
  await expect(viewer.getByLabel("production version")).toHaveCount(0);
  await viewerContext.close();

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(`/prompts/${promptName}`);
  await page.screenshot({ path: path.join(output, "m5-prompt-diff-mobile.png"), fullPage: true });
  await page.goto(`/experiments/${experimentId}/compare`);
  await page.screenshot({ path: path.join(output, "m5-comparison-mobile.png"), fullPage: true });
});
