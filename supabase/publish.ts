/**
 * Publish: make a target match main's SSE organizations and their jobs from the
 * last 6 weeks that are still open, with the same IDs. User data is never touched.
 *
 *   npm run publish:prod -- --dry-run     show what would change
 *   npm run publish:prod                  back up prod, then publish
 *
 *   --env staging|test      another target (npm run publish:staging)
 *   --remove <jobs>,<orgs>  confirm a large removal, with the exact numbers
 *   --overwrite-edits       replace edits made on the target since the last
 *                           publish (make the same edit locally first)
 */
import { spawn } from "node:child_process";
import { once } from "node:events";
import { randomUUID } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import * as readline from "node:readline/promises";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { parse } from "dotenv";
import { findRepoRoot } from "../scripts/parse-env";
import {
  type Answer,
  editedSincePublish,
  expectedDigest,
  rowsBefore,
  type Fingerprints,
  planTable,
  prodLookalike,
  PUBLISHED_TABLES,
  removalProblem,
  type RowHashes,
  type TablePlan,
  untilAnswered,
  withoutCascaded,
} from "./src/publish-plan";
import { isLocalDatabaseUrl, isTestDatabaseUrl } from "./src/test-database";

const ROOT = findRepoRoot(__dirname);
const TARGETS = ["prod", "staging", "test"] as const;
type Target = (typeof TARGETS)[number];
const TABLES = Object.keys(PUBLISHED_TABLES);
/** Rows per upload: few where rows carry long texts or embeddings. */
const CHUNK = 100;
const SMALL_ROW_CHUNK = 2000;
const SMALL_ROW_TABLES = [
  "job_sightings",
  "job_skills",
  "job_skill_phrases",
  "places",
  "job_locations",
];

type Options = {
  target: Target;
  dryRun: boolean;
  remove?: string;
  overwriteEdits: boolean;
};

function parseOptions(argv: string[]): Options {
  const value = (flag: string) => {
    const index = argv.indexOf(flag);
    return index >= 0 ? argv[index + 1] : undefined;
  };
  const target = value("--env") as Target | undefined;
  if (!target || !TARGETS.includes(target)) {
    throw new Error(`Use --env with one of: ${TARGETS.join(", ")}`);
  }
  return {
    target,
    dryRun: argv.includes("--dry-run"),
    remove: value("--remove"),
    overwriteEdits: argv.includes("--overwrite-edits"),
  };
}

function connect(env: Record<string, string | undefined>, name: string) {
  const url = env.SUPABASE_URL?.trim();
  const key = env.SUPABASE_SECRET_KEY?.trim();
  if (!url || !key) {
    throw new Error(`${name}: SUPABASE_URL or SUPABASE_SECRET_KEY is missing`);
  }
  return {
    url,
    db: createClient(url, key, { auth: { persistSession: false } }),
  };
}

function readEnvFile(name: string): Record<string, string> {
  const file = path.join(ROOT, name);
  if (!fs.existsSync(file)) throw new Error(`${name} not found`);
  return parse(fs.readFileSync(file));
}

function connectMain() {
  const main = connect(readEnvFile(".env"), "Main");
  if (!isLocalDatabaseUrl(main.url) || isTestDatabaseUrl(main.url, {})) {
    throw new Error("SUPABASE_URL in .env must be the main local database");
  }
  return main;
}

function connectTarget(target: Target) {
  // `test` gets its URL and key from scripts/test-db.ts.
  const env =
    target === "test"
      ? process.env
      : readEnvFile(`.env.${target === "prod" ? "production" : target}`);
  const connection = connect(env, target);
  const valid =
    target === "test"
      ? isTestDatabaseUrl(connection.url, {})
      : !isLocalDatabaseUrl(connection.url);
  if (!valid)
    throw new Error(`${connection.url} is not the ${target} database`);
  // A label is not enough: staging settings holding prod's address and key
  // would publish to prod without its YES or its backup.
  const prodFile = path.join(ROOT, ".env.production");
  const prodUrl = fs.existsSync(prodFile)
    ? parse(fs.readFileSync(prodFile)).SUPABASE_URL
    : undefined;
  const problem = prodLookalike(target, connection.url, prodUrl);
  if (problem) throw new Error(problem);
  return connection;
}

