/**
 * Reading a whole table through the API, for the prod backup. No snapshot is
 * possible there, so pages are read after the last key seen rather than by
 * position: a row saved or deleted meanwhile can no longer shift the pages
 * and make another row appear twice or not at all. A change made during the
 * read is noticed by counting again, and the table is read again.
 */
export type Row = Record<string, unknown>;

export type TableSource = {
  count(): Promise<number>;
  /** Up to one page of rows in key order, after `after` (from the start if none). */
  page(after: Row | undefined): Promise<Row[]>;
};

/** A PostgREST value, quoted so commas, dots and brackets in it are kept. */
function quote(value: unknown): string {
  return `"${String(value).replace(/\\/g, "\\\\").replace(/"/g, '\\"')}"`;
}

/** PostgREST `or` filter for rows whose key comes after `row`'s, in key order. */
export function afterKeyFilter(key: string[], row: Row): string {
  return key
    .map((column, i) => {
      const equal = key.slice(0, i).map((c) => `${c}.eq.${quote(row[c])}`);
      const greater = `${column}.gt.${quote(row[column])}`;
      return equal.length === 0
        ? greater
        : `and(${[...equal, greater].join(",")})`;
    })
    .join(",");
}

/**
 * One pass, stopping at `limit` rows so a table that keeps growing can't keep
 * the read going forever; the caller then counts again and retries or gives up.
 */
async function readOnce(source: TableSource, limit: number): Promise<Row[]> {
  const rows: Row[] = [];
  while (rows.length <= limit) {
    const page = await source.page(rows.at(-1));
    if (page.length === 0) return rows;
    rows.push(...page);
  }
  return rows;
}

/** Room for rows added during one pass before it counts as runaway growth. */
function passLimit(count: number): number {
  return Math.max(count * 2, count + 10_000);
}

/**
 * Every row of a table, read again while it changes under us. `changing`: a
 * table that never stops changing (a queue being drained) is read once.
 */
export async function readWholeTable(
  source: TableSource,
  { tries = 5, changing = false } = {},
): Promise<Row[]> {
  for (let attempt = 1; ; attempt++) {
    const before = await source.count();
    const rows = await readOnce(source, passLimit(before));
    if (changing) return rows;
    const after = await source.count();
    if (before === after && rows.length === after) return rows;
    if (attempt >= tries) {
      throw new Error(
        `kept changing while being read (${before} rows, then ${rows.length} read, then ${after})`,
      );
    }
  }
}
