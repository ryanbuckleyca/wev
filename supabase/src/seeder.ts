import { type SupabaseClient, createClient } from "@supabase/supabase-js";
import type { Database, TableInsert } from "./database.types";
import {
  createSeedDataset,
  type SeedTables,
  type SourceInsert,
} from "./dataset";
import { isLocalDatabaseUrl, isTestDatabaseUrl } from "./test-database";
import fs from "node:fs";
import path from "node:path";

export interface SupabaseDatabaseConfig {
  projectRef: string;
  secretKey: string;
  supabaseUrl: string;
}

type ClearTable = {
  column: string;
  name:
    | "bookmarks"
    | "job_matches"
    | "jobs"
    | "organizations"
    | "profiles"
    | "scrape_runs"
    | "sources"
    | "user_roles";
};

const CLEAR_TABLES: ClearTable[] = [
  { name: "bookmarks", column: "job_id" },
  { name: "job_matches", column: "job_id" },
  { name: "jobs", column: "id" },
  { name: "organizations", column: "id" },
  { name: "profiles", column: "id" },
  { name: "scrape_runs", column: "id" },
  { name: "sources", column: "id" },
  { name: "user_roles", column: "user_id" },
];

const INSERT_BATCH_SIZE = 50;
// Smaller batches avoid hitting PostgREST statement timeouts when upserting
// large vector payloads (1024-dim embeddings). 100 rows ≈ ~400KB per request.
const ESCO_UPSERT_BATCH_SIZE = 100;

type EscoIndexSkillRecord = {
  concept_uri: string;
  skill_type?: string;
  reuse_level?: string;
  preferred_label?: { en?: string; fr?: string };
  alternative_label?: { en?: string[]; fr?: string[] };
  description?: { en?: string; fr?: string };
  scope_note?: { en?: string; fr?: string };
  // Backup format support
  preferred_label_en?: string;
  preferred_label_fr?: string;
  alternative_label_en?: string[];
  alternative_label_fr?: string[];
  description_en?: string;
  description_fr?: string;
  scope_note_en?: string;
  scope_note_fr?: string;
  embedding?: number[];
  updated_at?: string;
};

type EscoSkillsPayload = {
  skills: EscoIndexSkillRecord[];
};

function assertExpectedProjectRef(
  supabaseUrl: string,
  expectedProjectRef: string,
): void {
  const actualProjectRef = new URL(supabaseUrl).hostname.split(".")[0];
  if (actualProjectRef !== expectedProjectRef) {
    throw new Error(
      `Refusing to seed ${actualProjectRef}. Expected Supabase project ref ${expectedProjectRef}.`,
    );
  }
}

/**
 * Throw unless this database may be cleared: wev-test, an empty local
 * database, or the hosted project named by projectRef (staging).
 */
export async function assertSafeToWipe(
  supabaseUrl: string,
  projectRef: string,
  hasData: () => Promise<boolean>,
): Promise<void> {
  if (!isLocalDatabaseUrl(supabaseUrl)) {
    assertExpectedProjectRef(supabaseUrl, projectRef);
    return;
  }
  // CI's throwaway stack starts empty, so it passes the data check below.
  if (isTestDatabaseUrl(supabaseUrl, {})) return;
  if (await hasData()) {
    throw new Error(
      `Refusing to wipe ${supabaseUrl}: it holds jobs or organizations, and the main local database is the source of truth. ` +
        "Use the test database instead: npm run test:db:reset",
    );
  }
}

async function hasJobsOrOrganizations(
  client: SupabaseClient<Database>,
): Promise<boolean> {
  for (const table of ["jobs", "organizations"] as const) {
    const { data, error } = await client.from(table).select("id").limit(1);
    if (error) throw new Error(`Failed checking ${table}: ${error.message}`);
    if (data.length > 0) return true;
  }
  return false;
}

function createDatabaseClient({
  secretKey,
  supabaseUrl,
}: Pick<
  SupabaseDatabaseConfig,
  "secretKey" | "supabaseUrl"
>): SupabaseClient<Database> {
  return createClient<Database>(supabaseUrl, secretKey, {
    auth: { persistSession: false },
  });
}

async function clearTable(
  client: SupabaseClient<Database>,
  { name, column }: ClearTable,
): Promise<void> {
  const { error } = await client.from(name).delete().not(column, "is", null);
  if (error) {
    // If the table doesn't exist yet, we don't need to clear it.
    if (
      error.message.includes("Could not find the table") ||
      error.message.includes("does not exist")
    ) {
      console.log(`▶ Skipping clear for ${name} (table not found)`);
      return;
    }
    throw new Error(`Failed clearing ${name}: ${error.message}`);
  }
}

async function insertRows<Row>(
  tableName: string,
  rows: Row[],
  insertBatch: (batch: Row[]) => Promise<{ error: { message: string } | null }>,
): Promise<void> {
  if (rows.length === 0) {
    return;
  }

  for (let index = 0; index < rows.length; index += INSERT_BATCH_SIZE) {
    const batch = rows.slice(index, index + INSERT_BATCH_SIZE);
    const { error } = await insertBatch(batch);
    if (error) {
      throw new Error(`Failed seeding ${tableName}: ${error.message}`);
    }
  }
}

async function clearTables(client: SupabaseClient<Database>): Promise<void> {
  for (const table of CLEAR_TABLES) {
    await clearTable(client, table);
  }
}

