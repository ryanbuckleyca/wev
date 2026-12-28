/**
 * Back up both databases. Nothing is overwritten unless the whole backup worked.
 *
 *   npm run backup          both
 *   npm run backup:local    everything in the main local database -> backups/local/,
 *                           and the tables wev-data reads -> backup_public_*.json
 *   npm run backup:prod     every public prod table -> backups/prod/
 *   npm run backup:check    restore the newest local backup into wev-test,
 *                           compare every table, then undo the restore
 *
 * Set BACKUP_COPY_DIR in .env to also copy each backup off this computer.
 */
import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { createClient, type SupabaseClient } from "@supabase/supabase-js";
import { parse } from "dotenv";
import { findRepoRoot, loadProductionEnvOnly } from "../scripts/parse-env";
import { publicTables, tableKey } from "./src/backup-tables";
import {
  afterKeyFilter,
  readWholeTable,
  type TableSource,
} from "./src/table-reader";
import {
  dumpDatabase,
  exportTable,
  listDumps,
  MAIN_CONTAINER,
  readManifest,
  restoreDump,
  manifestPath,
  TEST_CONTAINER,
} from "./src/local-dump";
import {
  getSupabaseScriptConfig,
  PROD_SCRIPT_CONFIG,
} from "./src/script-config";

const ROOT = findRepoRoot(__dirname);
const BACKUPS = path.join(ROOT, "supabase", "backups");
const LOCAL_DIR = path.join(BACKUPS, "local");
const PROD_DIR = path.join(BACKUPS, "prod");
/** Dated backups kept on this computer, for each database. */
const KEEP = 10;
const PAGE = 1000;
/** Read as JSON by the wev-data reports and by seeding. */
const JSON_TABLES = [
  "jobs",
  "organizations",
  "organization_assessment_evidence",
  "sources",
  "job_sightings",
  "esco_skills",
];

/** Sorts by time; the suffix keeps two backups in the same second apart. */
function stamp(): string {
  const time = new Date().toISOString().slice(0, 19).replace(/[-:]/g, "");
  return `${time}-${randomBytes(3).toString("hex")}`;
}

function copyOffComputer(files: string[]): void {
  const envFile = path.join(ROOT, ".env");
  const dir =
    process.env.BACKUP_COPY_DIR ||
    (fs.existsSync(envFile) &&
      parse(fs.readFileSync(envFile)).BACKUP_COPY_DIR) ||
    "";
  if (!dir) {
    console.warn(
      "⚠️  BACKUP_COPY_DIR is not set, so this backup exists only on this computer.",
    );
    return;
  }
  fs.mkdirSync(dir, { recursive: true });
  for (const file of files) {
    fs.copyFileSync(file, path.join(dir, path.basename(file)));
  }
  console.log(`✅ Copied to ${dir}`);
}

function removeOldest(files: string[]): void {
  for (const file of files.slice(0, -KEEP)) {
    fs.rmSync(file, { force: true });
    fs.rmSync(manifestPath(file), { force: true });
  }
}

async function backupLocal(prune = true): Promise<string> {
  const file = path.join(LOCAL_DIR, `wev-${stamp()}.dump`);
  console.log("▶ Backing up the local database...");
  const manifest = await dumpDatabase(MAIN_CONTAINER, file);
  for (const [table, { rows }] of Object.entries(manifest)) {
    console.log(`  ${table}: ${rows}`);
  }
  console.log(`✅ ${path.relative(ROOT, file)}`);
  for (const table of JSON_TABLES) {
    exportTable(
      MAIN_CONTAINER,
      table,
      tableKey(table),
      path.join(BACKUPS, `backup_public_${table}.json`),
    );
  }
  copyOffComputer([file, manifestPath(file)]);
  if (prune) removeOldest(listDumps(LOCAL_DIR));
  return file;
}

