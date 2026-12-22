import { defineConfig, devices } from "@playwright/test";
import path from "node:path";
const root = path.resolve(process.cwd(), "../..");
const apiPort = process.env.E2E_API_PORT ?? "8010",
  webPort = process.env.E2E_WEB_PORT ?? "3010";
export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  timeout: 30000,
  globalSetup: "./e2e/global-setup.ts",
  use: { baseURL: `http://127.0.0.1:${webPort}`, trace: "retain-on-failure" },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command: `uv run uvicorn tracepilot_api.main:app --host 127.0.0.1 --port ${apiPort}`,
      cwd: root,
      url: `http://127.0.0.1:${apiPort}/health/ready`,
      reuseExistingServer: true,
      timeout: 120000,
      env: {
        ...process.env,
        UV_CACHE_DIR: path.join(process.env.TEMP ?? "C:/Temp", "tracepilot-uv-cache"),
      },
    },
    {
      // Production server: run `npm run build` first (the full check does). Set E2E_WEB_COMMAND to override.
      command: process.env.E2E_WEB_COMMAND ?? `npm run start -- --port ${webPort}`,
      cwd: process.cwd(),
      url: `http://127.0.0.1:${webPort}`,
      reuseExistingServer: true,
      timeout: 120000,
      env: { ...process.env, TRACEPILOT_API_URL: `http://127.0.0.1:${apiPort}` },
    },
  ],
});
