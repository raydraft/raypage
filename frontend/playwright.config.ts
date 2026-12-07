import { defineConfig } from "@playwright/test";
import path from "node:path";
export default defineConfig({
  testDir: "./e2e",
  timeout: 180_000,
  expect: { timeout: 15_000 },
  workers: 1,
  use: {
    baseURL: "http://127.0.0.1:8001",
    viewport: { width: 1440, height: 1000 },
    actionTimeout: 15_000,
    screenshot: "only-on-failure",
    trace: "retain-on-failure",
  },
  webServer: {
    command:
      ".venv/bin/python -m uvicorn backend.main:app --host 127.0.0.1 --port 8001",
    cwd: "..",
    env: {
      DATA_DIR: path.resolve("../.work/browser-" + Date.now()),
      ...(process.env.RAYPAGE_LIVE_TEST === "1" ? {} : {
        HETZNER_INFERENCE_TOKEN: "local-browser-test",
        HETZNER_BASE_URL: "http://127.0.0.1:9",
      }),
    },
    url: "http://127.0.0.1:8001/api/health",
    timeout: 30_000,
    reuseExistingServer: false,
  },
});
