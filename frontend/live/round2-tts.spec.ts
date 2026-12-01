import { execFileSync } from "node:child_process";
import fs from "node:fs";
import { expect, test, type Page } from "@playwright/test";

async function audioReady(page: Page) {
  await expect
    .poll(() => page.evaluate(() => (document.querySelector("audio") as HTMLAudioElement | null)?.readyState ?? 0), { timeout: 60_000 })
    .toBeGreaterThanOrEqual(2);
  return page.evaluate(() => (document.querySelector("audio") as HTMLAudioElement).duration);
}

async function download(page: Page, click: () => Promise<void>, expectedDuration: number, label: string) {
  const waiting = page.waitForEvent("download", { timeout: 30_000 });
  await click();
  const d = await waiting;
  const file = await d.path();
  const size = fs.statSync(file).size;
  const probed = Number(execFileSync("ffprobe", ["-v", "error", "-show_entries", "format=duration", "-of", "default=nw=1:nk=1", file]).toString().trim());
  console.log(`${label}: file=${d.suggestedFilename()} size=${size}B ffprobe=${probed.toFixed(2)}s audio.duration=${expectedDuration.toFixed(2)}s`);
  expect(d.suggestedFilename()).toMatch(/\.mp3$/);
  expect(size).toBeGreaterThan(1000);
  expect(Math.abs(probed - expectedDuration)).toBeLessThan(0.3);
  await expect(page.getByText(/Connection problem/)).toHaveCount(0);
}

test("live TTS: generate, play, Download MP3, then a history row after reload", async ({ page, browserName }) => {
  await page.goto("/tcf/tts");
  await page.getByRole("textbox").first().fill("Bonjour, ceci est un court test de téléchargement.");
  await page.getByRole("button", { name: /Generate Audio/ }).click();
  try {
    await expect(page.getByText("Generated Audio")).toBeVisible({ timeout: 120_000 });
  } catch (error) {
    console.log("TTS page text on failure:", (await page.locator("main").innerText()).slice(0, 600).replace(/\n+/g, " | "));
    throw error;
  }
  const duration = await audioReady(page);
  await download(page, () => page.getByRole("button", { name: /Download MP3/ }).click(), duration, `${browserName} main`);
  await page.reload();
  await expect(page.getByText(/Audio History/)).toBeVisible();
  await download(page, () => page.getByTitle("Download").first().click(), duration, `${browserName} history`);
});
