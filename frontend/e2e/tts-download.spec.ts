import { execFileSync } from "node:child_process";
import fs from "node:fs";
import { expect, test, type Page } from "@playwright/test";

async function audioReady(page: Page) {
  await expect
    .poll(() => page.evaluate(() => (document.querySelector("audio") as HTMLAudioElement | null)?.readyState ?? 0), { timeout: 30_000 })
    .toBeGreaterThanOrEqual(2);
  return page.evaluate(() => (document.querySelector("audio") as HTMLAudioElement).duration);
}

async function expectGoodDownload(page: Page, click: () => Promise<void>, expectedDuration: number) {
  const downloading = page.waitForEvent("download", { timeout: 20_000 });
  await click();
  const download = await downloading;
  expect(download.suggestedFilename()).toMatch(/\.mp3$/);
  const file = await download.path();
  expect(fs.statSync(file).size).toBeGreaterThan(1000);
  const probed = Number(execFileSync("ffprobe", [
    "-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", file,
  ]).toString().trim());
  expect(Math.abs(probed - expectedDuration)).toBeLessThan(0.3);
  await expect(page.getByText(/Connection problem/)).toHaveCount(0);
}

test("Download MP3 and the history download save a real file after the player has loaded the clip", async ({ page }) => {
  await page.goto("/tcf/tts");
  await page.getByRole("textbox").first().fill("Bonjour, ceci est un test de téléchargement.");
  await page.getByRole("button", { name: /Generate Audio/ }).click();
  await expect(page.getByText("Generated Audio")).toBeVisible({ timeout: 30_000 });
  const duration = await audioReady(page);

  await expectGoodDownload(page, () => page.getByRole("button", { name: /Download MP3/ }).click(), duration);

  // Reload: the clip is kept, and the first history row downloads too.
  await page.reload();
  await expect(page.getByText(/Audio History/)).toBeVisible();
  await expect(page.getByRole("button", { name: /Download MP3/ })).toBeVisible();
  await expectGoodDownload(page, () => page.getByTitle("Download").first().click(), duration);
});

test("a new generation clears an old download error", async ({ page }) => {
  await page.route("**/audio/*", (route) =>
    route.request().method() === "HEAD" ? route.fulfill({ status: 404 }) : route.continue());
  await page.goto("/tcf/tts");
  await page.getByRole("textbox").first().fill("Bonjour le monde.");
  await page.getByRole("button", { name: /Generate Audio/ }).click();
  await expect(page.getByText("Generated Audio")).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: /Download MP3/ }).click();
  await expect(page.getByText(/no longer available/)).toBeVisible();
  await page.getByRole("button", { name: /Generate Audio/ }).click();
  await expect(page.getByText(/no longer available/)).toHaveCount(0);
});
