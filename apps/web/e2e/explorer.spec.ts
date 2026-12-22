import { expect, test } from "@playwright/test";
import { mkdirSync, readFileSync } from "node:fs";
import path from "node:path";

type KeyProject = { id: string; name: string; key: string };
type TraceItem = { trace_id: string; name: string };

const keys = JSON.parse(
  readFileSync(path.resolve(process.cwd(), "../../.tracepilot/dev-projects.json"), "utf8"),
).projects as KeyProject[];
const demo = keys.find((project) => project.name === "Synthetic demo")!;
const empty = keys.find((project) => project.name === "Synthetic empty")!;
const apiBase = `http://127.0.0.1:${process.env.E2E_API_PORT ?? "8010"}`;

test("filters failed requests and persists selected span in deep link", async ({ page }) => {
  await page.goto("/traces?status=error&limit=100");
  await expect(page.getByRole("heading", { name: "Traces" })).toBeVisible();
  const rows = page.locator("tbody tr");
  await expect(rows.first()).toBeVisible();
  for (const row of await rows.all()) {
    await expect(row.getByText("error", { exact: true })).toBeVisible();
  }

  const response = await page.request.get(`${apiBase}/v1/traces?status=error&limit=100`, {
    headers: { Authorization: `Bearer ${demo.key}` },
  });
  const body = await response.json();
  const target = (body.items as TraceItem[]).find((item) => item.name === "support.request");
  expect(target).toBeTruthy();

  await page.goto(`/traces/${target!.trace_id}`);
  await page.getByRole("button", { name: "orders.lookup", exact: true }).click();
  await expect(page).toHaveURL(/span=/);
  await expect(page.getByText("TimeoutError")).toBeVisible();
  const selectedUrl = page.url();
  await page.reload();
  await expect(page).toHaveURL(selectedUrl);
  await expect(page.getByText("TimeoutError")).toBeVisible();
});

test("switches projects with isolation and actionable empty state", async ({ page }) => {
  await page.goto("/traces");
  const traceLink = page.locator("tbody tr a.trace-link").first();
  await expect(traceLink).toBeVisible();
  const trace = await traceLink.getAttribute("href");
  expect(trace).toBeTruthy();

  await page.getByLabel("Project").selectOption(empty.id);
  await expect(page.getByRole("heading", { name: "No traces yet" })).toBeVisible();
  await expect(page.getByText("Seed synthetic traces", { exact: true })).toBeVisible();
  await expect(page.getByText("uv run python examples/support_demo.py")).toBeVisible();

  await page.goto(trace!);
  await expect(page.getByRole("heading", { name: "Trace not found" })).toBeVisible();
});

test("filter pagination covers tied timestamp seed records without duplicates", async ({
  page,
  request,
}) => {
  const environment = "staging";
  const all: { trace_id: string }[] = [];
  let cursor = "";
  for (let index = 0; index < 5; index++) {
    const url = new URL(`${apiBase}/v1/traces`);
    url.searchParams.set("environment", environment);
    url.searchParams.set("limit", "100");
    if (cursor) url.searchParams.set("cursor", cursor);
    const response = await request.get(url.toString(), {
      headers: { Authorization: `Bearer ${demo.key}` },
    });
    const result = await response.json();
    all.push(...result.items);
    cursor = result.next_cursor;
    if (!cursor) break;
  }

  const pageSize = 3;
  const pageCount = Math.ceil(all.length / pageSize);
  expect(pageCount).toBeGreaterThan(1);
  await page.goto(`/traces?environment=${environment}&limit=${pageSize}`);
  const visited: string[] = [];
  for (let index = 0; index < pageCount; index++) {
    const rows = page.locator("tbody tr a.trace-link");
    const expectedFirst = all[index * pageSize]?.trace_id;
    await expect(rows.first()).toBeVisible();
    await expect(rows.first()).toHaveAttribute("title", expectedFirst);
    visited.push(
      ...(await rows.evaluateAll((nodes) =>
        nodes.map((node) => (node as HTMLAnchorElement).title),
      )),
    );

    if (index < pageCount - 1) {
      const next = page.getByRole("link", { name: /Next page/ });
      await expect(next).toBeVisible();
      const nextUrl = new URL((await next.getAttribute("href"))!, "http://127.0.0.1");
      expect(nextUrl.searchParams.get("environment")).toBe(environment);
      expect(nextUrl.searchParams.get("limit")).toBe(String(pageSize));
      expect(nextUrl.searchParams.get("cursor")).toBeTruthy();
      await next.click();
    }
  }

  expect(new Set(visited).size).toBe(visited.length);
  expect(new Set(visited)).toEqual(new Set(all.map((item) => item.trace_id)));
});

test("renders accessible table view and no API key reaches page or browser JS", async ({
  page,
}) => {
  const scripts: string[] = [];
  page.on("response", async (response) => {
    if (
      response.url().includes("/_next/static/") &&
      response.request().resourceType() === "script"
    ) {
      try {
        scripts.push(await response.text());
      } catch {
        // A script response may be unavailable during navigation; the page and bundle checks still run.
      }
    }
  });

  await page.goto("/traces");
  const traceLink = page.locator("tbody tr a.trace-link").first();
  await expect(traceLink).toBeVisible();
  await traceLink.click();
  await page.getByRole("link", { name: "Table view" }).click();
  await expect(page.getByRole("columnheader", { name: "DEPTH" })).toBeVisible();

  const html = await page.content();
  for (const project of keys) {
    expect(html).not.toContain(project.key);
    for (const script of scripts) expect(script).not.toContain(project.key);
  }
});

test("captures desktop and mobile trace explorer screenshots", async ({ page }) => {
  const output = path.resolve(process.cwd(), "../../docs/screenshots");
  mkdirSync(output, { recursive: true });
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/traces");
  await expect(page.locator("tbody tr a.trace-link").first()).toBeVisible();
  await page.screenshot({ path: path.join(output, "m2-traces-desktop.png"), fullPage: true });
  await page.locator("tbody tr a.trace-link").first().click();
  await expect(page.getByRole("heading", { name: "Span timeline" })).toBeVisible();
  await page.screenshot({ path: path.join(output, "m2-trace-detail-desktop.png"), fullPage: true });

  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/traces");
  await expect(page.locator("tbody tr a.trace-link").first()).toBeVisible();
  await page.screenshot({ path: path.join(output, "m2-traces-mobile.png"), fullPage: true });
  await page.locator("tbody tr a.trace-link").first().click();
  await expect(page.getByRole("heading", { name: "Span timeline" })).toBeVisible();
  await page.screenshot({ path: path.join(output, "m2-trace-detail-mobile.png"), fullPage: true });
});
