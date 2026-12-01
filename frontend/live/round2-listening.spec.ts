import { expect, test } from "@playwright/test";

test("full listening mock exam: 39 of 39 load, none over 60 s, scored out of 39", async ({ page }) => {
  const times: number[] = [];
  const fiveHundreds: string[] = [];
  page.on("response", (res) => { if (res.status() >= 500) fiveHundreds.push(`${res.status()} ${res.url()}`); });
  await page.goto("/tcf/listening-exam?mode=exam");
  await page.getByRole("tab", { name: "Mock Exam" }).click();
  const began = Date.now();
  await page.getByRole("button", { name: "Start Exam" }).click();
  const questionText = page.locator("h3").filter({ hasText: /\?|\./ });
  for (let position = 1; position <= 39; position++) {
    const t0 = Date.now();
    if (position > 1) await page.getByRole("button", { name: "Next", exact: true }).click();
    await expect(page.getByRole("heading", { name: `Question ${position} / 39` })).toBeVisible({ timeout: 90_000 });
    await expect(page.getByRole("radio").first()).toBeVisible({ timeout: 90_000 });
    times.push((Date.now() - t0) / 1000);
    await page.getByRole("radio").first().click({ force: true }).catch(() => undefined);
    console.log(`Q${position} ready in ${times[position - 1].toFixed(1)}s`);
  }
  await page.getByRole("button", { name: "Submit Exam" }).click();
  const anyway = page.getByRole("button", { name: "Submit anyway" });
  if (await anyway.isVisible().catch(() => false)) await anyway.click();
  await expect(page.getByRole("heading", { name: /You scored \d+ \/ 39/ })).toBeVisible({ timeout: 30_000 });
  const sorted = [...times].sort((a, b) => a - b);
  console.log(JSON.stringify({
    loaded: times.length, max_s: sorted[sorted.length - 1], p50_s: sorted[Math.floor(sorted.length / 2)],
    over_60s: times.filter((t) => t > 60).length, total_minutes: ((Date.now() - began) / 60000).toFixed(1), fiveHundreds,
  }));
  expect(times).toHaveLength(39);
  expect(Math.max(...times)).toBeLessThan(60);
});
