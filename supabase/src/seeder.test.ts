import assert from "node:assert/strict";
import { test } from "node:test";
import { advanceIdCounters } from "./seeder";

test("advanceIdCounters asks the database to move the id counters", async () => {
  const calls: string[] = [];
  const client = {
    rpc: async (name: string) => {
      calls.push(name);
      return { data: null, error: null };
    },
  };
  await advanceIdCounters(client as never);
  assert.deepEqual(calls, ["reset_restore_identity_sequences"]);
});

test("advanceIdCounters stops the seed when the database call fails", async () => {
  const client = {
    rpc: async () => ({ data: null, error: { message: "permission denied" } }),
  };
  await assert.rejects(advanceIdCounters(client as never), /permission denied/);
});
