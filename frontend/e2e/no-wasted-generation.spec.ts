import { expect, test, type Page } from "@playwright/test";

const PAGES = [
  { name: "listening practice", path: "/tcf/listening-exam?mode=practice", call: /generate-listening-question/ },
  { name: "writing", path: "/tcf/writing", call: /generate-writing-tasks/ },
  { name: "pronunciation", path: "/tcf/pronunciation", call: /api\/pronunciation\/prompts$/ },
];

function watch(page: Page, call: RegExp) {
  const seen: string[] = [];
  page.on("request", (req) => {
    if (call.test(req.url()) && req.method() === "POST") seen.push(req.url());
  });
  return seen;
}

for (const { name, path, call } of PAGES) {
  test(`${name}: leaving within the delay costs no AI call`, async ({ page }) => {
    const seen = watch(page, call);
    await page.route(call, (route) => route.abort());
    await page.goto(path);
    await page.waitForTimeout(1200);
    await page.goto("/tcf");
    await page.waitForTimeout(3500);
    expect(seen).toHaveLength(0);
  });

  test(`${name}: staying still prepares content`, async ({ page }) => {
    const seen = watch(page, call);
    await page.route(call, (route) => route.abort());
    await page.goto(path);
    await expect.poll(() => seen.length, { timeout: 10_000 }).toBeGreaterThan(0);
  });
}
