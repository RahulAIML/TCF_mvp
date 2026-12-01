import { defineConfig, devices } from "@playwright/test";

export default defineConfig({
  testDir: "./e2e",
  // The download test needs a real backend and runs from playwright.download.config.ts.
  testIgnore: /tts-download\.spec\.ts/,
  timeout: 60_000,
  use: {
    baseURL: "http://127.0.0.1:3010",
    ...devices["Desktop Chrome"],
  },
  webServer: {
    command: "npm run dev -- --port 3010",
    url: "http://127.0.0.1:3010",
    reuseExistingServer: true,
    timeout: 120_000,
  },
});
