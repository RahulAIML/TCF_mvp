import { expect, test } from "@playwright/test";

test("pages carry the security headers and do not advertise the framework", async ({ request }) => {
  const res = await request.get("/tcf");
  const h = res.headers();
  expect(h["x-powered-by"]).toBeUndefined();
  expect(h["strict-transport-security"]).toContain("max-age=31536000");
  expect(h["x-content-type-options"]).toBe("nosniff");
  expect(h["referrer-policy"]).toBe("strict-origin-when-cross-origin");
  expect(h["content-security-policy"]).toContain("frame-ancestors 'self'");
});
