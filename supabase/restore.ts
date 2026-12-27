/**
 * Replace everything in the main local database with a local backup.
 *
 *   npm run restore                      the newest backup
 *   npm run restore -- <file.dump>       a specific one
 *
 * The current data is backed up first, so a restore can itself be undone.
 * Prod is never restored from here: fix main, then npm run publish:prod.
 */
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import * as readline from "node:readline/promises";
import { findRepoRoot } from "../scripts/parse-env";
import {
  compareManifests,
  fingerprint,
  listDumps,
  MAIN_CONTAINER,
  readManifest,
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
  const expected = readManifest(file);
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
  restoreDump(MAIN_CONTAINER, file);
  const different = compareManifests(expected, fingerprint(MAIN_CONTAINER));
  if (different.length > 0) {
    throw new Error(`Restored data differs in: ${different.join(", ")}`);
  }
  console.log("✅ Main restored; every table matches the backup.");
}

main().catch((error: unknown) => {
  console.error(`❌ ${error instanceof Error ? error.message : error}`);
  process.exit(1);
});
