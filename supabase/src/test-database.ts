/**
 * Which databases may be wiped.
 *
 * The local `wev` database (port 54321) is the source of truth for jobs and
 * organizations, so tests and seeds must never clear it. They use `wev-test`,
 * a second local Supabase stack on its own ports (see scripts/test-db.ts).
 */

/** Added to every port in supabase/config.toml to get the wev-test ports. */
export const TEST_PORT_OFFSET = 1000;
export const TEST_PROJECT_ID = "wev-test";
export const TEST_API_PORT = 54321 + TEST_PORT_OFFSET;

const LOCAL_HOSTS = new Set(["localhost", "127.0.0.1", "[::1]", "0.0.0.0"]);

export function isLocalDatabaseUrl(url: string): boolean {
  const { hostname } = new URL(url);
  return LOCAL_HOSTS.has(hostname) || hostname.endsWith(".localhost");
}

/**
 * True for the wev-test stack. In CI the only local stack is a throwaway one
 * on the default ports, so any local URL counts there.
 */
export function isTestDatabaseUrl(
  url: string,
  env: Record<string, string | undefined> = process.env,
): boolean {
  if (!isLocalDatabaseUrl(url)) return false;
  if (new URL(url).port === String(TEST_API_PORT)) return true;
  return env.CI === "true" || env.CI === "1";
}

/** What scripts/test-db.ts sets to point a command at wev-test. */
export const TEST_DATABASE_ENV = [
  "SUPABASE_URL",
  "NEXT_PUBLIC_SUPABASE_URL",
  "SUPABASE_SECRET_KEY",
  "NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY",
  "SUPABASE_PROJECT_REF",
  "MAILPIT_BASE_URL",
] as const;

/**
 * Run `load` (which may override variables from .env files) without losing
 * the wev-test database that scripts/test-db.ts chose.
 */
export function keepTestDatabase(
  load: () => void,
  env: Record<string, string | undefined> = process.env,
): void {
  const url = env.SUPABASE_URL;
  const kept =
    url && isTestDatabaseUrl(url, env)
      ? TEST_DATABASE_ENV.filter((name) => env[name] !== undefined).map(
          (name) => [name, env[name]] as const,
        )
      : [];
  load();
  for (const [name, value] of kept) env[name] = value;
}
