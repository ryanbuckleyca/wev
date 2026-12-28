import assert from "node:assert/strict";
import { describe, it } from "node:test";
import {
  isGeneratedBackupColumn,
  RESTORE_INSERT_ORDER,
  sanitizeBackupRow,
  TABLE_UPSERT_CONFLICT,
} from "./backup-row";

describe("sanitizeBackupRow", () => {
  it("strips generated search_* columns that staging restore cannot INSERT", () => {
    for (const col of [
      "search_municipality",
      "search_province",
      "search_name",
    ]) {
      assert.equal(isGeneratedBackupColumn(col), true);
    }

    const clean = sanitizeBackupRow({
      id: "job-1",
      municipality: "Montréal",
      province: "QC",
      search_municipality: "montreal",
      search_province: "qc",
      has_compensation: true,
    });

    assert.deepEqual(clean, {
      id: "job-1",
      municipality: "Montréal",
      province: "QC",
    });
  });

  it("strips the generated jobs.language_needed column but keeps its sources", () => {
    assert.equal(isGeneratedBackupColumn("language_needed"), true);
    const required = [
      { language: "fr", level: "required", quote: "Français requis" },
    ];
    assert.deepEqual(
      sanitizeBackupRow({
        id: "job-1",
        language: "en",
        language_required: required,
        language_needed: "bilingual",
      }),
      { id: "job-1", language: "en", language_required: required },
    );
  });

  it("strips generated org name_normalized columns", () => {
    for (const col of ["name_normalized", "alternative_names_normalized"]) {
      assert.equal(isGeneratedBackupColumn(col), true);
    }

    const clean = sanitizeBackupRow({
      id: 1,
      name: "Crisis Centre of BC",
      alternative_names: [],
      name_normalized: "crisis centre of bc",
      alternative_names_normalized: [],
    });

    assert.deepEqual(clean, {
      id: 1,
      name: "Crisis Centre of BC",
      alternative_names: [],
    });
  });
});

describe("job_sightings restore", () => {
  it("restores sightings after jobs, matched on the link", () => {
    const order: readonly string[] = RESTORE_INSERT_ORDER;
    assert.ok(order.includes("job_sightings"));
    assert.ok(order.indexOf("job_sightings") > order.indexOf("jobs"));
    assert.equal(TABLE_UPSERT_CONFLICT.job_sightings, "listing_url");
  });

  it("leaves out the generated sighting id but keeps it for other tables", () => {
    const row = {
      id: 7,
      job_id: "job-1",
      source_id: "src-1",
      listing_url: "https://board.example/jobs/1",
      date_posted: "2026-12-01",
      first_seen: "2026-12-01T00:00:00Z",
    };
    const { id: _id, ...withoutId } = row;
    assert.deepEqual(sanitizeBackupRow(row, "job_sightings"), withoutId);
    assert.deepEqual(sanitizeBackupRow(row, "jobs"), row);
    assert.deepEqual(sanitizeBackupRow(row), row);
  });
});
