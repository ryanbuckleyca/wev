# Scripts

Post-processing scripts for jobs already in the database.

All scripts default to the **test database**. Pass `--prod` or set `USE_PROD_DB=1` to target production.

---

## Skills tagging — vector embeddings

Jobs are tagged with ESCO skills via Jina v3 vector embeddings. Job text is embedded and matched against the full ESCO skill taxonomy using cosine similarity. Results are written to `job_skills` (all matches above the score floor) and `jobs.skills` (top 10).

Runs automatically after every scrape when `SHOULD_TAG_SKILLS=1`.

**To run manually:**

```bash
python -m scripts.tag_esco_skills_vector --limit 10        # 10 most recent jobs
python -m scripts.tag_esco_skills_vector --job-ids <uuid>  # specific jobs
python -m scripts.tag_esco_skills_vector --backfill        # all untagged jobs
python -m scripts.tag_esco_skills_vector --backfill --retag  # retag everything
python -m scripts.tag_esco_skills_vector --dry-run
python -m scripts.tag_esco_skills_vector --prod
```

**Env flags:**

| Flag                     | Effect                              |
| ------------------------ | ----------------------------------- |
| `SHOULD_TAG_SKILLS=1`    | Enable skills tagging               |
| `SHOULD_RE_TAG_SKILLS=1` | Retag jobs that already have skills |

---

## unified_post_processor.py

The primary post-processor. Called automatically by `scrape.py` after each scrape. Can also be run directly.

One LLM call per batch extracts **summary**, **skills**, and **SSE classification** together.

Work values are **not** read from postings. A job's values are its employer's:
`organizations.values_list` / `values_rated`, filled by the organization
assessment from the employer's own website. Matching and job cards read them
through the job's `organization_id`.

```bash
python scripts/unified_post_processor.py --task all
python scripts/unified_post_processor.py --task summary
python scripts/unified_post_processor.py --task sse
python scripts/unified_post_processor.py --task all --page-limit 50
python scripts/unified_post_processor.py --job-id <uuid>
python scripts/unified_post_processor.py --dry-run --verbose
```

`--task` options: `all`, `summary`, `sse`, `language`, `skills`, `terms`

Jobs that already have data for the requested task are skipped unless the relevant reprocess flag is set.

---

## classify_existing_jobs.py

SSE classification only. Each job gets its own Gemini API call with Google Search grounding for accurate org research.

Requires `GEMINI_API_KEY`.

```bash
python scripts/classify_existing_jobs.py
python scripts/classify_existing_jobs.py --limit 50
python scripts/classify_existing_jobs.py --job-id <uuid>
python scripts/classify_existing_jobs.py --delay 1.0
python scripts/classify_existing_jobs.py --quiet
SHOULD_RE_CLASSIFY=1 python scripts/classify_existing_jobs.py
```

---

## geocode_existing_jobs.py

Re-parses location strings using LLM to populate `municipality`, `province`, `is_remote`, and `work_type`. Requires `SHOULD_GEOCODE=1`.

```bash
SHOULD_GEOCODE=1 python scripts/geocode_existing_jobs.py
SHOULD_GEOCODE=1 python scripts/geocode_existing_jobs.py --limit 50
SHOULD_GEOCODE=1 python scripts/geocode_existing_jobs.py --prod
```

---

## Job matches — Python helpers

`job_matches` is maintained by **Postgres triggers** when `profiles` / `jobs` change. Implementation details: **`wev-bulletin/lib/match-calculator.ts`** and **`wev-bulletin/supabase/migrations/`**.

**Values:** matching scores the employer's values (`organizations.values_list` / `values_rated`). Changing an organization's values re-scores its SSE jobs (`trg_org_values_changed`); `jobs.values` is no longer read or written.

### calculate_matches.py

Calls **`recalculate_matches_for_user` / `recalculate_matches_for_job`** over the Supabase API (`rpc()`), i.e. the **same PL/pgSQL** as the triggers. Requires migration **`20260328120000_grant_recalculate_match_rpcs.sql`** applied (`GRANT EXECUTE` for `service_role`).

- `--user-id` — one user, all jobs (`--limit` is ignored).
- `--job-id` — one job, all users.
- `--all` — RPC per profile (expensive); optional **`--limit`** caps how many profiles are processed.

```bash
python scripts/calculate_matches.py --user-id <uuid>
python scripts/calculate_matches.py --job-id <uuid>
python scripts/calculate_matches.py --all
python scripts/calculate_matches.py --all --limit 500
```

### match_recent_jobs.py

Runs **`calculate_matches_for_job`** from `calculate_matches.py` (Postgres RPC) on the N most recent jobs.

```bash
python scripts/match_recent_jobs.py
python scripts/match_recent_jobs.py --limit 10
```

### matching_engine.py

