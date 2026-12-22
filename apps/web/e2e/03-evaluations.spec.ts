import { expect, test } from "@playwright/test";
import { ensureOwnerSession } from "./helpers";
import { mkdirSync } from "node:fs";
import path from "node:path";

const output = path.resolve(process.cwd(), "../../docs/screenshots");
test("datasets, worker backed evaluation, human review, trace cases, and viewer permissions", async ({
  page,
  browser,
}) => {
  test.setTimeout(240_000);
  mkdirSync(output, { recursive: true });
  await ensureOwnerSession(page);
  await page.goto("/datasets");
  await page.getByLabel("Dataset name", { exact: true }).fill(`m4-${Date.now()}`);
  await page.getByLabel("Dataset description").fill("Milestone 4 browser acceptance fixture");
  await page.getByRole("button", { name: "Create dataset" }).click();
  await expect(page).toHaveURL(/\/datasets\/[0-9a-f-]+/);
  const datasetUrl = new URL(page.url());
  const datasetId = datasetUrl.pathname.split("/").at(-1)!;
  const valid = Array.from({ length: 80 }, (_, i) => ({
    external_id: `m4-case-${String(i).padStart(3, "0")}`,
    task: "customer_support",
    input: { question: `Where is synthetic order ${i}?` },
    reference_answer: "Synthetic order ships soon.",
    tags: [i % 2 ? "odd" : "even", "m4"],
    expected_label: i === 0 ? "fail" : "pass",
  }));
  const jsonl = [
    ...valid.map((item) => JSON.stringify(item)),
    JSON.stringify({ external_id: "bad-row", task: "customer_support", input: [] }),
  ].join("\n");
  await page.getByLabel("Import JSONL").setInputFiles({
    name: "cases.jsonl",
    mimeType: "application/x-ndjson",
    buffer: Buffer.from(jsonl),
  });
  await expect(page.getByRole("region", { name: "Import results" })).toContainText("Imported 80");
  await expect(page.getByText(/Line 81:/)).toBeVisible();
  await page.getByRole("button", { name: "Create snapshot" }).click();
  await expect(page.getByRole("heading", { name: "Snapshots" })).toBeVisible();
  await expect(page.locator("tbody").getByText("@1")).toBeVisible();
  await page.screenshot({ path: path.join(output, "m4-datasets.png"), fullPage: true });
  await page.getByRole("link", { name: "Evaluate" }).first().click();
  await expect(page.getByRole("heading", { name: "New evaluation run" })).toBeVisible();
  await expect(page.locator(".choice-card input[type=checkbox]:checked")).toHaveCount(3);
  await page.locator(".choice-list").nth(1).locator("input[type=checkbox]").first().check();
  await page.getByLabel("Run name").fill("M4 worker smoke run");
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/evaluations\/[0-9a-f-]+$/);
  const runId = new URL(page.url()).pathname.split("/").at(-1)!;
  await expect(page.getByText("succeeded", { exact: true }).first()).toBeVisible({
    timeout: 90000,
  });
  await expect(page.getByRole("heading", { name: "Evaluator aggregates" })).toBeVisible();
  await expect(page.getByText(/scored \d+, skipped \d+/).first()).toBeVisible();
  await page.screenshot({ path: path.join(output, "m4-run-details.png"), fullPage: true });
  await page.getByRole("combobox", { name: "Case outcome" }).selectOption("failed");
  await page.getByLabel("Evaluator").fill("keyword");
  const failedCase = page.getByText("m4-case-000", { exact: true }).first();
  await expect(failedCase).toBeVisible();
  await failedCase.click();
  await page.getByRole("button", { name: "Load case details" }).click();
  await expect(page.getByRole("heading", { name: "Candidate output" })).toBeVisible();
  // Close the drawer; it covers the run controls.
  await page
    .getByRole("complementary", { name: /^Case / })
    .getByRole("button", { name: "Close" })
    .click();
  await page.getByRole("button", { name: "Retry failed" }).click();

  // A second queued run is cancelled while the 80 case tasks are being drained.
  const snapshotResponse = await page.request.get(
    `/api/tp/v1/datasets/${datasetId}/snapshots?limit=10`,
  );
  const snapshotId = (await snapshotResponse.json()).items[0].id as string;
  await page.goto(`/evaluations/new?snapshot=${encodeURIComponent(snapshotId)}`);
  await page.getByLabel("Run name").fill("M4 cancel run");
  await page.getByRole("button", { name: "Start run" }).click();
  await expect(page).toHaveURL(/\/evaluations\/[0-9a-f-]+$/);
  const cancelButton = page.getByRole("button", { name: "Cancel run" });
  await expect(cancelButton).toBeVisible();
  await cancelButton.click();
  await expect(page.getByText("cancelled", { exact: true }).first()).toBeVisible({
    timeout: 20000,
  });

  await page.goto(`/evaluations/${runId}/review`);
  await expect(page.getByRole("heading", { name: "Human review" })).toBeVisible();
  await page.screenshot({ path: path.join(output, "m4-review.png"), fullPage: true });
  const reviewCase = page.getByLabel("Review case");
  await expect(reviewCase).toBeVisible();
  await page.getByLabel("Review note").fill("Checked against the synthetic reference fixture.");
  await page.getByRole("button", { name: "Submit human label" }).click();
  await expect(page.getByRole("status")).toContainText("Human review label saved");
  await expect(page.getByText(/Human labels exist, but paired reviews/)).toBeVisible();

  // Invite a second reviewer so agreement is based on a pair of independent labels.
  await page.goto("/settings");
  await page.getByRole("tab", { name: "Invitations" }).click();
  await page.getByLabel("Role").selectOption("developer");
  await page.getByRole("button", { name: "Create invite link" }).click();
  const inviteText = await page.locator(".secret-panel code").textContent();
  const invitePath = new URL(inviteText!).pathname;
  const viewerContext = await browser.newContext();
  const viewer = await viewerContext.newPage();
  await viewer.goto(invitePath);
  await viewer.getByLabel("Display name").fill("Review Viewer");
  await viewer.getByLabel("Email").fill(`m4-viewer-${Date.now()}@example.test`);
  await viewer.getByLabel("Password").fill("LocalViewerPassword2026!");
  await viewer.getByRole("button", { name: "Create account and accept" }).click();
  await expect(viewer).toHaveURL(/\/overview/);
  await viewer.goto(`/evaluations/${runId}/review`);
  await expect(viewer.getByLabel("Review case")).toBeVisible();
  await viewer.getByLabel("Review note").fill("Independent reviewer check.");
  await viewer.getByRole("button", { name: "Submit human label" }).click();
  await expect(viewer.getByRole("heading", { name: "Agreement" })).toBeVisible();
  await expect(viewer.locator("tbody tr").first()).toContainText("1");
  const viewerMe = await viewer.request.get("/api/tp/v1/auth/me");
  const viewerUserId = (await viewerMe.json()).id as string;
  const ownerMeResponse = await page.request.get("/api/tp/v1/auth/me");
  const ownerMemberships = (await ownerMeResponse.json()).memberships as {
    organization_id: string;
  }[];
  const csrf = await page.evaluate(
    () =>
      document.cookie
        .split(";")
        .map((item) => item.trim())
        .find((item) => item.startsWith("tp_csrf="))
        ?.slice("tp_csrf=".length) ?? "",
  );
  const demotion = await page.request.patch(
    `/api/tp/v1/organizations/${ownerMemberships[0].organization_id}/members/${viewerUserId}`,
    { headers: { "X-CSRF-Token": csrf }, data: { role: "viewer" } },
  );
  expect(demotion.ok()).toBeTruthy();
  await viewer.goto("/evaluations/new");
  await expect(viewer.getByRole("button", { name: "Start run" })).toBeDisabled();
  await viewerContext.close();

  await page.goto("/settings");
  await page.getByRole("tab", { name: "Project keys" }).click();
  await page.getByLabel("Key name").fill("M4 trace source");
  await page.getByLabel("traces:write").check();
  await page.getByRole("button", { name: "Create key" }).click();
  const traceKey = (await page.locator(".secret-panel code").textContent())!;
  const traceId = Date.now().toString(16).padStart(32, "0");
  const now = new Date().toISOString();
  const traceResponse = await page.request.post(
    `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}/v1/traces`,
    {
      headers: { Authorization: `Bearer ${traceKey}`, "Content-Type": "application/json" },
      data: {
        trace_id: traceId,
        environment: "e2e",
        spans: [
          {
            span_id: "aaaaaaaaaaaaaaaa",
            parent_span_id: null,
            name: "support.request",
            kind: "internal",
            started_at: now,
            ended_at: now,
            status: "error",
            error_type: "TimeoutError",
          },
        ],
      },
    },
  );
  expect([200, 201]).toContain(traceResponse.status());
  await page.goto(`/traces/${traceId}`);
  await page.getByRole("link", { name: "Create test case" }).click();
  await expect(page.getByRole("heading", { name: "Create test case" })).toBeVisible();
  const submitCase = page.getByRole("button", { name: "Create case" });
  await expect(submitCase).toBeDisabled();
  await page.getByLabel("Sanitised synthetic input").fill('{"question":"Synthetic order status?"}');
  await expect(submitCase).toBeEnabled();
  await page.getByLabel("Target dataset").selectOption(datasetId);
  await submitCase.click();
  await expect(page).toHaveURL(new RegExp(`/datasets/${datasetId}$`));

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/datasets");
  await page.screenshot({ path: path.join(output, "m4-datasets-mobile.png"), fullPage: true });
  await page.goto(`/evaluations/${runId}`);
  await page.screenshot({ path: path.join(output, "m4-run-details-mobile.png"), fullPage: true });
  await page.goto(`/evaluations/${runId}/review`);
  await page.screenshot({ path: path.join(output, "m4-review-mobile.png"), fullPage: true });
});
