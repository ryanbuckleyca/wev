# Improving the AI-filled data: what to do, in order

Updated 2026-12-16. One loop, repeated: **measure → find the pattern in
what's wrong → fix the prompt or code → re-run → measure again.** Each review
file is only useful if its wrong answers lead to a fix and a re-measure.

## Where things stand

Confirmed by you (field check: 10 postings; skill check: 16 postings, 11 English and 5 French).

| What job seekers see    | Right now  | Status                                                                       |
| ----------------------- | ---------- | ---------------------------------------------------------------------------- |
| Skills (FR postings)    | 82% / 70%  | 5 files updated to production's skills after #284 (no English labels left)   |
| Skills (EN postings)    | 93% / 52%  | 11 confirmed. Missed skills: postings cut at 8,000 characters, merged skills |
| Mission                 | 50%        | Production still holds November's answers: re-checking in employer_check     |
| Work type               | 60% → 100% | Fixed by #270: all 10 right with current rules; production already updated   |
| Employer description    | 78%        | Next fix: copy "Who we are" word for word                                    |
| Org name                | 67%        | 1 of 3 is the CSI bug (NABORS); 2 are long official names (self-name rule)   |
| Summary, sector, values | 88–89%     | Good enough for now                                                          |
| Language, SSE status    | 100%       | Done                                                                         |
| Governance              | 3 of 10    | Can't measure: 7 of 10 were "unsure", for you too                            |

For skills, the first number is precision (skills listed that are right) and the second
is recall (real skills found).

**Model compare is finished** (flash first, flash-lite as backup) and has been
replaced by `employer_check/`: one answer per employer from the current code,
judged `ok`/`wrong`/`unsure` (`scripts.check_employers`). Your verdicts carried over.

---

## Skills: decisions (2026-12-15)

Decided, and written into the report's skill definition
(sections/skill_merging.py) and skill_check/README.md:

- A skill is named from the posting's own words, one label per skill named
  (coaching, mentoring and training are three). ESCO and ESDC decide what is
  in or out, never the name.
- Traits, attitudes and generic skills (communication, teamwork) are out.
- Licences and certifications move to qualifications, kind "credential".
- Each skill keeps the exact quote it came from (`{label, quote}`).
- Skill groups are named in English, with the French wording beside them.

Still to do, one at a time, each with your OK:

1. ~~Re-mark the reviewed files for credentials; re-score.~~ Done: EN 93% / 52%, FR 82% / 70% (16 files).
2. Prompt change (branch skills-credentials-quotes): credentials, one label per
   skill, quote per skill, whole postings read as plain text. First re-test (v6):
   95% of skills in the posting text, 0 of 15 known-wrong, but only 58% of
   reviewed skills found. A completeness rule and smaller batches are being tested.
3. Group naming in English (naming.py); merge Microsoft 365 with Microsoft
   Office (skill_synonym_overrides.json).
4. Report wording: copied-vs-AI sentence, the two column pairs, the CSLS
   paragraph, name the review file. (~~the 38%~~: now computed, 26%.)
5. Record model, prompt version and date on each job (new columns).
6. Later: required vs preferred flag; "or" lists as one group.
7. ~~Yours: 14 translation pairs.~~ Decided 2026-12-16. Still open: undo
   "treatment plan development ↔ plan d'intervention"?

Why English skills are missed: the model saw only the first 8,000 characters
of the stored HTML (21% of English postings are longer; one kept 1,380
characters of text after an embedded image), and merged lists into one skill.
Fisheries Program Manager alone has 29 real skills.

New bugs found in review:

- GoodWork titles: 2 of 3 sampled GoodWork postings were saved with a sentence
  or a date as the title (en-21b60dae, en-9b7b8a00).
- CSI postings matched to the wrong employer: repair by re-scraping after
  #286 merges (the re-scrape tool can't save until then).

---

## Your part (only you can do these)

### 1. Merge #284 once CodeRabbit is done (5 min)

I triage CodeRabbit's comments and fix them; you merge.

### 2. Field check round 2: re-check what changed (30 min)

The field check covers 12 fields on 10 postings. From the posting: language,
summary, work type and SSE status. About the employer: name, SSE status,
sector, governance, mission, description, values found and work values.

Your verdicts were given on the answers stored _then_. After the fixes, those
10 jobs and their employers are processed again in production (I give you the
command; you run it), so new answers are stored. I then refresh the 10 files
from the database: each field shows its new answer, your verdict stays where
the answer didn't change, and **a field whose answer changed goes back to `?`
with your old verdict shown next to it**. You only look at those. **Done
when:** no `?` left; then the scores show whether the fixes worked.

### 3. Skill check: confirm 10 more French postings (60 min). After my fix in step B.

French skills are the weakest number we have, and only 5 French postings are
confirmed. **Done when:** 10 more French postings are marked `reviewed: yes`.

### 4. Decisions (whenever; 2 minutes each)

- Governance: add an "unknown" answer instead of guessing? (I recommend yes.)
- Look employers up in the CRA charity list to confirm non-profit status? (Yes, later.)
- Membership spot-check (membership_check/review.md): later. Strong vs weak
  yes doesn't change anything shown yet.
- Production fixes you run: relink job 6fc781af… to NABORS, and merge NABORS 133/1939.

---

## My part (no review time from you)

| Step | What                                                                                                                     | Why                                               |
| ---- | ------------------------------------------------------------------------------------------------------------------------ | ------------------------------------------------- |
| A    | ~~Re-run work type on the 10 postings~~ **Done:** all 10 right                                                           | Already fixed by #270                             |
| B    | ~~French skills in English~~ **In #284**; then re-score all 50 skill-check postings (new skills come back to you as `?`) | ~87 FR jobs in production; re-process after merge |
| C    | Description word for word from "Who we are" (next PR)                                                                    | 6 descriptions empty in your reviews              |
| D    | Skills recall: look at the 24 missed skills for a pattern                                                                | A third of skills are missed                      |
| F    | Field check refresh: mark changed answers `?`, keep your old verdict beside them                                         | Makes round 2 a 30-minute job                     |
| E    | Merge main into data-report; commit report notes (with your OK)                                                          | Housekeeping                                      |

## Order

1. Now: I do **A** and **B**. Nothing needed from you until #284 is ready.
2. After #284 and C merge: you re-process the 10 jobs; I refresh the files; you do **2**.
3. After B's PR merges: you do **3**; I re-score skills.
4. Repeat: whatever's lowest in the table gets the next fix.

## Don't spend time on

- Comparing models again.
- The `wev-data` evidence files that show as changed in git: they're rebuilt
  text, not your verdicts.
- Fields at 88% or above, until everything else is there.