Optional hooks (`on_job_tagged_or_updated`, `on_user_values_updated`) that call the same RPCs — use only if something outside the DB must nudge matching; triggers already cover normal updates.

---

## review_org_domain_duplicates.py

Interactive terminal review for orgs that share an employer website domain.
One conflict at a time — pick the survivor, skip, or quit (resume with `--start`).

When rows disagree on city (national org noise), you can look up HQ via the same
Tavily-grounded assessor before merging.

```bash
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_org_domain_duplicates --prod
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_org_domain_duplicates --prod --dry-run
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_org_domain_duplicates --prod --start 12
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_org_domain_duplicates --prod --always-lookup-hq
```

Keys: `1..N` keep that row, `h` / `h N` HQ lookup, `u N` / `u N field=value` edit a
row (repeat for multiple orgs), `s` skip, `i <id>` keep by id, `q` quit.
Editable fields: `website`, `name`, `municipality`, `province`, `location`
(empty value clears). Updating `location` / `municipality` / `province`
re-geocodes via Geocodio and rewrites lat/lng/accuracy like assessment.
On merge, discarded names are promoted onto the survivor’s `alternative_names`
(requires migration `organizations_alternative_names`). On merge, if cities
differ you’re prompted to look up HQ first (default yes).

---

## merge_duplicate_organizations.py

Finds organizations that share a normalized name, buckets them into
`auto-merge` / `review` / `skip`, and optionally merges the safe ones.

```bash
# Terminal dump of clusters that cannot auto-merge (review + skip)
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.merge_duplicate_organizations \
  --prod --dry-run --needs-review

# Walk those clusters one at a time (Enter = next, q = quit)
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.merge_duplicate_organizations \
  --prod --dry-run --interactive

# Apply only the auto-merge bucket after review
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.merge_duplicate_organizations \
  --prod --apply-auto-merge
```

---

## review_near_duplicate_jobs.py

Interactive review for **near-duplicate jobs**: same employer, similar titles,
posted around the same time, different listing URLs. Keep one (or several) rows;
delete the rest.

Exact `listing_url` dupes stay with `cleanup_job_duplicates.py`. Different cities
only cluster when descriptions are also similar (multi-office copies of one req).

**Scrape-time:** `save_job` already auto-skips _confident_ clones (same role title +
near-identical / shared-prefix description, different URL) so Eco Canada-style
multi-ID relists do not insert. This review tool still covers softer matches
(retitles, cross-board rewrites) that need a human.

```bash
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_near_duplicate_jobs --prod
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_near_duplicate_jobs --prod --dry-run
CONFIRM_PROD_RUN=YES ./venv/bin/python -m scripts.review_near_duplicate_jobs --prod --start 3
```

Keys: `1..N` keep that row, `k 1 2` keep several and delete the rest,
`l N` re-lookup location from that row's scraped description + Geocode,
`s` skip, `i <uuid>` keep by id, `q` quit.

---

## cleanup_job_duplicates.py

Finds duplicate jobs by `listing_url` and deletes all but the row with the most data.

```bash
python scripts/cleanup_job_duplicates.py --dry-run
python scripts/cleanup_job_duplicates.py
python scripts/cleanup_job_duplicates.py --prod --dry-run
python scripts/cleanup_job_duplicates.py --prod
```

---

## Common env flags

| Flag                         | Effect                                     |
| ---------------------------- | ------------------------------------------ |
| `SHOULD_CLASSIFY=1`          | Run SSE classification                     |
| `SHOULD_RE_CLASSIFY=1`       | Re-classify already-classified jobs        |
| `SHOULD_GEOCODE=1`           | Run geocoding                              |
| `SHOULD_RE_GEOCODE=1`        | Re-geocode already-geocoded jobs           |
| `SHOULD_SUMMARIZE=1`         | Generate summaries                         |
| `SHOULD_RE_SUMMARIZE=1`      | Regenerate existing summaries              |
| `SHOULD_TAG_SKILLS=1`        | Tag ESCO skills via vector embeddings      |
| `SHOULD_RE_TAG_SKILLS=1`     | Retag jobs that already have skills        |
| `SHOULD_OVERRIDE_EXISTING=1` | Overwrite existing jobs on scrape          |
| `CONFIRM_PROD_RUN=YES`       | Skip interactive prompt for `--prod` in CI |

---

## report_thin_postings.py

Read-only. Lists saved jobs with too little posting text to use (under
`MIN_POSTING_CHARS` in `utils/job_quality.py`, after removing the job board's
details block), with their links, so a person can check each one. New postings
like these are held at scrape time and listed under "NEEDS MANUAL REVIEW" in the
scrape summary instead of being saved.

```bash
python -m scripts.report_thin_postings              # test database
python -m scripts.report_thin_postings --csv thin.csv
python -m scripts.report_thin_postings --prod
```
