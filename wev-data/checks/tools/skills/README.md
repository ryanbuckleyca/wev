# Skill extraction check

How accurate are the skills the AI model pulls out of each posting
(`jobs.skills_raw`)? The "skills" block of each job file in `checks/jobs/`
measures it on a sample of 50 postings, 25 English and 25 French, checked by a
person.

## Steps

1. `../.venv/bin/python checks/tools/skills/sample.py` adds a skills block to
   each sampled posting's job file. It never overwrites an existing block.
2. Review each file:
   - Mark every skill the model listed: `ok`, `translated`, `wrong` or
     `generic` (see below).
   - Add the skills it missed under "Skills the model missed".
   - Change `skills reviewed: no` to `skills reviewed: yes` at the top.
3. `../.venv/bin/python checks/tools/skills/score.py` prints precision, recall, the
   translation rate and the share of generic skills, by language. Only blocks
   marked `skills reviewed: yes` count.

## What counts as a skill

A skill is **something a person can learn, show evidence of, and take to
another job**, named as a short label of a few words: "care planning",
"clinical supervision", "Excel". Name it from the posting's own words,
changed only as much as needed to make a skill name; never add anything
the posting doesn't say.

Postings mostly describe duties, not skills. Turn a duty into the skill
behind it, one label for each skill the posting names:

| The posting says                                                      | The skill is                        |
| --------------------------------------------------------------------- | ----------------------------------- |
| develop care plans for children and youth who have experienced trauma | care planning, trauma-informed care |
| support front-line staff, provide coaching, provide mentorship        | staff coaching, staff mentoring     |
| provide training                                                      | staff training                      |
| support the developmental growth of children and youth                | child and youth development         |
| strong financial literacy                                             | financial literacy                  |

**Always a skill:**

- **Field skills**: knowledge or methods tied to the work. Examples: care
  planning, clinical supervision, grant writing, bookkeeping, report writing,
  harm reduction.
- **Tools** someone uses to do the work. Examples: Excel, Salesforce, CADAC.
- **Languages** the job requires, such as "bilingual French/English" or
  "maîtrise du français".

**Never a skill** (mark `wrong` if listed; don't add as missed):

- Personality traits: dynamic, passionate, empathetic, reliable.
- Phrases too vague to learn or prove, such as "balance people dynamics with
  practical execution".
- Degrees, diplomas and years of experience.
- Licences and certifications (CPR, a driver's licence, CPA, Food Handler):
  they are qualifications, kind "credential". What one is about can still be
  a skill: "first aid" is a skill, "CPR certification" is a credential.
- Background checks, clearances and work permits.
- Things to have rather than to know: a laptop, a car, reliable internet,
  a private space for video calls.
- Who you'll work with or help, such as "supporting core staff". Name the
  skill that support takes instead, if the posting says what it is.
- The job title, the organization's name or a program's name.

**Edge cases:**

- "Or" lists ("experience in program coordination, project management, or
  operations"): each one is a skill the job accepts. Count each.
- "Experience managing budgets and contracts": the skills are budget
  management and contract management; the years, if given, are a
  qualification.
- A skill used only some of the time ("introduce concerts as needed") still
  counts.
- A skill the job will teach ("you'll learn community assessment") doesn't.
- Required vs "asset" / "nice to have": both count for now.

**Generic workplace skills** are real skills, but nearly every posting asks
for them, so they say nothing about this job in particular and would crowd
the top of every list. Examples: communication, collaboration or teamwork,
working independently, organizational skills, time management, problem
solving, adaptability.

- If the model listed one, mark it `generic`. It counts as neither right nor
  wrong, and the score reports how often it happens.
- Don't add one as missed.
- **Exception:** when the posting ties it to the work itself, it's a field
  skill. "Active listening" for a crisis-line worker, or "stakeholder
  communications" for a communications officer, is `ok`.

Judge against the posting text, not the `language:` tag. The tag is
occasionally wrong; if it is, say so in the notes.

## The verdicts

| Verdict      | Use it when                                                                                                                                                      |
| ------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `ok`         | The posting asks for this skill, and it's written in the posting's language. A fair summary counts: "fundraising" for a paragraph about donor campaigns is `ok`. |
| `translated` | A real skill, written in the other language ("harm reduction" in a French posting). Product names like Excel are `ok`, not `translated`.                         |
| `wrong`      | The posting doesn't ask for it: invented, too vague to use, or not a skill (a degree, a personality trait, the job title).                                       |
| `generic`    | A generic workplace skill such as communication or teamwork (see above). Neither right nor wrong.                                                                |

A missed skill is one the posting clearly asks for, by the definition
above, that the model didn't list. Write it as a short label in the
posting's language. If the model listed a broader label that covers it
("staff coaching" for coaching and mentoring), it isn't missed.

## Drafts

Some files may come pre-filled by Claude with `drafted: claude` in the notes.
Those are suggestions only: they stay `skills reviewed: no` until you've checked
them, and the score lists them separately so they can't be mistaken for the
result. An AI checking an AI tends to be too generous, so look hardest at
the `ok` verdicts.
