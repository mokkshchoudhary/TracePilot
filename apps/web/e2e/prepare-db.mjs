// Prepares a fresh, disposable E2E database before the API web server starts.
// Playwright starts webServer entries before globalSetup, so this runs inside the API server command.
import { execFileSync } from "node:child_process";
import path from "node:path";
import { tmpdir } from "node:os";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../../..");
const env = {
  ...process.env,
  POSTGRES_DB: "tracepilot_e2e",
  REDIS_URL: "redis://127.0.0.1:6379/13",
  UV_CACHE_DIR: process.env.UV_CACHE_DIR ?? path.join(tmpdir(), "tracepilot-uv-cache"),
};
const createDatabase = [
  "from tracepilot_api.config import get_settings",
  "import psycopg",
  "settings = get_settings()",
  "name = settings.postgres_db",
  "if name != 'tracepilot_e2e': raise RuntimeError('Refusing to reset a non-E2E database')",
  "with psycopg.connect(host=settings.tracepilot_db_host, port=settings.tracepilot_db_port, user=settings.postgres_user, password=settings.postgres_password, dbname='postgres', autocommit=True) as connection:",
  "    connection.execute('DROP DATABASE IF EXISTS tracepilot_e2e WITH (FORCE)')",
  "    connection.execute('CREATE DATABASE tracepilot_e2e')",
].join("\n");
const run = (args) => execFileSync("uv", args, { cwd: root, stdio: "inherit", env });
run(["run", "python", "-c", createDatabase]);
run(["run", "alembic", "upgrade", "head"]);
run(["run", "python", "-m", "tracepilot_api.seed"]);
