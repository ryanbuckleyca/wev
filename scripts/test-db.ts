/**
 * The local test database (wev-test): a second Supabase stack with fake data,
 * separate from the main local database (wev), which tests must never touch.
 *
 * It uses the same migrations, templates and tests as supabase/, copied to
 * .supabase-test/ with a different project name and ports 1000 higher
 * (API 55321, Postgres 55322, Mailpit 55324).
 *
 *   npx tsx scripts/test-db.ts start | stop | reset | status
 *   npx tsx scripts/test-db.ts dev                run the app on it (npm run dev)
 *   npx tsx scripts/test-db.ts sql-tests          run supabase/tests (pgTAP)
 *   npx tsx scripts/test-db.ts run -- <command>   run a command against it
 *
 * In CI the runner's own stack is already a throwaway one, so sql-tests and
 * run use it as is.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { createClient } from "@supabase/supabase-js";
import { parse } from "dotenv";
import {
  isTestDatabaseUrl,
  TEST_PORT_OFFSET,
  TEST_PROJECT_ID,
} from "../supabase/src/test-database";
import { findRepoRoot } from "./parse-env";

const ROOT = findRepoRoot(__dirname);
const CLI = path.join(ROOT, "node_modules/.bin/supabase");
const WORKDIR = path.join(ROOT, ".supabase-test");
const COPIED = ["migrations", "templates", "tests", "seed.sql"];
const EXCLUDED_SERVICES = "studio,edge-runtime,logflare,vector";
export const SAMPLE_ADMIN = {
  email: "admin@example.com",
  password: "sample-admin-1",
};
const IS_CI = process.env.CI === "true" || process.env.CI === "1";

/** supabase/config.toml with the test project name and shifted ports. */
export function toTestConfig(config: string): string {
  const shift = (port: string) => String(Number(port) + TEST_PORT_OFFSET);
  return config
    .replace(/^project_id = .*$/m, `project_id = "${TEST_PROJECT_ID}"`)
    .replace(
      /^((?:shadow_|inspector_)?port = )(\d+)$/gm,
      (_match, key: string, port: string) => key + shift(port),
    )
    .replace(
      /^(jwt_issuer = "http:\/\/localhost:)(\d+)/m,
      (_match, key: string, port: string) => key + shift(port),
    );
}

/**
 * Copy a file or folder, writing only what changed. Files are updated in
 * place, never recreated: the running containers mount the email templates,
 * and a recreated file breaks that mount.
 */
export function mirror(source: string, target: string): void {
  if (!fs.statSync(source).isDirectory()) {
    writeIfChanged(target, fs.readFileSync(source));
    return;
  }
  fs.mkdirSync(target, { recursive: true });
  const names = fs.readdirSync(source);
  for (const name of fs.readdirSync(target)) {
    if (!names.includes(name)) {
      fs.rmSync(path.join(target, name), { recursive: true });
    }
  }
  for (const name of names) {
    mirror(path.join(source, name), path.join(target, name));
  }
}

function writeIfChanged(target: string, contents: Buffer): void {
  if (fs.existsSync(target) && fs.readFileSync(target).equals(contents)) return;
  fs.writeFileSync(target, contents);
}

function prepareWorkdir(): void {
  const source = path.join(ROOT, "supabase");
  const target = path.join(WORKDIR, "supabase");
  fs.mkdirSync(target, { recursive: true });
  for (const name of COPIED) {
    mirror(path.join(source, name), path.join(target, name));
  }
  const config = fs.readFileSync(path.join(source, "config.toml"), "utf8");
  writeIfChanged(
    path.join(target, "config.toml"),
    Buffer.from(toTestConfig(config)),
  );
}

function supabase(args: string[]): number {
  const result = spawnSync(CLI, [...args, "--workdir", WORKDIR], {
    cwd: ROOT,
    stdio: "inherit",
    env: { ...process.env, SUPABASE_TELEMETRY_DISABLED: "true" },
  });
  return result.status ?? 1;
}

function must(status: number): void {
  if (status !== 0) process.exit(status);
}

function readStatus(): Record<string, string> | null {
  const result = spawnSync(CLI, ["status", "-o", "env", "--workdir", WORKDIR], {
    cwd: ROOT,
    encoding: "utf8",
  });
  if (result.status !== 0) return null;
  const values = parse(result.stdout);
  return values.API_URL && values.SECRET_KEY ? values : null;
}

/** Start wev-test if needed and bring it up to date with the migrations. */
function ensureRunning(): Record<string, string> {
  prepareWorkdir();
  if (!readStatus()) {
    must(supabase(["start", "--yes", "--exclude", EXCLUDED_SERVICES]));
  }
  must(supabase(["migration", "up", "--local"]));
  const status = readStatus();
  if (!status || !isTestDatabaseUrl(status.API_URL)) {
    console.error("❌ wev-test did not start on its own ports.");
    process.exit(1);
  }
  return status;
}

function testEnv(status: Record<string, string>): NodeJS.ProcessEnv {
  return {
    ...process.env,
    SUPABASE_URL: status.API_URL,
    NEXT_PUBLIC_SUPABASE_URL: status.API_URL,
    SUPABASE_SECRET_KEY: status.SECRET_KEY,
    NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY: status.PUBLISHABLE_KEY,
    SUPABASE_PROJECT_REF: "localhost",
    MAILPIT_BASE_URL: `http://127.0.0.1:${54324 + TEST_PORT_OFFSET}`,
    // Cloudflare's always-pass test key, matching the secret in config.toml.
    NEXT_PUBLIC_TURNSTILE_SITE_KEY: "1x00000000000000000000AA",
  };
}

/** Wipe wev-test, then load the sample data and the sample admin. */
async function reset(status: Record<string, string>): Promise<void> {
  must(supabase(["db", "reset", "--local"]));
  const seed = spawnSync("npx", ["tsx", "supabase/seed-local.ts"], {
    cwd: ROOT,
    stdio: "inherit",
    env: testEnv(status),
  });
  must(seed.status ?? 1);
  await ensureSampleAdmin(status);
}

function testClient(status: Record<string, string>) {
  return createClient(status.API_URL, status.SECRET_KEY, {
    auth: { persistSession: false, autoRefreshToken: false },
  });
}

async function hasJobs(status: Record<string, string>): Promise<boolean> {
  const { data, error } = await testClient(status)
    .from("jobs")
    .select("id")
    .limit(1);
  if (error) throw new Error(`Reading the test database: ${error.message}`);
  return data.length > 0;
}

/**
 * An admin to sign in with. Only ever created in wev-test. An account left
 * from an earlier run gets the sample password back, so the one printed works.
 */
async function ensureSampleAdmin(
  status: Record<string, string>,
): Promise<void> {
  await ensureSampleAdminIn(testClient(status));
}

export async function ensureSampleAdminIn(
  db: Pick<ReturnType<typeof testClient>, "auth" | "from">,
): Promise<void> {
  const { data, error } = await db.auth.admin.createUser({
    ...SAMPLE_ADMIN,
    email_confirm: true,
  });
  if (error && error.code !== "email_exists") {
    throw new Error(`Creating the sample admin: ${error.message}`);
  }
  let userId = data.user?.id;
  if (!userId) {
    // An earlier run created the account; its password may have changed since.
    userId = await findUserId(db, SAMPLE_ADMIN.email);
    const { error: resetError } = await db.auth.admin.updateUserById(userId, {
      password: SAMPLE_ADMIN.password,
      email_confirm: true,
    });
    if (resetError) {
      throw new Error(`Resetting the sample admin: ${resetError.message}`);
    }
  }
  // An earlier run may have created the account but not its role.
  const { error: roleError } = await db
    .from("user_roles")
    .upsert({ user_id: userId, roles: ["admin"] });
  if (roleError) throw new Error(`Sample admin role: ${roleError.message}`);
}

async function findUserId(
  db: Pick<ReturnType<typeof testClient>, "auth">,
  email: string,
): Promise<string> {
  const { data, error } = await db.auth.admin.listUsers({ perPage: 1000 });
  if (error) throw new Error(`Finding ${email}: ${error.message}`);
  const user = data.users.find((u) => u.email === email);
  if (!user) throw new Error(`${email} exists but could not be found`);
  return user.id;
}

function run(command: string[], env: NodeJS.ProcessEnv): never {
  if (command.length === 0) {
    console.error("Usage: test-db.ts run -- <command>");
    process.exit(2);
  }
  const [program, ...args] = command;
  const result = spawnSync(program, args, { cwd: ROOT, stdio: "inherit", env });
  process.exit(result.status ?? 1);
}

async function main(): Promise<void> {
  const [action, ...rest] = process.argv.slice(2);
  const command = rest[0] === "--" ? rest.slice(1) : rest;
  switch (action) {
    case "start":
      ensureRunning();
      return;
    case "stop":
      prepareWorkdir();
      process.exit(supabase(["stop"]));
    case "status":
      prepareWorkdir();
      process.exit(supabase(["status"]));
    case "reset":
      return reset(ensureRunning());
    case "dev": {
      const status = ensureRunning();
      if (await hasJobs(status)) await ensureSampleAdmin(status);
      else await reset(status);
      console.log(
        `▶ Sample data. Admin sign-in: ${SAMPLE_ADMIN.email} / ${SAMPLE_ADMIN.password}`,
      );
      return run(
        ["npm", "run", "dev:server", "-w", "wev-bulletin"],
        testEnv(status),
      );
    }
    case "sql-tests":
      if (IS_CI) run([CLI, "test", "db", ...command], process.env);
      ensureRunning();
      process.exit(supabase(["test", "db", ...command]));
    case "run":
      if (IS_CI) run(command, process.env);
      return run(command, testEnv(ensureRunning()));
    default:
      console.error(
        "Usage: test-db.ts start | stop | reset | status | dev | sql-tests | run -- <command>",
      );
      process.exit(2);
  }
}

if (require.main === module) {
  main().catch((error: unknown) => {
    console.error(`❌ ${error instanceof Error ? error.message : error}`);
    process.exit(1);
  });
}
