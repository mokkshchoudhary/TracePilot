import { spawn, spawnSync } from "node:child_process";
import http from "node:http";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const env = {
  ...process.env,
  POSTGRES_DB: "tracepilot_e2e",
  REDIS_URL: "redis://127.0.0.1:6379/13",
};
const worker = spawn(
  "uv",
  ["run", "celery", "-A", "tracepilot_api.worker", "worker", "--pool=solo", "--loglevel=warning"],
  { cwd: root, env, stdio: "inherit" },
);
let stopping = false;
function stop(code = 0) {
  if (stopping) return;
  stopping = true;
  worker.kill();
  setTimeout(() => process.exit(code), 250).unref();
}
process.on("SIGTERM", () => stop());
process.on("SIGINT", () => stop());
worker.on("exit", (code) => process.exit(code ?? 1));

const deadline = Date.now() + 90000;
while (Date.now() < deadline && !stopping) {
  const result = spawnSync("uv", ["run", "python", "-m", "tracepilot_api.worker_health"], {
    cwd: root,
    env,
    encoding: "utf8",
    timeout: 5000,
  });
  if (result.status === 0) break;
  await new Promise((resolve) => setTimeout(resolve, 1000));
}
if (Date.now() >= deadline) {
  console.error("Celery worker did not become ready.");
  stop(1);
} else {
  // Playwright waits on this URL; it only opens once the worker answered a ping.
  const port = Number(process.env.E2E_WORKER_PORT ?? "8011");
  http.createServer((_, response) => response.end("ok")).listen(port, "127.0.0.1");
}