async function backupProd(): Promise<void> {
  loadProductionEnvOnly(ROOT);
  const { url, secretKey } = getSupabaseScriptConfig(
    "backup.ts",
    PROD_SCRIPT_CONFIG,
  );
  const supabase = createClient(url, secretKey, {
    auth: { persistSession: false },
  });
  console.log("▶ Backing up prod...");
  fs.mkdirSync(BACKUPS, { recursive: true });
  const partial = fs.mkdtempSync(path.join(BACKUPS, ".prod-partial-"));
  try {
    await exportProd(supabase, partial);
  } finally {
    fs.rmSync(partial, { recursive: true, force: true });
  }
}

function prodTable(supabase: SupabaseClient, table: string): TableSource {
  const key = tableKey(table);
  return {
    async count() {
      const { count, error } = await supabase
        .from(table)
        .select("*", { count: "exact", head: true });
      if (error) throw new Error(error.message);
      return count ?? 0;
    },
    async page(after) {
      let query = supabase.from(table).select("*");
      if (after) query = query.or(afterKeyFilter(key, after));
      for (const column of key) query = query.order(column);
      const { data, error } = await query.limit(PAGE);
      if (error) throw new Error(error.message);
      return data;
    },
  };
}

async function exportProd(
  supabase: SupabaseClient,
  partial: string,
): Promise<void> {
  const written: string[] = [];
  for (const table of publicTables(path.join(ROOT, "supabase/migrations"))) {
    // Not a HEAD request: its error would have no code to tell this apart.
    const { error: missing } = await supabase
      .from(table)
      .select("*")
      .limit(1);
    if (missing?.code === "PGRST205") {
      console.log(`  ${table}: not in prod yet, skipped`);
      continue;
    }
    if (missing) throw new Error(`${table}: ${missing.message}`);

    // The match queue drains while we read; every other table must be complete.
    const rows = await readWholeTable(prodTable(supabase, table), {
      changing: table === "job_match_recalc_queue",
    }).catch((error: Error) => {
      throw new Error(`${table}: ${error.message}`);
    });
    const name = `backup_public_${table}.json`;
    fs.writeFileSync(path.join(partial, name), JSON.stringify(rows, null, 2));
    written.push(name);
    console.log(`  ${table}: ${rows.length}`);
  }

  fs.mkdirSync(PROD_DIR, { recursive: true });
  const archive = path.join(PROD_DIR, `prod-${stamp()}.tar.gz`);
  // Written in the partial folder, which is removed whatever happens, and only
  // then given its name: a failed archive never counts as a backup.
  const building = path.join(partial, ".archive.tar.gz");
  execFileSync("tar", ["-czf", building, "-C", partial, ...written]);
  fs.renameSync(building, archive);
  console.log(`✅ ${path.relative(ROOT, archive)} (${written.length} tables)`);
  copyOffComputer([archive]);
  removeOldest(
    fs
      .readdirSync(PROD_DIR)
      .filter((name) => /^prod-.*\.tar\.gz$/.test(name))
      .sort()
      .map((name) => path.join(PROD_DIR, name)),
  );
}

async function checkLatest(): Promise<void> {
  const file = listDumps(LOCAL_DIR).at(-1);
  if (!file) throw new Error("No local backup yet. Run: npm run backup:local");
  console.log(`▶ Restoring ${path.basename(file)} into wev-test...`);
  // Undone afterwards, so main's data never stays in the sample database.
  await restoreDump(TEST_CONTAINER, file, { commit: false });
  console.log(
    `✅ All ${Object.keys(readManifest(file)).length} tables restored with identical rows.`,
  );
}

async function main(): Promise<void> {
  const args = process.argv.slice(2);
  const target = args.find((arg) => !arg.startsWith("--")) ?? "all";
  if (!["all", "local", "prod", "check"].includes(target)) {
    throw new Error("Usage: backup.ts [local | prod | check]");
  }
  if (target === "check") return checkLatest();
  // restore passes --no-prune, so the dump it is about to load stays.
  if (target !== "prod") await backupLocal(!args.includes("--no-prune"));
  if (target !== "local") await backupProd();
}

main().catch((error: unknown) => {
  console.error(`❌ ${error instanceof Error ? error.message : error}`);
  process.exit(1);
});
