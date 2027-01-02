/**
 * Shared types for bulletin data. Supabase client is server-only — see lib/supabase-server.ts.
 * Do not add any env vars or createClient here; they would be exposed to the client bundle.
 */

import type { LanguageRequirement } from '@/lib/bulletin/job-language';

export interface CompensationMeta {
  confidence: number;
  raw: string;
  currency: string | null;
  notes?: string;
}

export interface JobPosting {
  id: string;
  job_title: string;
  organization: string;
  location: string;
  municipality: string | null;
  province: string | null;
  /** Every place the job is in, main place first (see lib/bulletin/job-places.ts). */
  location_municipalities?: (string | null)[] | null;
  location_provinces?: (string | null)[] | null;
  location_links?: (string | null)[] | null;
  work_type: 'remote' | 'hybrid' | 'office';
  /** Null when the source gave no date; the board then hides the job, except in local all-time view. */
  date_posted: string | null;
  close_date: string | null;
  wage: string | null;
  listing_url: string;
  employment_type?: string | null;
  summary?: string | null;
  is_sse?: boolean;
  /** Generated column: true when structured or text compensation is present. */
  has_compensation?: boolean | null;
  source?: string | null;
  organization_id?: number | null;
  organization_slug?: string | null;
  /** The employer's country code (CA, US...); null when nobody has checked. */
  org_country?: string | null;
  values?: string[];
  skills?: string[];
  /** Pre-resolved skill labels keyed by concept URI, injected by /api/bulletin */
  skill_labels?: Record<
    string,
    { term: string; definition: string | null; scope_note: string | null }
  >;
  unit_text?: 'HOUR' | 'DAY' | 'WEEK' | 'MONTH' | 'YEAR' | null;
  /** Stored as bigint cents in the DB. Supabase JS client returns this as number. */
  min_value?: number | null;
  /** Stored as bigint cents in the DB. Supabase JS client returns this as number. */
  max_value?: number | null;
  hours_per_week?: number | null;
  /** The language the posting is written in (en, fr, or bilingual = written in both). */
  language?: string | null;
  /** Language(s) needed to do the job: en (English only), fr (French only) or bilingual. */
  language_needed?: string | null;
  /** The languages the posting states, each required or an asset, with its words. */
  language_required?: LanguageRequirement[] | null;
  /** Metadata from the compensation extraction pipeline. Reserved for future use. */
  compensation_meta?: CompensationMeta | null;
}

export interface JobMatchData {
  score: number;
  value_score?: number | null;
  skill_score?: number | null;
  work_type_score?: number | null;
  location_score?: number | null;
  shared_values: string[];
  shared_skills?: string[];
}

export interface ScrapeRun {
  id: string;
  run_at: string;
}
