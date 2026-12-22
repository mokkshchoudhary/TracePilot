import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

export default defineConfig({
  ...base,
  testDir: "./e2e/walkthrough",
  workers: 1,
  timeout: 240_000,
  outputDir: "../../artifacts/walkthrough",
  use: {
    ...base.use,
    video: "on",
    viewport: { width: 1280, height: 800 },
  },
});
