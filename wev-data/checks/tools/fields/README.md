# Field extraction check

How accurate is everything else the AI fills in for a posting and its
organization? Skills and details have their own blocks; this covers the
rest, on the same postings. Its answers sit in two blocks: "basics" in each job
file (`checks/jobs/`) and "stored" in the employer's file (`checks/orgs/`).

## Steps

1. `.venv/bin/python wev-data/checks/tools/fields/build.py` adds the two blocks
   for every posting whose skills are reviewed. It never overwrites an
   existing block. `--migrate` rebuilds existing blocks in the current layout
   and keeps every verdict, correction, note and flag.
2. The two blocks are reviewed separately:
   - **Basics** (job file): language, summary, work type and SSE status. All can be judged from the posting text in the file (the
     sentences that say where the work happens are pulled out for you). When
     done, set `basics reviewed: yes`.
   - **Profile as stored** (employer file): name, SSE status, sector, governance, mission,
     description and work values (a job's values are its employer's). The
     model took these from a web search about the employer and its website.
     Under "What the model read", the file shows, for each field, the saved
     assessment that wrote it: the search, every source with its link, the
     text the model was given, and what the values step found on the
     employer's own pages. Judge each field against that: if the evidence
     doesn't support it, it's `wrong`. Employers assessed before the evidence
     was kept say "No saved evidence"; check those on the website, or wait
     until they are re-assessed. When done, set `stored reviewed: yes`.
3. Replace every `?` with `ok`, `wrong` or `unsure`. For a `wrong`, write the
   right answer under "Corrections".
4. `.venv/bin/python wev-data/checks/tools/fields/score.py` prints the share right
   for each field. Only confirmed parts count; drafts are listed apart.

## The fields

| Field           | Filled in by       | It's `ok` when                                                                                                                                                                                                                    |
| --------------- | ------------------ | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| language        | job model          | `en`, `fr` or `bilingual` matches the posting text. Bilingual means the posting asks for both languages.                                                                                                                          |
| summary         | job model          | One sentence that correctly describes the work and its impact. Wrong facts, or describing only the employer or the pay, is `wrong`.                                                                                               |
| work type       | location model     | `office` (on site), `hybrid` or `remote` matches what the posting says. If the posting doesn't say, `office` is the stored default; mark `unsure`.                                                                                |
| posting SSE     | job model          | Whether the job is in the social and solidarity economy (nonprofit, co-op, mutual, union and so on, not government or a regular business).                                                                                        |
| org name        | organization match | The employer's real name, as it names itself (e.g. Intellectual Disabilities Society, not a location-qualified variant).                                                                                                          |
| org SSE         | organization model | Same as posting SSE, for the employer.                                                                                                                                                                                            |
| sector          | organization model | The organization's main field of work fits the sector's definition.                                                                                                                                                               |
| governance      | organization model | Who owns and controls the organization fits the category and subtype definitions. Most organizations here are non-profits; check co-ops, unions, land trusts and credit unions closely.                                           |
| mission         | organization model | The organization's real mission, from its own site, not invented. `(empty)` is `ok` only if the organization publishes none.                                                                                                      |
| values found    | organization model | The values copied from the employer's site, as published, are all of them, even when written as a sentence rather than a list. `(none)` is `ok` only if it publishes none. A missed value is `wrong`: write it under Corrections. |
| work value      | organization model | The employer's own published values support it (its website). Every job at the employer shows these. One verdict per value.                                                                                                       |
| org description | organization model | A correct, factual description of the organization.                                                                                                                                                                               |

Judge from the evidence in the file. The evidence comes from
`organization_assessment_evidence`, read from the latest backup
(`npm run backup`, then `build.py --migrate` to refresh the files). To review
employers re-assessed in your local database first (`supabase start`, then
`wev-scraper/reprocess_by_model.py --org-id ...` without `--prod`), use
`build.py --migrate --local`: postings, employers and evidence then come from
the local database (`LOCAL_DB_URL`, default Supabase's local Postgres). Where an
employer field has no saved evidence, it may need the organization's website;
if you can't check it, mark `unsure`.

## Drafts

Files may come pre-filled by Claude, with `drafted: claude` in the notes.
They stay `basics reviewed: no` / `stored reviewed: no` until you've checked them, and the score lists them
apart. An AI checking an AI tends to be generous, so check the `ok`s.