async function rpc<T>(
  db: SupabaseClient,
  name: string,
  args: Record<string, unknown>,
): Promise<T> {
  const { data, error } = await db.rpc(name, args);
  if (error?.code === "PGRST202") {
    throw new Error(`${name} is missing. Apply the migrations there first.`);
  }
  if (error) throw new Error(`${name}: ${error.message}`);
  return data as T;
}

const fingerprints = (db: SupabaseClient, table: string, sseOnly: boolean) =>
  rpc<Fingerprints>(db, "publish_fingerprints", {
    p_table: table,
    p_sse_only: sseOnly,
  });

function chunks<T>(items: T[], size: number): T[][] {
  const result: T[][] = [];
  for (let i = 0; i < items.length; i += size) {
    result.push(items.slice(i, i + size));
  }
  return result;
}

/** Names of the first few jobs or organizations; other tables follow those. */
async function describeRows(
  databases: SupabaseClient[],
  table: string,
  keys: string[],
): Promise<string> {
  if (table !== "jobs" && table !== "organizations") return "";
  const names = new Map<string, string>();
  for (const db of databases) {
    const { data } = await db
      .from(table)
      .select(table === "jobs" ? "id, job_title, organization" : "id, name")
      .in("id", keys.slice(0, 10));
    for (const row of (data ?? []) as unknown as Record<string, unknown>[]) {
      names.set(
        String(row.id),
        table === "jobs"
          ? `${row.job_title} (${row.organization})`
          : String(row.name),
      );
    }
  }
  return `: ${keys
    .slice(0, 10)
    .map((key) => `${names.get(key) ?? "?"} [${key}]`)
    .join("; ")}`;
}

function printPlan(plans: TablePlan[]): void {
  console.table(
    Object.fromEntries(
      plans.map(({ table, add, change, remove }) => [
        table,
        { add: add.length, change: change.length, remove: remove.length },
      ]),
    ),
  );
  for (const { table, extra } of plans) {
    if (extra.length > 0) {
      console.log(`  ${table}: ${extra.length} only on the target, left there`);
    }
  }
}

async function reportBookmarks(
  db: SupabaseClient,
  target: Target,
  removedJobs: string[],
) {
  // job_title is where a bookmark keeps the title of a removed job. Without that
  // column, removing jobs would lose the bookmarks.
  const { error } = await db.from("bookmarks").select("job_title").limit(1);
  if (error?.code === "42703") {
    throw new Error(
      `Bookmarks there cannot keep expired jobs yet. Run: npm run migrate:${target}`,
    );
  }
  if (error) throw new Error(`bookmarks: ${error.message}`);
  let affected = 0;
  for (const ids of chunks(removedJobs, CHUNK)) {
    const { count, error } = await db
      .from("bookmarks")
      .select("job_id", { count: "exact", head: true })
      .in("job_id", ids);
    if (error) throw new Error(`bookmarks: ${error.message}`);
    affected += count ?? 0;
  }
  console.log(`Bookmarks that become an expired listing: ${affected}`);
}

async function upload(
  main: SupabaseClient,
  target: SupabaseClient,
  batch: string,
  plans: TablePlan[],
): Promise<void> {
  const send = async (rows: Record<string, unknown>[]) => {
    const { error } = await target.from("publish_changes").insert(rows);
    if (error) throw new Error(`Uploading changes: ${error.message}`);
  };
  for (const { table, add, change, remove } of plans) {
    const size = SMALL_ROW_TABLES.includes(table) ? SMALL_ROW_CHUNK : CHUNK;
    for (const keys of chunks([...add, ...change], size)) {
      const docs = await rpc<Record<string, unknown>>(main, "publish_docs", {
        p_table: table,
        p_keys: keys,
      });
      await send(
        keys.map((key) => {
          if (!docs[key])
            throw new Error(`${table} ${key} disappeared locally`);
          return { batch, table_name: table, row_key: key, doc: docs[key] };
        }),
      );
    }
    for (const keys of chunks(remove, 1000)) {
      await send(
        keys.map((key) => ({
          batch,
          table_name: table,
          row_key: key,
          doc: null,
        })),
      );
    }
  }
}

