import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { test } from "node:test";
import { findRepoRoot } from "./parse-env";
import {
  ensureSampleAdminIn,
  mirror,
  SAMPLE_ADMIN,
  toTestConfig,
} from "./test-db";

test("the test config shares no project name or port with the main one", () => {
  const main = fs.readFileSync(
    path.join(findRepoRoot(__dirname), "supabase/config.toml"),
    "utf8",
  );
  const ports = (config: string) =>
    [...config.matchAll(/^\w*port = (\d+)$/gm)].map((m) => m[1]);
  const result = toTestConfig(main);
  assert.match(result, /^project_id = "wev-test"$/m);
  assert.match(result, /^jwt_issuer = "http:\/\/localhost:55321\/auth\/v1"$/m);
  assert.ok(ports(main).length > 5);
  assert.deepEqual(
    ports(result).filter((port) => ports(main).includes(port)),
    [],
  );
});

test("mirror updates files in place and removes stale ones", () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), "mirror-"));
  const [source, target] = [path.join(dir, "a"), path.join(dir, "b")];
  fs.mkdirSync(source);
  fs.writeFileSync(path.join(source, "mail.html"), "one");
  mirror(source, target);
  const inode = fs.statSync(path.join(target, "mail.html")).ino;
  fs.writeFileSync(path.join(target, "stale.sql"), "x");
  fs.writeFileSync(path.join(source, "mail.html"), "two");
  mirror(source, target);
  assert.equal(fs.readFileSync(path.join(target, "mail.html"), "utf8"), "two");
  assert.equal(fs.statSync(path.join(target, "mail.html")).ino, inode);
  assert.deepEqual(fs.readdirSync(target), ["mail.html"]);
  fs.rmSync(dir, { recursive: true });
});

test("an existing sample admin gets the sample password back", async () => {
  const calls: unknown[][] = [];
  const db = {
    auth: {
      admin: {
        createUser: async () => ({
          data: { user: null },
          error: { code: "email_exists", message: "exists" },
        }),
        listUsers: async () => ({
          data: { users: [{ id: "u1", email: SAMPLE_ADMIN.email }] },
          error: null,
        }),
        updateUserById: async (...args: unknown[]) => {
          calls.push(args);
          return { data: {}, error: null };
        },
      },
    },
    from: () => ({ upsert: async () => ({ error: null }) }),
  };
  await ensureSampleAdminIn(db as never);
  assert.deepEqual(calls, [
    ["u1", { password: SAMPLE_ADMIN.password, email_confirm: true }],
  ]);
});
