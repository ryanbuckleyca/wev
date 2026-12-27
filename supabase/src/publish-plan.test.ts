import assert from "node:assert/strict";
import { test } from "node:test";
import {
  editedSincePublish,
  planTable,
  removalProblem,
  untilAnswered,
} from "./publish-plan";

test("plans additions, changes and removals", () => {
  assert.deepEqual(
    planTable("jobs", { a: "1", b: "2", c: "3" }, { b: "2", c: "x", d: "4" }),
    { table: "jobs", add: ["a"], change: ["c"], remove: ["d"], extra: [] },
  );
});

test("never removes sources, skills or scrape runs", () => {
  const plan = planTable("sources", {}, { old: "1" });
  assert.deepEqual(plan.remove, []);
  assert.deepEqual(plan.extra, ["old"]);
});

test("notices rows edited, added or deleted on the target", () => {
  assert.deepEqual(
    editedSincePublish(
      { same: "1", edited: "1", deleted: "1" },
      { same: "1", edited: "2", added: "1" },
    ),
    ["edited", "added", "deleted"],
  );
});

test("large removals need the exact numbers confirmed", () => {
  const plans = [
    planTable("jobs", {}, { a: "1", b: "1" }),
    planTable("organizations", { x: "1" }, { x: "1" }),
  ];
  const rows = { jobs: 2, organizations: 1 };
  assert.match(removalProblem(plans, rows, undefined) ?? "", /--remove 2,0/);
  assert.match(removalProblem(plans, rows, "3,0") ?? "", /--remove 2,0/);
  assert.equal(removalProblem(plans, rows, "2,0"), null);
  assert.equal(removalProblem(plans, { jobs: 100 }, undefined), null);
  // Jobs that only became too old do not need confirming.
  assert.equal(removalProblem(plans, rows, undefined, 2), null);
});

test("asks again after a gateway timeout, but not after a real error", async () => {
  const answers = [
    { status: 504, error: "upstream request timeout" },
    { status: 0, error: "fetch failed" },
    { status: 500, error: "lock timeout", code: "55P03" },
    { status: 200 },
  ];
  let calls = 0;
  await untilAnswered(async () => answers[calls++], { waitMs: 0 });
  assert.equal(calls, 4);

  calls = 0;
  const refused = async () => {
    calls++;
    return { status: 400, error: "does not match" };
  };
  await assert.rejects(untilAnswered(refused), /does not match/);
  assert.equal(calls, 1);

  const silent = async () => ({ status: 504, error: "timeout" });
  await assert.rejects(
    untilAnswered(silent, { limitMs: 0, waitMs: 0 }),
    /No answer from the database/,
  );
});
