import { expect, test } from "@playwright/test";

const TASKS = { task1_prompt: "Écrivez un message à un ami.", task2_prompt: "Écrivez un article.", task3_prompt: "Comparez deux points de vue." };

test("exam mode turns Writing Support off, practice mode keeps it", async ({ page }) => {
  await page.route("**/tcf/generate-writing-tasks", (route) => route.fulfill({ json: TASKS }));
  await page.route("**/tcf/writing/save-progress", (route) => route.fulfill({ json: { status: "saved" } }));
  await page.goto("/tcf/writing");
  await page.getByRole("button", { name: "Start Exam" }).click();
  await expect(page.getByTestId("writing-support-off")).toBeVisible();
  await expect(page.getByRole("button", { name: "Example" })).toHaveCount(0);

  await page.reload();
  await page.getByRole("button", { name: "Start Practice" }).click();
  await expect(page.getByRole("button", { name: "Example" })).toBeVisible();
  await expect(page.getByTestId("writing-support-off")).toHaveCount(0);
});

test("the first autosave of a new session goes out alone, then the other tasks", async ({ page }) => {
  await page.route("**/tcf/generate-writing-tasks", (route) => route.fulfill({ json: TASKS }));
  const events: string[] = [];
  await page.route("**/tcf/writing/save-progress", async (route) => {
    const task = route.request().postDataJSON().task_type as string;
    events.push(`start:${task}`);
    if (events.filter((e) => e.startsWith("start:")).length === 1) await new Promise((r) => setTimeout(r, 1200));
    events.push(`end:${task}`);
    await route.fulfill({ json: { status: "saved" } });
  });
  await page.goto("/tcf/writing");
  await page.getByRole("button", { name: "Start Exam" }).click();
  await expect(page.getByTestId("writing-support-off")).toBeVisible();
  await expect.poll(() => events.length, { timeout: 15_000 }).toBeGreaterThanOrEqual(6);
  // The row-creating request finishes before any other save starts.
  const firstEnd = events.findIndex((e) => e.startsWith("end:"));
  expect(events.slice(0, firstEnd)).toHaveLength(1);
  expect(events.filter((e) => e.startsWith("start:"))).toHaveLength(3);
});
