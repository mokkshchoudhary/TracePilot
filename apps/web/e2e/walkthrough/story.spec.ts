import { expect, test, type Page } from "@playwright/test";
import { ensureOwnerSession } from "../helpers";

const pause = (page: Page) => page.waitForTimeout(350);

async function optionalStep(
  page: Page,
  label: string,
  url: string,
  ready: () => ReturnType<typeof page.getByRole>,
) {
  await page.goto(url);
  try {
    await ready().waitFor({ state: "visible", timeout: 5000 });
    await pause(page);
    return true;
  } catch {
    test.info().annotations.push({
      type: "step skipped",
      description: `${label}: seeded data or page content was unavailable at ${url}`,
    });
    return false;
  }
}

test("record the synthetic inspect, evaluate, compare, and replay story", async ({ page }) => {
  test.setTimeout(240_000);
  await ensureOwnerSession(page);

  await optionalStep(page, "Overview", "/overview", () =>
    page.getByRole("heading", { name: /overview/i }).first(),
  );

  const tracesReady = await optionalStep(page, "Trace explorer", "/traces?status=error", () =>
    page.getByRole("heading", { name: "Traces", exact: true }),
  );
  let traceId: string | undefined;
  if (tracesReady) {
    const response = await page.request.get("/api/tp/v1/traces?status=error&limit=100");
    if (response.ok()) {
      const data = await response.json();
      const trace = (data.items ?? []).find(
        (item: { root_name?: string; trace_id?: string }) =>
          item.root_name === "support.request" && item.trace_id,
      );
      traceId = trace?.trace_id;
    }
  }

  if (traceId) {
    await page.goto(`/traces/${traceId}`);
    try {
      await page
        .getByRole("heading", { name: /support\.request/i })
        .first()
        .waitFor({
          state: "visible",
          timeout: 5000,
        });
      const failingSpan = page.getByRole("button", { name: /orders\.lookup/i }).first();
      await failingSpan.waitFor({ state: "visible", timeout: 5000 });
      await failingSpan.click();
      await expect(page.getByText("TimeoutError", { exact: true })).toBeVisible({ timeout: 5000 });
      await pause(page);

      const createCase = page.getByRole("link", { name: /create test case/i });
      await createCase.click();
      await expect(page.getByRole("heading", { name: /create test case/i })).toBeVisible({
        timeout: 5000,
      });
      await page
        .getByLabel("Sanitised synthetic input")
        .fill('{"question":"Where is synthetic order TP-2048?"}');
      const targetDataset = page.getByLabel("Target dataset");
      const seededOption = targetDataset
        .locator("option")
        .filter({ hasText: "support-smoke-v1" })
        .first();
      if (await seededOption.count()) {
        await targetDataset.selectOption({ label: (await seededOption.innerText()).trim() });
      }
      await pause(page);

      await page.goto("/datasets");
      const datasetHeading = page.getByRole("heading", { name: /datasets/i }).first();
      await datasetHeading.waitFor({ state: "visible", timeout: 5000 });
      const snapshotButton = page.getByRole("button", { name: "Create snapshot" }).first();
      if (await snapshotButton.count()) {
        await snapshotButton.click();
        await page.getByRole("heading", { name: "Snapshots" }).waitFor({
          state: "visible",
          timeout: 5000,
        });
      } else {
        test.info().annotations.push({
          type: "step skipped",
          description: "Dataset snapshot control was not present in the seeded dataset view",
        });
      }
      await pause(page);

      const evaluationsReady = await optionalStep(page, "Evaluations", "/evaluations", () =>
        page.getByRole("heading", { name: /evaluations/i }).first(),
      );
      if (evaluationsReady) {
        const runLink = page.getByRole("link", { name: /open|details|view run/i }).first();
        if (await runLink.count()) {
          await runLink.click();
          await page.getByRole("heading", { name: "Evaluator aggregates" }).waitFor({
            state: "visible",
            timeout: 5000,
          });
          await pause(page);
        } else {
          test.info().annotations.push({
            type: "step skipped",
            description: "No seeded evaluation run detail link was available",
          });
        }
      }
      const promptReady = await optionalStep(page, "Prompt version diff", "/prompts/support", () =>
        page.getByRole("heading", { name: "support", exact: true }),
      );
      if (promptReady) {
        const fromVersion = page.getByLabel("Diff from version");
        const toVersion = page.getByLabel("Diff to version");
        if ((await fromVersion.count()) && (await toVersion.count())) {
          await fromVersion.selectOption("1");
          await toVersion.selectOption("3");
          await page.getByRole("region", { name: "Prompt diff" }).waitFor({
            state: "visible",
            timeout: 5000,
          });
          await pause(page);
        } else {
          test.info().annotations.push({
            type: "step skipped",
            description: "At least two seeded support prompt versions were unavailable",
          });
        }
      }

      const experimentsReady = await optionalStep(
        page,
        "Experiment comparison",
        "/experiments",
        () => page.getByRole("heading", { name: /experiments/i }).first(),
      );
      if (experimentsReady) {
        const compare = page.getByRole("link", { name: /compare/i }).first();
        if (await compare.count()) {
          await compare.click();
          await page.getByRole("heading", { name: /metrics/i }).waitFor({
            state: "visible",
            timeout: 5000,
          });
          await page.getByRole("heading", { name: /regressed cases/i }).waitFor({
            state: "visible",
            timeout: 5000,
          });
          await pause(page);
        } else {
          test.info().annotations.push({
            type: "step skipped",
            description: "No seeded experiment comparison link was available",
          });
        }
      }

      await optionalStep(page, "Incidents", "/incidents", () =>
        page.getByRole("heading", { name: "Incidents", exact: true }),
      );

      await page.goto(`/traces/${traceId}`);
      const replay = page.getByRole("heading", { name: "Replay", exact: true });
      try {
        await replay.waitFor({ state: "visible", timeout: 5000 });
        const caseSelect = page.getByRole("combobox", { name: "Dataset case", exact: true });
        const candidate = page.getByLabel("Candidate prompt version");
        if ((await caseSelect.count()) && (await candidate.count())) {
          const firstCase = caseSelect.locator("option").nth(1);
          if (await firstCase.count()) {
            await caseSelect.selectOption({ index: 1 });
            await candidate.fill("support-v2");
            await page.getByRole("button", { name: "Start replay" }).click();
            await page.getByRole("heading", { name: "Recorded request" }).waitFor({
              state: "visible",
              timeout: 10_000,
            });
            await pause(page);
          } else {
            test.info().annotations.push({
              type: "step skipped",
              description: "No synthetic dataset case was available for replay",
            });
          }
        }
      } catch {
        test.info().annotations.push({
          type: "step skipped",
          description: "Replay comparison was unavailable for this trace or seeded dataset",
        });
      }
    } catch {
      test.info().annotations.push({
        type: "step skipped",
        description: "Timeout trace detail or case creation controls were unavailable",
      });
    }
  } else {
    test.info().annotations.push({
      type: "step skipped",
      description: "No failed support.request trace was available in the selected project",
    });
  }

  await optionalStep(page, "Settings privacy", "/settings", () =>
    page.getByRole("heading", { name: /privacy and retention/i }),
  );
  const privacyTab = page.getByRole("tab", { name: "Privacy" });
  if (await privacyTab.count()) {
    await privacyTab.click();
    await page.getByRole("heading", { name: "Privacy and retention" }).waitFor({
      state: "visible",
      timeout: 5000,
    });
    await pause(page);
  } else {
    test.info().annotations.push({
      type: "step skipped",
      description: "Privacy tab was unavailable on the current settings page",
    });
  }
});
