import { resetAndSeedDatabase } from "@supabase/seeder";
import {
  isTestDatabaseUrl,
  keepTestDatabase,
} from "@supabase/test-database";
import { config as loadEnv } from "dotenv";
import fs from "node:fs";
import path from "node:path";

/**
 * Load environment variables consistently from the project root.
 */
function loadEnvironmentVariables() {
  const rootDir = path.resolve(__dirname, "../");
  const envPath = path.join(rootDir, ".env");
  const envTestPath = path.join(rootDir, ".env.test");

  keepTestDatabase(() => {
    loadEnv({ path: envPath });
    if (fs.existsSync(envTestPath)) {
      loadEnv({ path: envTestPath, override: true });
    }
  });
}

/**
 * Safety checks to prevent accidental execution against production resources.
 */
function validateDatabaseUrl(supabaseUrl: string, secretKey: string) {
  if (!supabaseUrl || !secretKey) {
    console.error(
      "❌ ERROR: SUPABASE_URL or SUPABASE_SECRET_KEY missing during E2E setup.",
    );
    process.exit(1);
  }

  if (!isTestDatabaseUrl(supabaseUrl)) {
    console.error(
      `❌ ERROR: Refusing to seed '${supabaseUrl}': it is not the wev-test database. Run E2E through 'npm run test:e2e' from the repo root.`,
    );
    process.exit(1);
  }
}

/**
 * Busts the Next.js cache so the application serves the freshly-seeded database state
 * rather than the stale state cached when `next build` previously ran.
 */
async function bustNextCache() {
  const revalidateSecret =
    process.env.REVALIDATE_SECRET || process.env.REVALIDATION_SECRET;
  const baseUrl = process.env.PLAYWRIGHT_BASE_URL || "http://localhost:3000";

  if (!revalidateSecret) {
    console.warn(
      "⚠️ REVALIDATION_SECRET missing in E2E setup, Next.js cache might be stale.",
    );
    return;
  }

  console.log(`▶ Revalidating Next.js job cache at ${baseUrl}...`);

  try {
    const res = await fetch(`${baseUrl}/api/revalidate-jobs`, {
      method: "POST",
      headers: {
        authorization: `Bearer ${revalidateSecret}`,
      },
    });

    if (!res.ok) {
      const errorText = await res.text();
      throw new Error(
        `Cache revalidation failed with status ${res.status}: ${errorText}`,
      );
    }

    console.log("✅ E2E Global Setup: Next.js cache revalidated.");
  } catch (err) {
    throw new Error(
      `Failed to reach Next.js cache endpoint at ${baseUrl}: ${err instanceof Error ? err.message : err}`,
    );
  }
}

/**
 * Playwright Global Setup
 * Runs once before all tests to prepare the environment and seed the database.
 */
async function globalSetup() {
  console.log("▶ E2E Global Setup: Initializing test environment...");

  try {
    loadEnvironmentVariables();

    const supabaseUrl = process.env.SUPABASE_URL as string;
    const secretKey = process.env.SUPABASE_SECRET_KEY as string;

    validateDatabaseUrl(supabaseUrl, secretKey);

    console.log(`▶ Seeding test database: ${supabaseUrl}`);
    await resetAndSeedDatabase({
      supabaseUrl,
      secretKey,
      projectRef: "localhost",
    });
    console.log("✅ E2E Global Setup: Database seeded successfully.");

    await bustNextCache();
  } catch (error) {
    console.error("❌ E2E Global Setup: Failed to prepare environment:", error);
    process.exit(1);
  }
}

export default globalSetup;
