/**
 * Full dumps of a local database, and restoring them.
 *
 * A dump is a pg_dump file plus a manifest (`<file>.json`) with the row count
 * and a content hash of every table, so a restore can be checked against it.
 */
import { execFileSync, spawn, spawnSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { once } from "node:events";
import fs from "node:fs";
import path from "node:path";
import * as readline from "node:readline";
import type { Writable } from "node:stream";

export const MAIN_CONTAINER = "supabase_db_wev";
export const TEST_CONTAINER = "supabase_db_wev-test";

const DUMP_SCHEMAS = ["public", "private", "supabase_migrations"];
/** Emptied in the background by a cron job, so its rows are never compared. */
const VOLATILE_TABLES = new Set(["public.job_match_recalc_queue"]);
/** In the manifest by version only, to tell which migrations a dump needs. */
export const MIGRATIONS = "supabase_migrations.schema_migrations";
/** The sign-in accounts' own rows. A restore into main keeps them as they are. */
export const ACCOUNT_TABLES = [
  "public.profiles",
  "public.profile_skills",
  "public.user_roles",
];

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

const END = "__wev_end__";

/** One psql connection, so several steps can share a transaction. */
function psqlSession(container: string) {
  const child = spawn(
    "docker",
    dockerArgs(container, [
      "psql",
      "-U",
      "postgres",
      "-At",
      "-q",
      "-v",
      "ON_ERROR_STOP=1",
    ]),
    { stdio: ["pipe", "pipe", "inherit"] },
  );
  // A write after psql stopped fails; the close handler reports why.
  child.stdin.on("error", () => {});
  let lines: string[] = [];
  let waiting:
    | { resolve: (lines: string[]) => void; reject: (error: Error) => void }
    | undefined;
  let closed = false;
  readline.createInterface({ input: child.stdout }).on("line", (line) => {
    if (line !== END) {
      lines.push(line);
      return;
    }
    const output = lines;
    lines = [];
    waiting?.resolve(output);
    waiting = undefined;
  });
  child.on("close", (code) => {
    closed = true;
    waiting?.reject(new Error(`psql in ${container} stopped (exit ${code})`));
    waiting = undefined;
  });
  return {
    stdin: child.stdin as Writable,
    /** Run statements; resolves with all output since the previous run. */
    run(sql: string): Promise<string[]> {
      if (closed) {
        return Promise.reject(new Error(`psql in ${container} stopped`));
      }
      return new Promise((resolve, reject) => {
        waiting = { resolve, reject };
        child.stdin.write(`${sql}\n\\echo ${END}\n`);
      });
    },
    /** An open transaction is rolled back. */
    async close(): Promise<void> {
      if (closed) return;
      child.stdin.end();
      await once(child, "close");
    },
  };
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

function fingerprintSql(tables: string[]): string {
  return [...tables.filter((table) => !VOLATILE_TABLES.has(table)), MIGRATIONS]
    .map((table) => {
      const row = table === MIGRATIONS ? "t.version" : "t";
      return `select '${table}|' || count(*) || '|' || coalesce(sum(hashtextextended(${row}::text, 0)::numeric), 0) from ${table} t;`;
    })
    .join("\n");
}

function parseFingerprint(lines: string[]): Manifest {
  const manifest: Manifest = {};
  for (const line of lines) {
    const [table, rows, hash] = line.split("|");
    manifest[table] = { rows: Number(rows), hash };
  }
  return manifest;
}

/** Tables whose rows differ between two manifests, or that only `actual` has. */
export function compareManifests(expected: Manifest, actual: Manifest) {
  const tables = Object.keys(expected);
  if (tables.length === 0) throw new Error("The manifest lists no tables.");
  return [
    ...tables.filter(
      (table) =>
        expected[table].rows !== actual[table]?.rows ||
        expected[table].hash !== actual[table]?.hash,
    ),
    // Manifests from before MIGRATIONS was recorded leave it out.
    ...Object.keys(actual).filter(
      (table) => !(table in expected) && table !== MIGRATIONS,
    ),
  ];
}

export function manifestPath(dumpFile: string): string {
  return `${dumpFile}.json`;
}

export function readManifest(dumpFile: string): Manifest {
  return JSON.parse(fs.readFileSync(manifestPath(dumpFile), "utf8"));
}

export async function dumpDatabase(
  container: string,
  dumpFile: string,
): Promise<Manifest> {
  fs.mkdirSync(path.dirname(dumpFile), { recursive: true });
  const partial = `${dumpFile}.partial`;
  const manifestFile = manifestPath(dumpFile);
  const tables = dataTables(container);
  const session = psqlSession(container);
  try {
    // pg_dump reads this transaction's snapshot, so the manifest describes
    // exactly what it dumped, even while a scraper keeps writing.
    const [snapshot] = await session.run(
      "begin isolation level repeatable read read only; select pg_export_snapshot();",
    );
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
        `--snapshot=${snapshot}`,
        ...DUMP_SCHEMAS.flatMap((schema) => ["-n", schema]),
      ]),
      { stdio: ["ignore", out, "inherit"] },
    );
    fs.closeSync(out);
    if (result.status !== 0) throw new Error(`pg_dump of ${container} failed`);
    const manifest = parseFingerprint(
      await session.run(fingerprintSql(tables)),
    );
    await session.run("commit;");
    fs.writeFileSync(manifestFile, JSON.stringify(manifest, null, 2));
    fs.renameSync(partial, dumpFile);
    return manifest;
  } catch (error) {
    fs.rmSync(partial, { force: true });
    fs.rmSync(manifestFile, { force: true });
    throw error;
  } finally {
    await session.close();
  }
}

