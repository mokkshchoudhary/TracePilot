import { execFileSync } from "node:child_process";
import path from "node:path";
import { tmpdir } from "node:os";
export default function setup() {
  const root = path.resolve(process.cwd(), "../..");
  execFileSync(
    "uv",
    [
      "run",
      "python",
      "-m",
      "tracepilot_api.seed",
      "--dev-keys-file",
      ".tracepilot/dev-projects.json",
    ],
    {
      cwd: root,
      stdio: "inherit",
      env: { ...process.env, UV_CACHE_DIR: path.join(tmpdir(), "tracepilot-uv-cache") },
    },
  );
}
