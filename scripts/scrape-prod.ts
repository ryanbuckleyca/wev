/**
 * Scrape into main, back it up, then publish its SSE jobs to prod.
 *
 *   npm run scrape:prod                    every source
 *   npm run scrape:prod -- --source mac    same options as scrape:local
 *   npm run scrape:prod -- --dry-run       save and publish nothing
 *
 * Publishing shows what would change and asks for YES.
 */
import { spawnSync } from "node:child_process";
import { findRepoRoot } from "./parse-env";

const TARGET_FLAGS = ["--env", "--staging", "--prod", "--publish"];
const INFO_FLAGS = ["--help", "-h", "--list-sources"];
const DRY_FLAGS = ["--dry-run", "--dry", "--compare"];
/** wev-scraper/scrape.py: some sources failed, what the others saved is good. */
export const PARTIAL_FAILURE = 3;

export type Step = { args: string[]; mayFail?: boolean };

/** The npm commands to run, in order. */
export function planSteps(argv: string[]): Step[] {
  const args = argv.filter((arg) => arg !== "--");
  const target = args.find((arg) => TARGET_FLAGS.includes(arg.split("=")[0]));
  if (target) {
    throw new Error(
      `${target} can't be used here: this always scrapes into main`,
    );
  }
  const scrape = ["run", "scrape:local", "--", ...args];
  if (args.some((arg) => INFO_FLAGS.includes(arg))) return [{ args: scrape }];
  if (args.some((arg) => DRY_FLAGS.includes(arg))) {
    return [
      { args: scrape, mayFail: true },
      { args: ["run", "publish:prod", "--", "--dry-run"] },
    ];
  }
  return [
    // Exits PARTIAL_FAILURE when only some sources failed.
    { args: scrape, mayFail: true },
    { args: ["run", "backup:local"] },
    { args: ["run", "publish:prod"] },
  ];
}

/** Whether to go on to the next step after one exited with this status. */
export function mayContinue(step: Step, status: number | null): boolean {
  return status === 0 || (step.mayFail === true && status === PARTIAL_FAILURE);
}

function main(): void {
  for (const step of planSteps(process.argv.slice(2))) {
    const { status } = spawnSync("npm", step.args, {
      cwd: findRepoRoot(__dirname),
      stdio: "inherit",
    });
    if (!mayContinue(step, status)) process.exit(status || 1);
    if (status !== 0) {
      console.warn(
        "⚠️  Part of the scrape failed (see above). Continuing with what was saved.",
      );
    }
  }
}

if (require.main === module) {
  try {
    main();
  } catch (error) {
    console.error(`❌ ${error instanceof Error ? error.message : error}`);
    process.exit(2);
  }
}
