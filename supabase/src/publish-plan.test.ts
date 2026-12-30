import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import {
  editedSincePublish,
  expectedDigest,
  expectedRows,
  planTable,
  prodLookalike,
  removalProblem,
  rowsBefore,
  untilAnswered,
  withoutCascaded,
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
      { same: "1", edited: "1", deleted: "1" },
    ),
    ["edited", "added", "deleted"],
  );
});

test("rows a publish committed before main recorded it are not edits", () => {
  assert.deepEqual(
    editedSincePublish(
      { changed: "1", removed: "1" },
      { changed: "2", added: "1" },
      { changed: "2", added: "1" },
    ),
    [],
  );
});

test("rows only the target has, which publishing keeps, are not edits", () => {
  const plan = planTable("scrape_runs", { a: "1" }, { a: "1", run: "new" });
  assert.deepEqual(plan.extra, ["run"]);
  assert.deepEqual(
    editedSincePublish(
      { a: "1" },
      { a: "1", run: "new" },
      { a: "1" },
      plan.extra,
    ),
    [],
  );
});

test("expects the target to hash like main plus the rows it keeps", () => {
  const md5 = (text: string) => createHash("md5").update(text).digest("hex");
  assert.equal(expectedDigest({}, {}, []), md5(""));
  assert.equal(
    expectedDigest({ b: "2", a: "1", B: "3" }, { a: "x", c: "4" }, ["c"]),
    md5("B:3,a:1,b:2,c:4"),
  );
});

test("the baseline is what was published, and apply checks the rows it replaces", () => {
  const main = { a: "1", b: "2" };
  const target = { b: "old", c: "3", d: "kept" };
  const plan = {
    table: "x",
    add: ["a"],
    change: ["b"],
    remove: ["c"],
    extra: ["d"],
  };
  assert.deepEqual(expectedRows(main, target, plan.extra), {
    a: "1",
    b: "2",
    d: "kept",
  });
  assert.deepEqual(rowsBefore(plan, target), { a: null, b: "old", c: "3" });
});

test("does not send the details of removed jobs, which go with the job", () => {
  const plans = [
    planTable("jobs", { kept: "1" }, { kept: "1", gone: "1" }),
    planTable("job_skills", {}, { "kept|a": "1", "gone|a": "1" }),
    planTable("job_locations", { "kept|x": "1" }, { "gone|x": "1" }),
    planTable("job_sightings", {}, { "https://gone.example": "1" }),
  ];
  assert.deepEqual(
    withoutCascaded(plans).map(({ table, add, remove }) => ({
      table,
      add,
      remove,
    })),
    [
      { table: "jobs", add: [], remove: ["gone"] },
      { table: "job_skills", add: [], remove: ["kept|a"] },
      { table: "job_locations", add: ["kept|x"], remove: [] },
      // Keyed by link, not job, so these are still sent.
      { table: "job_sightings", add: [], remove: ["https://gone.example"] },
    ],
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

  // An error with an empty message is still an error, never a success.
  calls = 0;
  const emptyThenDone = [{ status: 504, error: "" }, { status: 200 }];
  await untilAnswered(async () => emptyThenDone[calls++], { waitMs: 0 });
  assert.equal(calls, 2);
  await assert.rejects(
    untilAnswered(async () => ({ status: 500, error: "" })),
    /HTTP 500/,
  );
  await assert.rejects(
    untilAnswered(async () => ({ status: 401 })),
    /HTTP 401/,
  );

  const silent = async () => ({ status: 504, error: "timeout" });
  await assert.rejects(
    untilAnswered(silent, { limitMs: 0, waitMs: 0 }),
    /No answer from the database/,
  );
});

test("refuses staging settings that point at prod", () => {
  const prod = "https://prodref.supabase.co";
  assert.match(
    prodLookalike("staging", "https://PRODREF.supabase.co/", prod) ?? "",
    /point at prod/,
  );
  assert.equal(
    prodLookalike("staging", "https://stagingref.supabase.co", prod),
    null,
  );
  assert.equal(prodLookalike("prod", prod, prod), null);
  assert.equal(prodLookalike("staging", prod, undefined), null);
});
