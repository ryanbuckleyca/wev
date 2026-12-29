/**
 * Replace everything in the main local database with a local backup.
 *
 *   npm run restore                      the newest backup
 *   npm run restore -- <file.dump>       a specific one
 *
 * The current data is backed up first, so a restore can itself be undone.
 * Sign-in accounts' profiles and roles stay as they are now, and match
 * scores are recalculated for them.
 * Prod is never restored from here: fix main, then npm run publish:prod.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import * as readline from "node:readline/promises";
import { findRepoRoot } from "../scripts/parse-env";
import {
  ACCOUNT_TABLES,
  listDumps,
  MAIN_CONTAINER,
  manifestPath,
  restoreDump,
} from "./src/local-dump";

const ROOT = findRepoRoot(__dirname);

async function main(): Promise<void> {
  const chosen = process.argv.slice(2).find((arg) => arg !== "--");
  const file = chosen
    ? path.resolve(process.env.INIT_CWD ?? process.cwd(), chosen)
    : listDumps(path.join(ROOT, "supabase/backups/local")).at(-1);
  if (!file || !fs.existsSync(file)) {
    throw new Error(`No backup found${chosen ? ` at ${chosen}` : ""}`);
  }
  if (!fs.existsSync(manifestPath(file))) {
    throw new Error(`${path.basename(file)} has no manifest to check it with`);
  }
  if (!process.stdin.isTTY) {
    throw new Error("Restoring needs a terminal, to confirm with YES");
  }
  const prompt = readline.createInterface(process.stdin, process.stderr);
  const answer = await prompt.question(
    `⚠️  Replace all data in main with ${path.basename(file)}? Type YES: `,
  );
  prompt.close();
  if (answer !== "YES") throw new Error("Cancelled; nothing was changed");

  const backup = spawnSync("npm", ["run", "backup:local", "--", "--no-prune"], {
    cwd: ROOT,
    stdio: "inherit",
  });
  if (backup.status !== 0) {
    throw new Error("Could not back up the current data; nothing was changed");
  }
  await restoreDump(MAIN_CONTAINER, file, {
    keep: ACCOUNT_TABLES,
    rescore: true,
  });
  console.log(
    "✅ Main restored from the backup; accounts kept and match scores recalculated.",
  );
}

main().catch((error: unknown) => {
  console.error(`❌ ${error instanceof Error ? error.message : error}`);
  process.exit(1);
});
