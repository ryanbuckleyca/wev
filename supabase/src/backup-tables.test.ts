import assert from "node:assert/strict";
import path from "node:path";
import { test } from "node:test";
import { publicTables, publicTablesFromSql, tableKey } from "./backup-tables";
import { compareManifests } from "./local-dump";

test("finds tables however the migration writes them", () => {
  assert.deepEqual(
    publicTablesFromSql([
      'CREATE TABLE IF NOT EXISTS "public"."a" (',
      "create table public.b (\nCREATE TABLE IF NOT EXISTS c (",
      "create table if not exists private.hidden (",
      "drop table if exists public.b;",
    ]),
    ["a", "c"],
  );
});

test("covers the tables earlier backups missed", () => {
  const tables = publicTables(path.join(__dirname, "../migrations"));
  for (const table of [
    "organization_assessment_evidence",
    "profile_skills",
    "social_handles",
    "job_skills",
    "bookmarks",
  ]) {
    assert.ok(tables.includes(table), `${table} is missing`);
  }
});

test("publish tables are paged by their own keys", () => {
  assert.deepEqual(tableKey("publish_changes"), [
    "batch",
    "table_name",
    "row_key",
  ]);
  assert.deepEqual(tableKey("publish_state"), ["target", "table_name"]);
  assert.deepEqual(tableKey("publish_baseline"), ["table_name"]);
});

test("a restore check fails on changed, missing or absent tables", () => {
  const good = { "public.jobs": { rows: 2, hash: "9" } };
  assert.deepEqual(compareManifests(good, good), []);
  assert.deepEqual(
    compareManifests(good, { "public.jobs": { rows: 2, hash: "8" } }),
    ["public.jobs"],
  );
  assert.deepEqual(compareManifests(good, {}), ["public.jobs"]);
  assert.throws(() => compareManifests({}, good), /no tables/);
});
