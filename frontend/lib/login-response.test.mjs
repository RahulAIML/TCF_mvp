// Run: node --experimental-strip-types --test frontend/lib/login-response.test.mjs
import { test } from "node:test";
import assert from "node:assert/strict";
import { INVALID_CREDENTIALS_MESSAGE, parseLoginResponse } from "./login-response.ts";

const neverParsed = async () => {
  throw new Error("Session expired. Please sign in again.");
};

test("a 401 from /login says the email or password is wrong, not that the session expired", async () => {
  await assert.rejects(
    parseLoginResponse(new Response(JSON.stringify({ detail: "Unauthorized" }), { status: 401 }), neverParsed),
    { message: "Invalid email or password." },
  );
  assert.equal(INVALID_CREDENTIALS_MESSAGE, "Invalid email or password.");
});

test("other responses go through the normal parser", async () => {
  const ok = await parseLoginResponse(new Response("{}", { status: 200 }), async () => "parsed");
  assert.equal(ok, "parsed");
  await assert.rejects(
    parseLoginResponse(new Response("", { status: 503 }), async () => {
      throw new Error("The service is temporarily unavailable. Please try again in a moment.");
    }),
    { message: /temporarily unavailable/ },
  );
});
