import { expect, test } from "@playwright/test";

test("a wrong password says Invalid email or password", async ({ page }) => {
  await page.route("**/login", (route) =>
    route.request().method() === "POST"
      ? route.fulfill({ status: 401, json: { detail: "Invalid credentials" }, headers: { "access-control-allow-origin": "*" } })
      : route.continue());
  await page.goto("/login");
  await page.locator('input[type="email"]').fill("someone@example.com");
  await page.locator('input[type="password"]').fill("not-the-password");
  await page.getByRole("button", { name: /^Sign in$|^Log in$|^Login$/i }).click();
  await expect(page.getByText("Invalid email or password.")).toBeVisible();
  await expect(page.getByText(/Session expired|Login failed/)).toHaveCount(0);
});