async function pipeRestore(
  container: string,
  dumpFile: string,
  into: Writable,
): Promise<void> {
  const child = spawn(
    "docker",
    dockerArgs(container, [
      "pg_restore",
      "--data-only",
      "-n",
      "public",
      "-n",
      "private",
      "-f",
      "-",
    ]),
    { stdio: ["pipe", "pipe", "inherit"] },
  );
  fs.createReadStream(dumpFile).pipe(child.stdin);
  child.stdout.pipe(into, { end: false });
  const [code] = await once(child, "close");
  if (code !== 0) throw new Error(`pg_restore of ${dumpFile} failed`);
}

/**
 * Replace all data in `container` with the dump, in one transaction that only
 * commits when every table matches the dump's manifest: on any error or
 * difference the database stays as it was. The target needs the same
 * migrations. Triggers and foreign-key checks are off while loading, since
 * the dump is already consistent.
 *
 * `keep`: tables left as they are. `commit: false` checks the dump, then
 * undoes the restore.
 */
export async function restoreDump(
  container: string,
  dumpFile: string,
  { keep = [], commit = true }: { keep?: string[]; commit?: boolean } = {},
): Promise<void> {
  const expected = readManifest(dumpFile);
  const tables = dataTables(container);
  const kept = keep.filter((table) => tables.includes(table));
  const session = psqlSession(container);
  try {
    if (expected[MIGRATIONS]) {
      const [current] = await session.run(fingerprintSql([]));
      if (
        parseFingerprint([current])[MIGRATIONS].hash !==
        expected[MIGRATIONS].hash
      ) {
        throw new Error(
          `${path.basename(dumpFile)} was made with other migrations than this database has`,
        );
      }
    }
    await session.run(
      [
        "begin;",
        "set local session_replication_role = replica;",
        ...kept.map(
          (table, i) =>
            `create temp table kept_${i} on commit drop as select * from ${table};`,
        ),
        // RESTART IDENTITY makes the dump's sequence values part of this
        // transaction, so a rollback undoes them too.
        `truncate ${tables.join(", ")} restart identity;`,
      ].join("\n"),
    );
    await pipeRestore(container, dumpFile, session.stdin);
    // Also waits for psql to finish loading.
    await session.run(
      kept.length === 0
        ? ""
        : [
            `truncate ${kept.join(", ")};`,
            ...kept.map(
              (table, i) =>
                `insert into ${table} select * from pg_temp.kept_${i};`,
            ),
          ].join("\n"),
    );
    const actual = parseFingerprint(await session.run(fingerprintSql(tables)));
    for (const table of kept) {
      delete expected[table];
      delete actual[table];
    }
    const different = compareManifests(expected, actual);
    if (different.length > 0) {
      throw new Error(
        `the restored data differs from the backup in: ${different.join(", ")}`,
      );
    }
    await session.run(commit ? "commit;" : "rollback;");
  } catch (error) {
    throw new Error(
      `Restoring into ${container} failed, so nothing was changed: ${error instanceof Error ? error.message : error}`,
    );
  } finally {
    await session.close();
  }
}

/** Write a table as a JSON array, in the format the API returns. */
export function exportTable(
  container: string,
  table: string,
  orderBy: string[],
  file: string,
): void {
  // Unique per run, so two backups at once never write the same file.
  const partial = `${file}.${process.pid}-${randomUUID()}.partial`;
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
  if (result.status !== 0) {
    fs.rmSync(partial, { force: true });
    throw new Error(`Exporting ${table} failed`);
  }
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
