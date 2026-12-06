// Screen tests. Run from this folder: npm test   (or ../../scripts/check.sh for everything)
import { defineConfig } from "@playwright/test";

const PORT = Number(process.env.E2E_PORT || 8765);
const PYTHON = process.env.PYTHON || "../../.venv/bin/python";

export default defineConfig({
  testDir: "./specs",
  timeout: 60_000,
  workers: 1,                 // one fake world on one server: tests take turns
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  webServer: {
    command: `npm --prefix ../../frontend run build && ${PYTHON} server.py`,
    url: `http://127.0.0.1:${PORT}/api/live`,
    reuseExistingServer: !process.env.CI,
    timeout: 120_000,
    env: { E2E_PORT: String(PORT) },
  },
});
