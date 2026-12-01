import { expect, test } from "@playwright/test";

const PAUSE_S = Number(process.env.READ_PAUSE_S ?? 0);

test("C1 reading practice: 10 questions, Next Question latency", async ({ page }) => {
  const radios = page.locator("label").filter({ has: page.locator("input[type=radio]") });
  const waits: number[] = [];
  await page.goto("/tcf/reading-practice");
  const t0 = Date.now();
  await page.getByRole("button", { name: "C1", exact: true }).click();
  await expect(radios.first()).toBeVisible({ timeout: 120_000 });
  const first = (Date.now() - t0) / 1000;
  console.log(`first question: ${first.toFixed(1)}s`);
  for (let i = 1; i < 10; i++) {
    await radios.first().click();
    const check = page.getByRole("button", { name: "Check Answer" });
    if (await check.count()) await check.click();
    if (PAUSE_S) await page.waitForTimeout(PAUSE_S * 1000);
    const textBefore = await page.locator("main").innerText();
    const t = Date.now();
    await page.getByRole("button", { name: "Next Question" }).click();
    await expect(async () => {
      expect(await page.locator("main").innerText()).not.toBe(textBefore);
      await expect(radios.first()).toBeVisible();
    }).toPass({ timeout: 120_000, intervals: [100] });
    waits.push((Date.now() - t) / 1000);
    console.log(`Next ${i}: ${waits[i - 1].toFixed(1)}s`);
  }
  const sorted = [...waits].sort((a, b) => a - b);
  console.log(JSON.stringify({ pause_s: PAUSE_S, first_s: first, next_waits: waits, p50_s: sorted[Math.floor(sorted.length / 2)], max_s: sorted[sorted.length - 1] }));
});
