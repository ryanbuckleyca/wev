import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { test } from "node:test";
import { ACCOUNT_TABLES, danglingReferencesSql, untilFed } from "./local-dump";

function fakeChild() {
  const child = Object.assign(new EventEmitter(), {
    killed: false,
    kill() {
      child.killed = true;
      return true;
    },
  });
  return child;
}

test("a restore fails instead of hanging when psql stops first", async () => {
  const child = fakeChild();
  const never = new Promise<never>(() => {});
  // pg_restore never exits on its own: it is blocked on a full pipe.
  await assert.rejects(
    untilFed(child, Promise.resolve(1), "pg_restore"),
    /psql exited while it was loading/,
  );
  assert.equal(child.killed, true);

  // Once loaded, psql stopping later (the session closing) changes nothing.
  const done = fakeChild();
  let stop = () => {};
  const stopsLater = new Promise<void>((resolve) => (stop = resolve));
  const finished = untilFed(done, stopsLater, "pg_restore");
  done.emit("close", 0);
  await finished;
  stop();
  await new Promise((resolve) => setImmediate(resolve));
  assert.equal(done.killed, false);

  const failed = fakeChild();
  const failing = untilFed(failed, never, "pg_restore");
  failed.emit("close", 1);
  await assert.rejects(failing, /pg_restore failed/);
});

test("kept tables' references are checked", () => {
  const sql = danglingReferencesSql(["public.profile_skills"]);
  assert.match(sql, /c\.conrelid in \('public\.profile_skills'::regclass\)/);
  assert.match(sql, /raise exception/);
});

test("a restore keeps sign-in attempt limits with the accounts", () => {
  assert.ok(ACCOUNT_TABLES.includes("public.request_logs"));
});
