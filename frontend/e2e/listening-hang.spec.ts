import { expect, test } from "@playwright/test";

const question = (n: number) => ({
  question_id: `hang-${n}`,
  level: "B1",
  script: `Marc : Bonjour, c'est la question ${n}.\nSophie : Oui, bien sûr.`,
  audio_url: null,
  question: `Question numéro ${n} ?`,
  options: ["A. Un", "B. Deux", "C. Trois", "D. Quatre"],
  correct_answer: "B",
  explanation: "Parce que.",
  speakers: ["Marc", "Sophie"],
});

test("a hung listening question shows Retry by 90 s and the exam is scored out of 39", async ({ page }) => {
  await page.clock.install();
  const calls: Record<number, number> = {};
  let armed = false; // only exam requests count: the practice tab may also ask for a question on load
  await page.route("**/tcf/generate-listening-audio", (route) => route.abort());
  await page.route("**/tcf/submit-listening-exam", (route) => route.fulfill({ json: { score: 0, total: 39, accuracy: 0, completion_time: 1 } }));
  await page.route("**/tcf/generate-listening-question", async (route) => {
    const n = route.request().postDataJSON().question_number as number;
    if (armed) calls[n] = (calls[n] ?? 0) + 1;
    // Position 3 hangs on its first request (like the live Q37), then answers when retried.
    if (armed && n === 3 && calls[n] === 1) return; // never fulfilled
    await route.fulfill({ json: question(n) });
  });

  await page.goto("/tcf/listening-exam?mode=exam");
  armed = true;
  await page.getByRole("button", { name: "Start Exam" }).click();
  await expect(page.getByText("Question numéro 1 ?")).toBeVisible();

  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Question numéro 2 ?")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText("Loading question…")).toBeVisible();
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0);

  // Other positions finishing in the background must not reset the 90 s countdown.
  await page.clock.fastForward(91_000);
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();

  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("Question numéro 3 ?")).toBeVisible();
  expect(calls[3]).toBe(2);

  await page.getByRole("button", { name: "Submit Exam" }).click();
  await page.getByRole("button", { name: "Submit anyway" }).click();
  await expect(page.getByText(/You scored \d+ \/ 39/)).toBeVisible();
  await expect(page.getByText(/Unopened questions count as unanswered/)).toHaveCount(0);
});

test("a failed question renders its error with Retry", async ({ page }) => {
  let failFirst = true;
  await page.route("**/tcf/generate-listening-audio", (route) => route.abort());
  await page.route("**/tcf/generate-listening-question", async (route) => {
    const n = route.request().postDataJSON().question_number as number;
    if (n === 2 && failFirst) {
      failFirst = false;
      await new Promise((r) => setTimeout(r, 400));
      return route.fulfill({ status: 400, json: { detail: "The listening question could not be prepared right now. Please try again." } });
    }
    await route.fulfill({ json: question(n) });
  });
  await page.goto("/tcf/listening-exam?mode=exam");
  await page.getByRole("button", { name: "Start Exam" }).click();
  await expect(page.getByText("Question numéro 1 ?")).toBeVisible();
  await page.getByRole("button", { name: "Next" }).click();
  await expect(page.getByText(/could not be prepared|temporarily unavailable|try again/i).first()).toBeVisible();
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("Question numéro 2 ?")).toBeVisible();
});
