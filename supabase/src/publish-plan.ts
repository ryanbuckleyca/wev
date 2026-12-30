/** Deciding what a publish changes. No database access here. */
import { createHash } from "node:crypto";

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

/**
 * Rows someone changed on the target since the last publish, that publishing
 * would undo. A row that already matches main is not an edit: it is what an
 * interrupted publish committed before main recorded it. Rows only the target
 * has (`extra`) are left there, so changing them is not an edit either.
 */
export function editedSincePublish(
  published: RowHashes,
  target: RowHashes,
  main: RowHashes,
  extra: string[] = [],
): string[] {
  const kept = new Set(extra);
  return [
    ...Object.keys(target).filter(
      (key) =>
        !kept.has(key) &&
        published[key] !== target[key] &&
        main[key] !== target[key],
    ),
    ...Object.keys(published).filter((key) => !(key in target) && key in main),
  ];
}

/**
 * The digest publish_fingerprints gives the target once it matches main,
 * plus the `extra` rows it keeps. Keys sort by bytes, like collate "C".
 */
/** The target's rows after publishing: main's, plus the target-only rows it keeps. */
export function expectedRows(
  main: RowHashes,
  target: RowHashes,
  extra: string[],
): RowHashes {
  const rows: RowHashes = { ...main };
  for (const key of extra) rows[key] = target[key];
  return rows;
}

/** Tables whose keys start with the job's id, and whose rows go when it does. */
const JOB_DETAIL_TABLES = ["job_skills", "job_skill_phrases", "job_locations"];

/**
 * The plans without the details of removed jobs: the database removes those
 * with the job. Sending them too made a large publish several times bigger,
 * and prod ran out of memory. apply_publish still checks the final result.
 */
export function withoutCascaded(plans: TablePlan[]): TablePlan[] {
  const removedJobs = new Set(
    plans.find(({ table }) => table === "jobs")?.remove,
  );
  return plans.map((plan) =>
    JOB_DETAIL_TABLES.includes(plan.table)
      ? {
          ...plan,
          remove: plan.remove.filter(
            (key) => !removedJobs.has(key.split("|")[0]),
          ),
        }
      : plan,
  );
}

/**
 * The target's current hash of every row a publish replaces or removes (null
 * for a row it adds). apply_publish refuses if any row no longer matches.
 */
export function rowsBefore(
  plan: TablePlan,
  target: RowHashes,
): Record<string, string | null> {
  const before: Record<string, string | null> = {};
  for (const key of [...plan.add, ...plan.change, ...plan.remove]) {
    before[key] = target[key] ?? null;
  }
  return before;
}

export function expectedDigest(
  main: RowHashes,
  target: RowHashes,
  extra: string[],
): string {
  const rows = expectedRows(main, target, extra);
  const text = Object.keys(rows)
    .sort((a, b) => Buffer.compare(Buffer.from(a), Buffer.from(b)))
    .map((key) => `${key}:${rows[key]}`)
    .join(",");
  return createHash("md5").update(text).digest("hex");
}

/**
 * Why a non-prod target must be refused, or null: its address is prod's
 * (from .env.production), so publishing would skip prod's YES and backup.
 */
export function prodLookalike(
  target: string,
  targetUrl: string,
  prodUrl: string | undefined,
): string | null {
  if (target === "prod" || !prodUrl?.trim()) return null;
  const host = (url: string) => new URL(url.trim()).host.toLowerCase();
  if (host(targetUrl) !== host(prodUrl)) return null;
  return `The ${target} settings point at prod (${host(targetUrl)}). Publish to prod with npm run publish:prod.`;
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
    const answer = await call();
    const { status, code } = answer;
    // Only a 2xx with no error is a success. An error can come with an empty
    // message (a gateway's empty body), so fall back to the status.
    if (!answer.error && status >= 200 && status < 300) return;
    const error = answer.error || `HTTP ${status}`;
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
