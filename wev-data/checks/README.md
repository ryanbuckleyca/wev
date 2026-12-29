# Checks: what the AI got right, judged by a person

Every answer the AI fills in for a job or an employer is checked here by a
person. You read what it answered next to what it read, and mark each answer.
The scores tell us which prompts or rules to fix next, and your marks become
the answer key every later change is tested against.

```text
checks/
  README.md            this page, with the progress table
  jobs/                one file per job: basics, details, skills, then the posting
  orgs/                one file per employer: profile as stored, profile re-read, membership
  membership_list.md   employers the assessor could not confirm (one list)
  tools/               the scripts that build and score the files (you never need to open these)
```

## Where things stand

Run `.venv/bin/python wev-data/checks/tools/status.py` (from the repo root)
after a session: it renames each file by its status and updates these tables.

<!-- status:start -->

| Files               | To do | Half done | Done |
| ------------------- | ----- | --------- | ---- |
| Jobs (`jobs/`)      | 34    | 16        | 0    |
| Employers (`orgs/`) | 30    | 0         | 17   |

| Check (block)                       | Left | Reviewed | Time left (about) |
| ----------------------------------- | ---- | -------- | ----------------- |
| Jobs: basics                        | 0    | 10       | –                 |
| Jobs: details                       | 50   | 0        | 2.5 h             |
| Jobs: skills                        | 34   | 16       | 2.8 h             |
| Employers: profile as stored        | 0    | 10       | –                 |
| Employers: profile re-read          | 0    | 16       | –                 |
| Employers: membership               | 30   | 0        | 2.0 h             |
| Membership list (assessor's doubts) | 0    | 0        | –                 |

<!-- status:end -->

## How a file works

Each file holds one block per check, so you read a posting (or open an
employer's website) once and judge everything about it together. The top of
the file says which blocks are done:

```text
# Cook – Coop La Mauve
id: …
language: fr
link: …

basics reviewed: yes
details reviewed: no
skills reviewed: no
```

In each block, replace every `?` with a verdict (the block's guide says which),
add what the model missed, then set that block's line to `yes`. You can do one
block across many files, then the next: each score counts only the blocks
marked `yes`.

File names start with their status, so sorting a folder by name puts the work
left at the top:

- `1-todo_` no block reviewed yet (verdicts already in it are the model's or my
  suggestions: check them)
- `2-half_` some blocks reviewed
- `3-done_` every block reviewed

You never rename a file yourself: set the `reviewed` lines, then run
`status.py`.

## The blocks

| File     | Block      | What you judge                                                                                                              | Judged against                          | Score with (in `tools/`)                         |
| -------- | ---------- | --------------------------------------------------------------------------------------------------------------------------- | --------------------------------------- | ------------------------------------------------ |
| job      | basics     | language, summary, work type, SSE                                                                                           | the posting                             | `fields/score.py`                                |
| job      | details    | qualifications, benefits, employment type, place; the languages the job needs (your own answer, until the model reads them) | the posting                             | `details/score.py`                               |
| job      | skills     | each skill the model listed, and the ones it missed                                                                         | the posting                             | `skills/score.py`                                |
| employer | stored     | the stored name, SSE, sector, governance, mission, description, values                                                      | what the model read, shown in the block | `fields/score.py`                                |
| employer | check      | the same answers, re-read by the current code                                                                               | the employer's website                  | `wev-scraper`: `scripts.check_employers --score` |
| employer | membership | can people beyond the board join and vote?                                                                                  | the employer's website                  | `membership/score.py`                            |

The 50 job files are the same 50 postings (25 English, 25 French) for every
job block. `membership_list.md` is the assessor's own list of doubts, worked
as one page.

## Where to start (most useful first)

1. **Skills, French.** The French numbers rest on 5 postings; at least 15
   more make them trustworthy.
2. **Membership** (30 employers). Nobody has checked whether the about 1,700
   employers stored as member-governed non-profits really are; this tells us how often the label
   is right. About 4 minutes each, on the employer's website.
3. **Details** (50 jobs). Qualifications and benefits have never been
   measured. About 3 minutes each, in job files you already know from the
   skills block.
4. **Profile re-read** (16 reviewed, more to add). Descriptions were right
   about 1 time in 5: the weakest answer we have. (The 29 Dec re-check ran on
   the fallback model, gemini-3.5-flash-lite, because flash was over its daily
   limit, so these shares mostly measure flash-lite.) To check more employers (it
   calls the model, writes nothing to the database):
   `cd wev-scraper && venv/bin/python -m scripts.check_employers --limit 30`

About 25–30 reviewed blocks per check is where a score stops moving by 10
points with each mistake.

## Confirm lists (decisions, not measurements)

Some scripts ask a person to confirm what the AI guessed before anything is
written. They live in `wev-scraper/reviews/` (kept on this computer only):

- `pay_reread_<time>.md`: salaries the reader had to interpret.
- `sector_resort_<time>.md`: sector moves, plus the employers it left alone.
- `reposts_<time>.md`: possible copies of the same job.

## Adding a check

Add a block to `JOB_BLOCKS` or `ORG_BLOCKS` in `tools/review_files.py`. Have the
check's script write its own file text with `write_block(path_for(JOBS, key),
"<block>", text)` and read it back with `read_block`: the text is shaped as if
the check had a file of its own (title, header, `reviewed:` line, sections,
posting), and the other blocks are left alone.
