/** The public tables a prod backup covers, read from the migrations. */
import fs from "node:fs";
import path from "node:path";

const NAME = String.raw`(?:"?(\w+)"?\.)?"?(\w+)"?`;
const TABLE_STATEMENT = new RegExp(
  String.raw`^\s*(create|drop)\s+table\s+(?:if\s+(?:not\s+)?exists\s+)?${NAME}`,
  "gim",
);

/** Every public table left after running the migrations in order. */
export function publicTablesFromSql(migrations: string[]): string[] {
  const tables = new Set<string>();
  for (const sql of migrations) {
    for (const [, action, schema, table] of sql.matchAll(TABLE_STATEMENT)) {
      if ((schema ?? "public").toLowerCase() !== "public") continue;
      if (action.toLowerCase() === "create") tables.add(table);
      else tables.delete(table);
    }
  }
  return [...tables].sort();
}

export function publicTables(migrationsDir: string): string[] {
  return publicTablesFromSql(
    fs
      .readdirSync(migrationsDir)
      .filter((name) => name.endsWith(".sql"))
      .sort()
      .map((name) => fs.readFileSync(path.join(migrationsDir, name), "utf8")),
  );
}

/** Primary keys other than `id`. Pages are read in key order, so none repeat. */
const TABLE_KEYS: Record<string, string[]> = {
  bookmarks: ["user_id", "job_id"],
  esco_skills: ["concept_uri"],
  job_locations: ["job_id", "place_key"],
  job_match_recalc_queue: ["job_id"],
  job_matches: ["user_id", "job_id"],
  job_skill_phrases: ["job_id", "phrase"],
  job_skills: ["job_id", "skill_id"],
  places: ["key"],
  profile_skills: ["user_id", "skill_id"],
  publish_baseline: ["table_name"],
  publish_changes: ["batch", "table_name", "row_key"],
  publish_state: ["target", "table_name"],
  sector_remap_v25_community_civic: ["organization_id"],
  user_roles: ["user_id"],
};

export function tableKey(table: string): string[] {
  return TABLE_KEYS[table] ?? ["id"];
}
