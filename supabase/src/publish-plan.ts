/** Deciding what a publish changes. No database access here. */

export type RowHashes = Record<string, string>;
export type Fingerprints = {
  columns: string[];
  digest: string;
  rows: RowHashes;
};

export type TablePlan = {
  table: string;
  add: string[];
  change: string[];
  remove: string[];
  /** Rows only the target has, in a table where publishing never removes. */
  extra: string[];
};

/** Published tables. Only `false` ones keep rows that main does not have. */
export const PUBLISHED_TABLES: Record<string, { removable: boolean }> = {
  sources: { removable: false },
  esco_skills: { removable: false },
  organizations: { removable: true },
  organization_assessment_evidence: { removable: true },
  jobs: { removable: true },
  job_sightings: { removable: true },
  job_skills: { removable: true },
  job_skill_phrases: { removable: true },
  scrape_runs: { removable: false },
  places: { removable: false },
  job_locations: { removable: true },
};

export function planTable(
  table: string,
  main: RowHashes,
  target: RowHashes,
): TablePlan {
  const missing = Object.keys(target).filter((key) => !(key in main));
  const { removable } = PUBLISHED_TABLES[table];
  return {
    table,
    add: Object.keys(main).filter((key) => !(key in target)),
    change: Object.keys(main).filter(
      (key) => key in target && target[key] !== main[key],
    ),
    remove: removable ? missing : [],
    extra: removable ? [] : missing,
  };
}

/** Rows someone changed on the target since the last publish. */
export function editedSincePublish(
  published: RowHashes,
  target: RowHashes,
): string[] {
  return [
    ...Object.keys(target).filter((key) => published[key] !== target[key]),
    ...Object.keys(published).filter((key) => !(key in target)),
  ];
}

const GUARDED_TABLES = ["jobs", "organizations"];

/**
 * Why a publish must not go ahead yet, or null. Removing more than 5% of jobs
 * or organizations needs the exact numbers confirmed on the command line.
 * Jobs that only closed or became too old (`expiredJobs`) are routine and not counted.
 */
export function removalProblem(
  plans: TablePlan[],
  targetRows: Record<string, number>,
  confirmed: string | undefined,
  expiredJobs = 0,
): string | null {
  const guarded = GUARDED_TABLES.map((table) => ({
    table,
    count:
      (plans.find((plan) => plan.table === table)?.remove.length ?? 0) -
      (table === "jobs" ? expiredJobs : 0),
  }));
  const large = guarded.some(
    ({ table, count }) => count > 0 && count > (targetRows[table] ?? 0) * 0.05,
  );
  if (!large) return null;
  const expected = guarded.map(({ count }) => count).join(",");
  if (confirmed === expected) return null;
  return (
    `This removes ${guarded.map(({ table, count }) => `${count} ${table}`).join(" and ")}. ` +
    `If that is right, add: --remove ${expected}`
  );
}

export type Answer = { status: number; error?: string; code?: string };

/** No answer from the database itself: a gateway gave up, or the line dropped. */
const UNANSWERED = [0, 408, 502, 503, 504, 520, 522, 524];
/** Postgres stopped waiting for a lock: an earlier call is still running. */
const LOCK_TIMEOUT = "55P03";

/** Repeat a call that is safe to repeat until the database answers it. */
export async function untilAnswered(
  call: () => Promise<Answer>,
  { limitMs = 30 * 60_000, waitMs = 10_000 } = {},
): Promise<void> {
  const deadline = Date.now() + limitMs;
  for (;;) {
    const { status, error, code } = await call();
    if (!error) return;
    if (!UNANSWERED.includes(status) && code !== LOCK_TIMEOUT) {
      throw new Error(error);
    }
    if (Date.now() >= deadline) {
      throw new Error(
        `No answer from the database (${error}). Check the result with --dry-run.`,
      );
    }
    console.log("  still working, no answer yet...");
    await new Promise((resolve) => setTimeout(resolve, waitMs));
  }
}
