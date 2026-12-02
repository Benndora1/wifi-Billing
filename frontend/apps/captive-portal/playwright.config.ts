import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  timeout: 45_000,
  expect: {
    timeout: 10_000,
  },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: "http://127.0.0.1:3011",
    channel: "chrome",
    headless: true,
    trace: "retain-on-failure",
  },
  webServer: [
    {
      command: "node ./e2e/mock-portal-api.mjs",
      url: "http://127.0.0.1:18081/_e2e/health",
      reuseExistingServer: false,
      timeout: 15_000,
    },
    {
      command: "npx next dev -H 127.0.0.1 -p 3011",
      url: "http://127.0.0.1:3011/p/acme-wifi",
      reuseExistingServer: false,
      timeout: 60_000,
      env: {
        ...process.env,
        INTERNAL_API_BASE_URL: "http://127.0.0.1:18081",
        NEXT_PUBLIC_API_BASE_URL: "http://127.0.0.1:18081",
      },
    },
  ],
});
