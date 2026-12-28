import assert from "node:assert/strict";
import { test } from "node:test";
import {
  afterKeyFilter,
  readWholeTable,
  type Row,
  type TableSource,
} from "./table-reader";

/** A table in memory, read two rows a page; `during` runs after each page. */
function memoryTable(rows: Row[], during: (rows: Row[]) => void = () => {}) {
  const source: TableSource = {
    count: async () => rows.length,
    page: async (after) => {
      const sorted = [...rows].sort((a, b) => Number(a.id) - Number(b.id));
      const start = after
        ? sorted.findIndex((row) => Number(row.id) > Number(after.id))
        : 0;
      const page = start < 0 ? [] : sorted.slice(start, start + 2);
      during(rows);
      return page;
    },
  };
  return source;
}

test("pages follow the last key, quoted so any text is safe", () => {
  assert.equal(afterKeyFilter(["id"], { id: 5 }), 'id.gt."5"');
  assert.equal(
    afterKeyFilter(["job_id", "phrase"], { job_id: "a", phrase: 'x, "y" (z)' }),
    'job_id.gt."a",and(job_id.eq."a",phrase.gt."x, \\"y\\" (z)")',
  );
});

test("reads every row of a table that does not change", async () => {
  const rows = [1, 2, 3, 4, 5].map((id) => ({ id }));
  assert.deepEqual(await readWholeTable(memoryTable(rows)), rows);
});

test("a row saved during the read neither repeats nor hides another", async () => {
  const rows = [1, 2, 3, 4, 5].map((id) => ({ id }));
  let saved = false;
  const source = memoryTable(rows, (current) => {
    // Saved after the first page, ahead of the rows already read.
    if (!saved) current.push({ id: 0 });
    saved = true;
  });
  const read = await readWholeTable(source);
  // The first read missed row 0 and counted 6 at the end, so it read again.
  assert.deepEqual(
    read.map((row) => row.id),
    [0, 1, 2, 3, 4, 5],
  );
});

test("gives up on a table that never stops changing", async () => {
  // Each new row lands ahead of what was read, so every read ends but misses it.
  let next = 0;
  const source = memoryTable([{ id: 1 }], (current) => {
    current.push({ id: next-- });
  });
  await assert.rejects(
    readWholeTable(source, { tries: 2 }),
    /kept changing while being read/,
  );
  // Unless it is expected to: a queue being drained.
  assert.ok((await readWholeTable(source, { changing: true })).length > 0);
});

test("a table that grows on every page still stops and reports the change", async () => {
  let pages = 0;
  const source = memoryTable([{ id: 1 }], (rows) => {
    pages++;
    rows.push({ id: rows.length + 1 });
  });
  await assert.rejects(readWholeTable(source, { tries: 2 }), /kept changing/);
  // Each pass stops once it has about twice the counted rows (at least
  // 10,000 more), rather than paging forever.
  assert.ok(pages < 50_000, `read ${pages} pages`);
});
