import { expect, test } from "@playwright/test";

const jwt = (exp: number) => `x.${Buffer.from(JSON.stringify({ exp })).toString("base64")}.y`;

test("an anonymous visitor on the Grok page triggers no /api/mcp call", async ({ page }) => {
  const calls: string[] = [];
  page.on("request", (req) => {
    if (req.url().includes("/api/mcp/")) calls.push(req.url());
  });
  await page.goto("/tcf/grok");
  await expect(page.getByText(/needs a free account/i)).toBeVisible();
  await page.waitForTimeout(1500);
  expect(calls).toEqual([]);
});

test("marking a vocabulary word as learned is stored on the server for a signed-in user", async ({ page }) => {
  const exp = Math.floor(Date.now() / 1000) + 3600;
  await page.addInitScript(([token]) => {
    localStorage.setItem("tcf_token", token);
    localStorage.setItem("tcf_user", JSON.stringify({ id: 7, email: "learner@example.com", name: "L" }));
  }, [jwt(exp)]);
  await page.route("**/api/pronunciation/vocabulary/generate", (route) =>
    route.fulfill({
      json: { level: "A1", count: 1, words: [{ word: "bonjour", meaning: "hello", example: "Bonjour, Marie !", example_translation: "Hello, Marie!" }] },
    }));
  const progress: Array<Record<string, unknown>> = [];
  await page.route("**/api/pronunciation/vocabulary/progress", (route) => {
    progress.push(route.request().postDataJSON());
    return route.fulfill({ json: { word: "bonjour", is_learned: true, practice_count: 0, correct_count: 0, accuracy_score: null, last_practiced: null } });
  });
  await page.goto("/tcf/vocabulary");
  await page.getByRole("button", { name: "A1" }).first().click();
  await page.getByRole("button", { name: /Start/i }).first().click();
  await page.getByRole("button", { name: /Mark as Learned/ }).click();
  await expect(page.getByRole("button", { name: /Marked as Learned/ })).toBeVisible();
  await expect.poll(() => progress.length).toBe(1);
  expect(progress[0]).toEqual({ word: "bonjour", is_learned: true });
});
