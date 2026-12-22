import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
const temp = mkdtempSync(path.join(tmpdir(), "tracepilot-api-"));
try {
  const out = path.join(temp, "api-types.ts");
  const bin = path.join(process.cwd(), "node_modules", "openapi-typescript", "bin", "cli.js");
  execFileSync(process.execPath, [bin, "openapi.json", "-o", out], { stdio: "inherit" });
  const committed = readFileSync(path.join(process.cwd(), "src/lib/api-types.ts"), "utf8");
  const generated = readFileSync(out, "utf8");
  if (committed !== generated) {
    console.error("src/lib/api-types.ts is stale. Run npm run gen:api.");
    process.exitCode = 1;
  } else console.log("OpenAPI types are current.");
} finally {
  rmSync(temp, { recursive: true, force: true });
}
