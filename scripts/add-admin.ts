/**
 * Make an account in main an admin, so it can edit jobs and organizations.
 *
 *   npm run admin:add -- you@example.com
 *
 * Sign up with that email in the app first (npm run dev:full).
 */
import { createClient } from "@supabase/supabase-js";
import { isLocalDatabaseUrl } from "../supabase/src/test-database";
import { findRepoRoot, loadEnvFiles } from "./parse-env";

async function main(): Promise<void> {
  const email = process.argv
    .slice(2)
    .find((arg) => arg !== "--")
    ?.toLowerCase();
  if (!email) throw new Error("Usage: npm run admin:add -- you@example.com");
  loadEnvFiles("local", findRepoRoot(__dirname));
  const url = process.env.SUPABASE_URL ?? "";
  if (!isLocalDatabaseUrl(url)) {
    throw new Error("SUPABASE_URL in .env must be the local database");
  }
  const db = createClient(url, process.env.SUPABASE_SECRET_KEY ?? "", {
    auth: { persistSession: false, autoRefreshToken: false },
  });
  const { data, error } = await db.auth.admin.listUsers({ perPage: 1000 });
  if (error) throw new Error(error.message);
  const user = data.users.find((row) => row.email?.toLowerCase() === email);
  if (!user) {
    throw new Error(
      `No account for ${email} in main. Sign up first, using npm run dev:full`,
    );
  }
  const { error: roleError } = await db
    .from("user_roles")
    .upsert({ user_id: user.id, roles: ["admin"] });
  if (roleError) throw new Error(roleError.message);
  console.log(`✅ ${email} is an admin in main.`);
}

main().catch((error: unknown) => {
  console.error(`❌ ${error instanceof Error ? error.message : error}`);
  process.exit(1);
});