/**
 * How many of these jobs main still has, SSE, with a readable date, and only
 * left out for being closed or older than 6 weeks: routine, not a removal.
 */
async function countExpired(
  main: SupabaseClient,
  removedJobs: string[],
): Promise<number> {
  let expired = 0;
  for (const ids of chunks(removedJobs, CHUNK)) {
    expired += await rpc<number>(main, "publish_expired_jobs", { p_ids: ids });
  }
  return expired;
}

/** What main recorded after a publish, before targets recorded it themselves. */
async function legacyBaseline(
  main: SupabaseClient,
  target: Target,
  table: string,
): Promise<RowHashes | undefined> {
  const { data, error } = await main
    .from("publish_state")
    .select("row_hashes")
    .eq("target", target)
    .eq("table_name", table)
    .maybeSingle();
  if (error) throw new Error(`publish_state: ${error.message}`);
  return (data?.row_hashes as RowHashes | undefined) ?? undefined;
}

/** What the last publish left on the target, by table, as the target recorded it. */
async function readBaseline(
  target: SupabaseClient,
): Promise<Record<string, RowHashes>> {
  const { data, error } = await target
    .from("publish_baseline")
    .select("table_name, row_hashes");
  if (error?.code === "42P01" || error?.code === "PGRST205") {
    throw new Error(
      "publish_baseline is missing. Apply the migrations there first.",
    );
  }
  if (error) throw new Error(`publish_baseline: ${error.message}`);
  return Object.fromEntries(
    (data ?? []).map((row) => [row.table_name, row.row_hashes as RowHashes]),
  );
}

/**
 * Apply the batch. A hosted gateway can stop waiting before the database is
 * done, so ask again until there is a real answer: a repeat waits for the one
 * still running, and once that has succeeded it only checks the result.
 */
async function apply(
  target: SupabaseClient,
  batch: string,
  expected: Record<string, string>,
  before: Record<string, Record<string, string | null>>,
): Promise<void> {
  const started = Date.now();
  await untilAnswered(async (): Promise<Answer> => {
    const { error, status } = await target.rpc("apply_publish", {
      p_batch: batch,
      p_expected: expected,
      p_before: before,
    });
    return {
      status,
      error: error ? error.message || `HTTP ${status}` : undefined,
      code: error?.code,
    };
  });
  console.log(`  took ${Math.round((Date.now() - started) / 1000)}s`);
}

async function confirm(target: Target): Promise<void> {
  if (target !== "prod" || process.env.CONFIRM_PROD_RUN === "YES") return;
  if (!process.stdin.isTTY) {
    throw new Error("Publishing to prod needs a terminal, to confirm with YES");
  }
  const prompt = readline.createInterface(process.stdin, process.stderr);
  const answer = await prompt.question("⚠️  Publish to PROD? Type YES: ");
  prompt.close();
  if (answer !== "YES") throw new Error("Cancelled; nothing was changed");
}

