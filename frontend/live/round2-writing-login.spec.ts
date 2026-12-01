import { expect, test } from "@playwright/test";

test("writing exam: autosave never returns 5xx; Writing Support is off", async ({ page }) => {
  const saves: Array<{ task: string; status: number; ms: number }> = [];
  const started = new Map<string, number>();
  page.on("request", (req) => { if (req.url().includes("/tcf/writing/save-progress")) started.set(req.url() + req.postData(), Date.now()); });
  page.on("response", async (res) => {
    if (!res.url().includes("/tcf/writing/save-progress")) return;
    const body = res.request().postDataJSON();
    saves.push({ task: body.task_type, status: res.status(), ms: Date.now() - (started.get(res.url() + res.request().postData()) ?? Date.now()) });
  });
  await page.goto("/tcf/writing");
  await page.getByRole("button", { name: "Start Exam" }).click();
  await expect(page.getByText("Preparing your writing prompts…")).toHaveCount(0, { timeout: 120_000 });
  await expect(page.getByTestId("writing-support-off")).toBeVisible();
  const boxes = page.locator("textarea");
  await expect(boxes.first()).toBeVisible({ timeout: 30_000 });
  for (let i = 0; i < await boxes.count(); i++) await boxes.nth(i).fill(`Brouillon ${i + 1} : ceci est un texte de vérification automatique.`);
  await expect.poll(() => saves.length, { timeout: 30_000 }).toBeGreaterThanOrEqual(3);
  await page.waitForTimeout(3000);
  console.log(JSON.stringify({ saves, five_xx: saves.filter((s) => s.status >= 500).length }));
  expect(saves.filter((s) => s.status >= 500)).toEqual([]);
});

test("wrong password message in the real login page", async ({ page }) => {
  await page.goto("/login");
  await page.locator('input[type="email"]').fill("nobody-live-check@example.com");
  await page.locator('input[type="password"]').fill("wrong-password-123");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByText("Invalid email or password.")).toBeVisible({ timeout: 30_000 });
  console.log("login message:", await page.getByText(/Invalid email or password|Session expired|Login failed/).first().innerText());
});
