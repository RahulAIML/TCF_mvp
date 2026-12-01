import { defineConfig, devices } from "@playwright/test";
import path from "node:path";

// The TTS download test runs against a REAL backend (audio served cross-origin, as in production), because the
// Chromium bug it guards against lives in the browser's HTTP cache, not in our code alone.
const FRONTEND_PORT = 3011;
const BACKEND_PORT = 8011;
const FRONTEND = `http://127.0.0.1:${FRONTEND_PORT}`;
const BACKEND = `http://127.0.0.1:${BACKEND_PORT}`;
export const E2E_AUDIO_DIR = path.join(__dirname, "e2e", ".audio");

export default defineConfig({
  testDir: "./e2e",
  testMatch: /tts-download\.spec\.ts/,
  timeout: 90_000,
  workers: 1,
  use: { baseURL: FRONTEND, acceptDownloads: true },
  projects: [
    { name: "chromium", use: { ...devices["Desktop Chrome"] } },
    { name: "firefox", use: { ...devices["Desktop Firefox"] } },
    { name: "webkit", use: { ...devices["Desktop Safari"] } },
    {
      name: "chromium-mobile-390x844",
      use: { ...devices["Desktop Chrome"], viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true },
    },
  ],
  webServer: [
    {
      command: "python qa/e2e_tts_server.py",
      cwd: path.join(__dirname, "..", "backend"),
      url: `${BACKEND}/api/health`,
      reuseExistingServer: false,
      timeout: 120_000,
      env: {
        DATABASE_URL: `sqlite:///${path.join(E2E_AUDIO_DIR, "e2e.db")}`,
        AUDIO_STORAGE_PATH: E2E_AUDIO_DIR,
        FRONTEND_ORIGIN: FRONTEND,
        PREGEN_ENABLED: "0",
        JWT_SECRET: "e2e-secret",
        PORT: String(BACKEND_PORT),
        MEMORY_LIMIT_MB: "2048",
      },
    },
    {
      command: `npx next dev --port ${FRONTEND_PORT}`,
      url: FRONTEND,
      reuseExistingServer: false,
      timeout: 180_000,
      env: { NEXT_PUBLIC_API_URL: BACKEND },
    },
  ],
});
