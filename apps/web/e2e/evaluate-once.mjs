import { spawnSync } from "node:child_process";
import path from "node:path";
import { fileURLToPath } from "node:url";

// Repo root: the API reads its .env from there.
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");

// Run one real scheduler evaluation against the isolated E2E database.
const env = { ...process.env, POSTGRES_DB: "tracepilot_e2e" };
const result = spawnSync(
  "uv",
  [
    "run",
    "python",
    "-c",
    "from tracepilot_api.scheduler import Scheduler; Scheduler().evaluate_once()",
  ],
  {
    cwd: root,
    env,
    encoding: "utf8",
    timeout: 60_000,
  },
);
if (result.status !== 0) {
  process.stderr.write(result.stderr || result.error?.message || "Scheduler evaluation failed.\n");
  process.exit(result.status ?? 1);
}