async function main(): Promise<void> {
  const options = parseOptions(process.argv.slice(2));
  const { target } = options;
  const { db: mainDb } = connectMain();
  const { db: targetDb, url } = connectTarget(target);
  console.log(`▶ Comparing main (SSE only) with ${target}: ${url}`);

  const plans: TablePlan[] = [];
  const expected: Record<string, string> = {};
  const remoteRows: Record<string, RowHashes> = {};
  const targetRows: Record<string, number> = {};
  const edits: string[] = [];
  const baseline = await readBaseline(targetDb);
  for (const table of TABLES) {
    const local = await fingerprints(mainDb, table, true);
    const remote = await fingerprints(targetDb, table, false);
    const different = [
      ...local.columns.filter((column) => !remote.columns.includes(column)),
      ...remote.columns.filter((column) => !local.columns.includes(column)),
    ];
    if (different.length > 0) {
      throw new Error(
        `${table} has different columns on ${target} (${different.join(", ")}). Run: npm run migrate:${target}`,
      );
    }
    const plan = planTable(table, local.rows, remote.rows);
    plans.push(plan);
    targetRows[table] = Object.keys(remote.rows).length;
    expected[table] = expectedDigest(local.rows, remote.rows, plan.extra);
    remoteRows[table] = remote.rows;
    if (plan.extra.length === 0 && expected[table] !== local.digest) {
      throw new Error(`${table}: the expected digest does not match main's`);
    }

    // Targets published before the record moved there: main's older one.
    const lastPublished =
      baseline[table] ?? (await legacyBaseline(mainDb, target, table));
    if (!lastPublished) continue;
    const edited = editedSincePublish(
      lastPublished,
      remote.rows,
      local.rows,
      plan.extra,
    );
    if (edited.length > 0) {
      const names = await describeRows([mainDb, targetDb], table, edited);
      edits.push(`${edited.length} ${table}${names}`);
    }
  }
  printPlan(plans);
  const jobs = plans.find((plan) => plan.table === "jobs");
  const removedJobs = jobs?.remove ?? [];
  const expired = await countExpired(mainDb, removedJobs);
  console.log(
    `Of the ${removedJobs.length} removed jobs, ${expired} are closed or older than 6 weeks; main keeps them.`,
  );
  await reportBookmarks(targetDb, target, removedJobs);

  if (edits.length > 0) {
    console.log(`⚠️  Edited on ${target} since the last publish:`);
    for (const line of edits) console.log(`  ${line}`);
  }
  const removal = removalProblem(plans, targetRows, options.remove, expired);
  if (options.dryRun) {
    if (removal) console.log(removal);
    console.log("Dry run: nothing was changed.");
    return;
  }
  if (edits.length > 0 && !options.overwriteEdits) {
    throw new Error(
      "Make those edits in main, then publish with --overwrite-edits. Nothing was changed.",
    );
  }
  if (removal) throw new Error(`${removal}\nNothing was changed.`);

  const changes = withoutCascaded(plans);
  const before = Object.fromEntries(
    changes.map((plan) => [
      plan.table,
      rowsBefore(plan, remoteRows[plan.table]),
    ]),
  );
  const total = changes.reduce(
    (sum, plan) =>
      sum + plan.add.length + plan.change.length + plan.remove.length,
    0,
  );
  if (total > 0) {
    await confirm(target);
    if (target === "prod") {
      // Not spawnSync: that blocks this process, so it misses the databases
      // closing idle connections and the first request after it fails.
      const backup = spawn("npm", ["run", "backup:prod"], {
        cwd: ROOT,
        stdio: "inherit",
      });
      const [status] = await once(backup, "close");
      if (status !== 0)
        throw new Error("The prod backup failed; nothing was published");
    }
  }
  // Even with nothing to change, apply checks the result and records it on the
  // target, so the next publish compares with what is there now.
  const batch = randomUUID();
  try {
    if (total > 0) {
      console.log(`▶ Uploading ${total} changes...`);
      await upload(mainDb, targetDb, batch, changes);
    }
    console.log("▶ Applying them in one transaction...");
    await apply(targetDb, batch, expected, before);
  } catch (error) {
    // Also stops an apply that is still running: without its changes the
    // result cannot match, so it rolls back.
    await targetDb.from("publish_changes").delete().eq("batch", batch);
    throw error;
  }

  console.log(
    total > 0
      ? `✅ Published. ${target} now matches main's SSE jobs and organizations.`
      : `✅ ${target} already matches main's SSE jobs and organizations.`,
  );
}

main().catch((error: unknown) => {
  console.error(`❌ ${error instanceof Error ? error.message : error}`);
  process.exit(1);
});
