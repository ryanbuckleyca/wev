/**
 * Full dumps of a local database, and restoring them.
 *
 * A dump is a pg_dump file plus a manifest (`<file>.json`) with the row count
 * and a content hash of every table, so a restore can be checked against it.
 */
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

export const MAIN_CONTAINER = "supabase_db_wev";
export const TEST_CONTAINER = "supabase_db_wev-test";

const DUMP_SCHEMAS = ["public", "private", "supabase_migrations"];
/** Emptied in the background by a cron job, so its rows are never compared. */
const VOLATILE_TABLES = new Set(["public.job_match_recalc_queue"]);

export type TableFingerprint = { rows: number; hash: string };
export type Manifest = Record<string, TableFingerprint>;

function dockerArgs(container: string, args: string[]): string[] {
  return ["exec", "-i", container, ...args];
}

function query(container: string, sql: string): string[] {
  const out = execFileSync(
    "docker",
    dockerArgs(container, ["psql", "-U", "postgres", "-At", "-c", sql]),
    { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 },
  );
  return out.split("\n").filter(Boolean);
}

/** Tables a restore replaces: everything but the migration history. */
export function dataTables(container: string): string[] {
  return query(
    container,
    `select format('%I.%I', table_schema, table_name)
       from information_schema.tables
      where table_type = 'BASE TABLE' and table_schema in ('public', 'private')
      order by 1`,
  );
}

export function fingerprint(container: string): Manifest {
  const manifest: Manifest = {};
  for (const table of dataTables(container)) {
    if (VOLATILE_TABLES.has(table)) continue;
    const [row] = query(
      container,
      `select count(*) || '|' || coalesce(sum(hashtextextended(t::text, 0)::numeric), 0) from ${table} t`,
    );
    const [rows, hash] = row.split("|");
    manifest[table] = { rows: Number(rows), hash };
  }
  return manifest;
}

/** Tables whose rows differ between two manifests. */
export function compareManifests(expected: Manifest, actual: Manifest) {
  const tables = Object.keys(expected);
  if (tables.length === 0) throw new Error("The manifest lists no tables.");
  return tables.filter(
    (table) =>
      expected[table].rows !== actual[table]?.rows ||
      expected[table].hash !== actual[table]?.hash,
  );
}

export function manifestPath(dumpFile: string): string {
  return `${dumpFile}.json`;
}

export function readManifest(dumpFile: string): Manifest {
  return JSON.parse(fs.readFileSync(manifestPath(dumpFile), "utf8"));
}

export function dumpDatabase(container: string, dumpFile: string): Manifest {
  fs.mkdirSync(path.dirname(dumpFile), { recursive: true });
  const partial = `${dumpFile}.partial`;
  const out = fs.openSync(partial, "w");
  const result = spawnSync(
    "docker",
    dockerArgs(container, [
      "pg_dump",
      "-U",
      "postgres",
      "-d",
      "postgres",
      "-Fc",
      ...DUMP_SCHEMAS.flatMap((schema) => ["-n", schema]),
    ]),
    { stdio: ["ignore", out, "inherit"] },
  );
  fs.closeSync(out);
  if (result.status !== 0) {
    fs.rmSync(partial, { force: true });
    throw new Error(`pg_dump of ${container} failed`);
  }
  const manifest = fingerprint(container);
  fs.writeFileSync(manifestPath(dumpFile), JSON.stringify(manifest, null, 2));
  fs.renameSync(partial, dumpFile);
  return manifest;
}

/**
 * Replace all data in `container` with the dump, in one transaction: any
 * error leaves the database as it was. The target needs the same migrations.
 * Triggers and foreign-key checks are off while loading, since the dump is
 * already consistent.
 */
export function restoreDump(container: string, dumpFile: string): void {
  const tables = dataTables(container).join(", ");
  // psql ignores --single-transaction on stdin, so the transaction is spelled
  // out: commit is only sent when pg_restore finished, and psql rolls back an
  // open transaction when its input ends.
  const command = `set -eo pipefail
{
  echo "begin; set local session_replication_role = replica; truncate ${tables};"
  docker exec -i ${container} pg_restore --data-only -n public -n private -f - < "$DUMP_FILE" && echo "commit;"
} | docker exec -i ${container} psql -U postgres -q -o /dev/null -v ON_ERROR_STOP=1`;
  const result = spawnSync("bash", ["-c", command], {
    stdio: ["ignore", "inherit", "inherit"],
    env: { ...process.env, DUMP_FILE: dumpFile },
  });
  if (result.status !== 0) {
    throw new Error(`Restoring into ${container} failed; nothing was changed.`);
  }
}

/** Write a table as a JSON array, in the format the API returns. */
export function exportTable(
  container: string,
  table: string,
  orderBy: string[],
  file: string,
): void {
  const partial = `${file}.partial`;
  const command = `set -o pipefail
{
  echo '['
  docker exec ${container} psql -U postgres -At -v ON_ERROR_STOP=1 \
    -c 'select to_json(t) from public."${table}" t order by ${orderBy.join(", ")}' | sed '$!s/$/,/'
  status=$?
  echo ']'
  exit $status
} > "$OUT_FILE"`;
  const result = spawnSync("bash", ["-c", command], {
    stdio: ["ignore", "inherit", "inherit"],
    env: { ...process.env, OUT_FILE: partial },
  });
  if (result.status !== 0) throw new Error(`Exporting ${table} failed`);
  fs.renameSync(partial, file);
}

export function listDumps(dir: string): string[] {
  if (!fs.existsSync(dir)) return [];
  return fs
    .readdirSync(dir)
    .filter((name) => /^wev-.*\.dump$/.test(name))
    .sort()
    .map((name) => path.join(dir, name));
}
