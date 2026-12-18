# Checks: what the AI got right, judged by a person

Every answer the AI fills in for a posting or an employer has a check here.
You read what it answered next to what it read, and mark each answer. The
scores tell us which prompts or rules to fix next, and your marks become the
answer key every later change is tested against.

## Where things stand

Run `.venv/bin/python wev-data/checks/status.py` (from the repo root) after a
session: it renames each file by its status and updates this table.

<!-- status:start -->
| Check | To do | Half done | Done | Time left (about) |
| --- | --- | --- | --- | --- |
| Skills | 34 | 0 | 16 | 2.8 h |
| Posting details | 50 | 0 | 0 | 2.5 h |
| Fields | 0 | 0 | 10 | – |
| Employers | 6 | 0 | 10 | 36 min |
| Membership sample | 30 | 0 | 0 | 2.0 h |
| Membership (assessor's list) | 0 | 0 | 0 | – |
<!-- status:end -->

File names start with their status, so sorting a folder by name puts the
work left at the top:

- `todo_` not reviewed yet (verdicts already in the file are the model's or my
  suggestions: check them)
- `half_` one of the file's two parts is reviewed (field check only)
- `done_` every part is marked `reviewed: yes`

You never rename a file yourself: set `reviewed: yes` in it, then run
`status.py`.

## The checks

| Folder                       | What you judge                                                                                           | Judged against                                          | Score with                                       |
| ---------------------------- | -------------------------------------------------------------------------------------------------------- | ------------------------------------------------------- | ------------------------------------------------ |
| [skills/](skills/README.md)  | each skill the model listed, and the ones it missed                                                      | the posting text                                        | `skills/score.py`                                |
| [details/](details/build.py) | qualifications, benefits, employment type, place, languages the job needs                                | the posting text                                        | `details/score.py`                               |
| [fields/](fields/README.md)  | language, summary, work type, SSE; the employer's name, sector, governance, mission, description, values | the posting, and what the model read about the employer | `fields/score.py`                                |
| `employers/`                 | the employer answers again, from the current code                                                        | the employer's own website                              | `wev-scraper`: `scripts.check_employers --score` |
| `membership/orgs/`           | can people beyond the board join and vote? (a sample of member-governed employers)                       | the employer's own website                              | `membership/score.py`                            |
| `membership/review.md`       | employers the assessor could not confirm                                                                 | the employer's own website                              | (the list itself)                                |

The skills, details and fields checks use the same 50 postings (25 English, 25
French), so after the first one you already know each posting.

## Where to start (most useful first)

1. **Skills, French** (20 left). The French numbers rest on 5 postings; at
   least 15 more make them trustworthy.
2. **Membership sample** (30). Nobody has checked whether the 1,742
   "member-governed" employers really are; this tells us how often the label
   is right. About 4 minutes each, on the employer's website.
3. **Posting details** (50). Qualifications and benefits have never been
   measured. About 3 minutes each; you know the postings from the skills check.
4. **Employers** (6 left, then more). Descriptions were right 3 times in 10:
   the weakest answer we have. To check more employers (it calls the model,
   writes nothing to the database):
   `cd wev-scraper && venv/bin/python -m scripts.check_employers --prod --limit 30`

About 25–30 reviewed files per check is where a score stops moving by 10 points
with each mistake.

## Confirm lists (decisions, not measurements)

Some scripts ask a person to confirm what the AI guessed before anything is
written. They live in `wev-scraper/reviews/` (kept on this computer only):

- `pay_reread_<time>.md`: salaries the reader had to interpret.
- `sector_resort_<time>.md`: sector moves, plus the employers it left alone.
- `reposts_<time>.md`: possible copies of the same job.

## Adding a check

Name review files with `review_files.new_path` (they start as `todo_`), find
them with `review_files.find` (any status), and add the folder to `CHECKS` in
`status.py`.
