import assert from "node:assert/strict";
import { test } from "node:test";
import { isTestDatabaseUrl, keepTestDatabase } from "./test-database";
import { assertSafeToWipe } from "./seeder";

const MAIN = "http://localhost:54321";
const TEST = "http://127.0.0.1:55321";
const REMOTE = "https://abcd.supabase.co";

const holdsData = async () => true;
const isEmpty = async () => false;

test("only the wev-test stack is a test database", () => {
  assert.equal(isTestDatabaseUrl(TEST, {}), true);
  assert.equal(isTestDatabaseUrl(MAIN, {}), false);
  assert.equal(isTestDatabaseUrl(REMOTE, {}), false);
});

test("in CI the default local stack is a test database, a hosted one is not", () => {
  assert.equal(isTestDatabaseUrl(MAIN, { CI: "true" }), true);
  assert.equal(isTestDatabaseUrl(REMOTE, { CI: "true" }), false);
});

test(".env files cannot point a wev-test command back at main", () => {
  const env: Record<string, string | undefined> = {
    SUPABASE_URL: TEST,
    SUPABASE_SECRET_KEY: "test-key",
  };
  keepTestDatabase(() => {
    env.SUPABASE_URL = MAIN;
    env.SUPABASE_SECRET_KEY = "main-key";
    env.OTHER = "from .env.test";
  }, env);
  assert.deepEqual(env, {
    SUPABASE_URL: TEST,
    SUPABASE_SECRET_KEY: "test-key",
    OTHER: "from .env.test",
  });
});

test("without wev-test, .env files decide", () => {
  const env: Record<string, string | undefined> = { SUPABASE_URL: MAIN };
  keepTestDatabase(() => {
    env.SUPABASE_URL = REMOTE;
  }, env);
  assert.equal(env.SUPABASE_URL, REMOTE);
});

test("refuses to wipe the main local database when it holds data", async () => {
  await assert.rejects(
    assertSafeToWipe(MAIN, "localhost", holdsData),
    /Refusing to wipe/,
  );
});

test("refuses to wipe main with data even when CI is set", async () => {
  const saved = process.env.CI;
  process.env.CI = "true";
  try {
    await assert.rejects(
      assertSafeToWipe(MAIN, "localhost", holdsData),
      /Refusing to wipe/,
    );
  } finally {
    if (saved === undefined) delete process.env.CI;
    else process.env.CI = saved;
  }
});

test("allows an empty main database and the test database", async () => {
  await assertSafeToWipe(MAIN, "localhost", isEmpty);
  await assertSafeToWipe(TEST, "localhost", holdsData);
});

test("a hosted database needs its own project ref", async () => {
  await assert.rejects(
    assertSafeToWipe(REMOTE, "localhost", isEmpty),
    /Refusing to seed/,
  );
  await assert.rejects(
    assertSafeToWipe(REMOTE, "supabase", isEmpty),
    /Refusing to seed/,
  );
  await assertSafeToWipe(REMOTE, "abcd", holdsData);
});
