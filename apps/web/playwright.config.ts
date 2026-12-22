import { defineConfig, devices } from "@playwright/test";
import path from "node:path";
const root = path.resolve(process.cwd(), "../..");
const apiPort = process.env.E2E_API_PORT ?? "8010",
  webPort = process.env.E2E_WEB_PORT ?? "3010";
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  timeout: 30000,
  use: {
    baseURL: `http://127.0.0.1:${webPort}`,
    trace: "retain-on-failure",
    // Charts skip their intro animation, so screenshots never catch them half drawn.
    contextOptions: { reducedMotion: "reduce" },
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `node apps/web/e2e/prepare-db.mjs && uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: root,
      url: `http://127.0.0.1:${apiPort}/health/ready`,
      reuseExistingServer: false,
      timeout: 120000,
      env: {
        ...process.env,
        POSTGRES_DB: "tracepilot_e2e",
        REDIS_URL: "redis://127.0.0.1:6379/13",
        TRACEPILOT_ALLOWED_ORIGINS: `http://127.0.0.1:${webPort}`,
        UV_CACHE_DIR: path.join(process.env.TEMP ?? "C:/Temp", "tracepilot-uv-cache"),
      },
    },
    {
      command: "node apps/web/e2e/start-worker.mjs",
      cwd: root,
      // The worker launcher opens this readiness URL only after a successful Celery ping.
      url: `http://127.0.0.1:${process.env.E2E_WORKER_PORT ?? "8011"}/`,
      reuseExistingServer: false,
      timeout: 120000,
      env: {
        ...process.env,
        POSTGRES_DB: "tracepilot_e2e",
        REDIS_URL: "redis://127.0.0.1:6379/13",
        UV_CACHE_DIR: path.join(process.env.TEMP ?? "C:/Temp", "tracepilot-uv-cache"),
      },
    },
    {
      // Production server: run `npm run build` first (the full check does). Set E2E_WEB_COMMAND to override.
      command: process.env.E2E_WEB_COMMAND ?? `npm run start -- --port ${webPort}`,
      cwd: process.cwd(),
      url: `http://127.0.0.1:${webPort}`,
      reuseExistingServer: false,
      timeout: 120000,
      env: { ...process.env, TRACEPILOT_API_URL: `http://127.0.0.1:${apiPort}` },
    },
  ],
});
