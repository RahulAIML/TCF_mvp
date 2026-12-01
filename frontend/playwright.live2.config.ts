import { defineConfig, devices } from "@playwright/test";

// Live checks after the round-2 deploy. One worker per run, so at most one browser session per command.
export default defineConfig({
  testDir: "./live",
  testMatch: /round2-.*\.spec\.ts/,
  timeout: 45 * 60_000,
  retries: 0,
  workers: 1,
  reporter: [["list"]],
  use: { baseURL: "https://tcf-trainer.onrender.com", acceptDownloads: true },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    // The sandbox reaches the internet through a proxy with its own CA: let Firefox trust the system roots (verification stays on).
    { name: "firefox", use: { ...devices["Desktop Firefox"], launchOptions: { firefoxUserPrefs: { "security.enterprise_roots.enabled": true } } } },
    { name: "webkit", use: { ...devices["Desktop Safari"] } },
  ],
});