async function seedTables(
  client: SupabaseClient<Database>,
  tables: SeedTables,
): Promise<void> {
  await insertRows("sources", tables.sources, async (batch) =>
    client.from("sources").insert(batch),
  );
  await insertRows("organizations", tables.organizations, async (batch) =>
    client.from("organizations").insert(batch),
  );
  await insertRows("jobs", tables.jobs, async (batch) =>
    client.from("jobs").insert(batch),
  );
  await insertRows("profiles", tables.profiles, async (batch) =>
    client.from("profiles").insert(batch),
  );
  await insertRows("user_roles", tables.userRoles, async (batch) =>
    client.from("user_roles").insert(batch),
  );
  await insertRows("scrape_runs", tables.scrapeRuns, async (batch) =>
    client.from("scrape_runs").insert(batch),
  );
  await insertRows("job_matches", tables.jobMatches, async (batch) =>
    client.from("job_matches").insert(batch),
  );
  await insertRows("bookmarks", tables.bookmarks, async (batch) =>
    client.from("bookmarks").insert(batch),
  );
}

/**
 * The seed gives some organizations fixed ids (1, 2, 3...). Inserting a row
 * with its own id does not move the database's "next id" counter, so the next
 * organization added without an id would be handed id 1 again and fail. This
 * moves the counter past the highest id already in the table.
 */
export async function advanceIdCounters(
  client: Pick<SupabaseClient<Database>, "rpc">,
): Promise<void> {
  const { error } = await client.rpc("reset_restore_identity_sequences");
  if (error) {
    throw new Error(`Failed advancing id counters: ${error.message}`);
  }
}

function findEscoSkillsIndexPath(): string {
  const candidates = [
    path.resolve(__dirname, "../backups/backup_public_esco_skills.json"),
    path.resolve(
      process.cwd(),
      "supabase/backups/backup_public_esco_skills.json",
    ),
    path.resolve(__dirname, "../seed/esco_skills_index.json"),
    path.resolve(process.cwd(), "supabase/seed/esco_skills_index.json"),
    path.resolve(process.cwd(), "seed/esco_skills_index.json"),
  ];

  const match = candidates.find((candidate) => fs.existsSync(candidate));
  if (!match) {
    throw new Error(
      "Missing ESCO skills seed file. Expected supabase/seed/esco_skills_index.json or supabase/backups/backup_public_esco_skills.json from repo root.",
    );
  }
  return match;
}

function parseEscoSkillsPayload(filePath: string): EscoIndexSkillRecord[] {
  const raw = fs.readFileSync(filePath, "utf-8");
  const payload = JSON.parse(raw);

  // Handle backup format (plain array) or index format ({ skills: [] })
  const records = Array.isArray(payload) ? payload : payload.skills;

  if (!Array.isArray(records)) {
    throw new Error(`Invalid ESCO skills payload at ${filePath}`);
  }
  return records.filter((skill) => !!skill?.concept_uri);
}

function toEscoDbRow(
  skill: EscoIndexSkillRecord,
  timestamp: string,
): TableInsert<"esco_skills"> {
  return {
    concept_uri: skill.concept_uri,
    skill_type: skill.skill_type ?? null,
    reuse_level: skill.reuse_level ?? null,
    preferred_label_en:
      skill.preferred_label_en ??
      skill.preferred_label?.en ??
      skill.preferred_label?.fr ??
      null,
    preferred_label_fr:
      skill.preferred_label_fr ??
      skill.preferred_label?.fr ??
      skill.preferred_label?.en ??
      null,
    alternative_label_en:
      skill.alternative_label_en ?? skill.alternative_label?.en ?? [],
    alternative_label_fr:
      skill.alternative_label_fr ?? skill.alternative_label?.fr ?? [],
    description_en: skill.description_en ?? skill.description?.en ?? null,
    description_fr: skill.description_fr ?? skill.description?.fr ?? null,
    scope_note_en: skill.scope_note_en ?? skill.scope_note?.en ?? null,
    scope_note_fr: skill.scope_note_fr ?? skill.scope_note?.fr ?? null,
    embedding: Array.isArray(skill.embedding)
      ? `[${skill.embedding.join(",")}]`
      : (skill.embedding ?? null),
    updated_at: skill.updated_at ?? timestamp,
  };
}

async function seedEscoSkills(client: SupabaseClient<Database>): Promise<void> {
  const filePath = findEscoSkillsIndexPath();
  const records = parseEscoSkillsPayload(filePath);
  const timestamp = new Date().toISOString();

  if (records.length === 0) {
    throw new Error(`ESCO skills payload is empty at ${filePath}`);
  }

  console.log(
    `▶ Seeding esco_skills from ${filePath} (${records.length} skills)`,
  );

  for (let i = 0; i < records.length; i += ESCO_UPSERT_BATCH_SIZE) {
    const chunk = records
      .slice(i, i + ESCO_UPSERT_BATCH_SIZE)
      .map((skill) => toEscoDbRow(skill, timestamp));
    const { error } = await client
      .from("esco_skills")
      .upsert(chunk, { onConflict: "concept_uri" });

    if (error) {
      throw new Error(`Failed seeding esco_skills: ${error.message}`);
    }
  }

  console.log("✅ Seeded esco_skills.");
}

/**
 * Clears and seeds the database with the provided (or default) dataset.
 * Supports injecting live production sources into the staging environment.
 */
export async function resetAndSeedDatabase(
  config: SupabaseDatabaseConfig,
  sourceOverrides?: SourceInsert[],
): Promise<void> {
  const client = createDatabaseClient(config);
  await assertSafeToWipe(config.supabaseUrl, config.projectRef, () =>
    hasJobsOrOrganizations(client),
  );
  const dataset = createSeedDataset(new Date(), sourceOverrides);

  await clearTables(client);
  await seedTables(client, dataset.tables);
  await advanceIdCounters(client);
  await seedEscoSkills(client);
}
