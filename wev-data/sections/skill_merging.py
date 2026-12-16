"""Part 1: deciding what counts as one skill (how wordings were merged)."""

from __future__ import annotations

from collections import Counter

from dataset import Dataset, english_share_in_french
from naming import SkillNamer
from settings import REJECTION_DETAIL_MIN


def run(data: Dataset, namer: SkillNamer) -> list[str]:
    """Prints Part 1; returns the skills built from both English and French wordings."""
    n_jobs = data.n_jobs
    raw_phrase_count = data.raw_phrase_count
    canonicalizer = data.canonicalizer

    print("\n\n" + "=" * 80)
    print("PART 1: DECIDING WHAT COUNTS AS ONE SKILL")
    print("=" * 80)
    print(f"""
Before we can count anything, we have to agree on what a skill is.

WHAT COUNTS AS A SKILL:
A skill is something a person can learn, show evidence of, and take to
another job. That covers what a person knows about a field (trauma-informed
care, fisheries governance), what they can do (bookkeeping, grant writing),
the tools they use (Excel, CADAC), and the languages a job requires.

This follows the two standard vocabularies. The European skills list (ESCO)
counts knowledge and skills together: knowledge is what a person knows about
a field, a skill is the ability to apply it. Canada's Skills and Competencies
Taxonomy (Employment and Social Development Canada) also keeps a person's
skills and knowledge apart from their personal attributes and from the work
activities a job involves. We use both to decide what is in and what is
out, but not to name anything: every skill is named from the posting's own
words.

So a duty is turned into the skill behind it, changing the wording only as
much as needed to make a skill name: "provide coaching, mentorship and
training to front-line staff" becomes "staff coaching", "staff mentoring"
and "staff training". Nothing is added that the posting does not say.

Left out: personality traits and attitudes (organized, patient, community-
minded), skills nearly every job asks for (communication, teamwork),
degrees and years of experience, background checks, things to own (a car, a
laptop), and the job title or the employer's name. Licences and
certifications (CPR, a driver's licence, CPA) are left out too: they are
recorded as qualifications, the way ESCO, O*NET and Lightcast keep
credentials apart from skills. What a credential is about can still be a
skill: "first aid" is a skill, "CPR certification" is a credential.

WHERE THE SKILLS COME FROM:
An AI model lists each posting's skills, each with the words of the posting
it comes from. The scraper checks that those words really are in the posting
and flags the ones that are not for a person to review, and this report also
drops any skill that shares no word with its posting. How accurate that is,
and what it misses, is explained in "Before you read" above.

THE PROBLEM:
Nobody fills in a form when they post a job. They write skills in their own
words, in whichever official language they work in. So one skill arrives as
"Excel", "Microsoft Excel", "MS Excel" and "spreadsheets", and separately as
its French wording. Counted raw, a skill that half the sector wants looks
like five smaller skills, and no Top 10 list means much.

The skill lists hold {raw_phrase_count:,} different phrases across {n_jobs:,} postings. That is
far more skills than the SSE actually has.

HOW WE GROUP THEM:
We group phrases that mean the same thing, using three signals.

  1. WORDING. We strip the words that decorate a skill without changing it -
     brand names and proficiency levels. "MS Excel", "Microsoft Excel" and
     "advanced Excel" all reduce to "excel", so they group automatically.

  2. MEANING. We convert every phrase into a list of numbers that represents
     its meaning (an "embedding"), using a language model trained on many
     languages at once. Phrases whose meanings sit very close together get
     grouped. This is what connects "project management" to "gestion de
     projet": the model places translations near each other even though they
     share no words.

  3. HUMAN CORRECTIONS. A short override file forces merges the first two
     signals miss, and blocks ones they get wrong. "Canva" the design tool
     and "Canvas" the course platform are one letter apart and had to be
     pulled back apart by hand. The same file can also pick a skill's name.
     A skill is normally named after its most common wording, which would
     call one "Excel" even though it also covers Google Sheets, so that one
     is named "spreadsheets" instead.

THE SPECIAL CASE OF TRANSLATIONS:
A multilingual model keeps some trace of which language a phrase is in, which
pushes every English/French pair slightly apart no matter how exactly they
translate. So real translations routinely score below the bar that signal 2
uses - "harm reduction" and "réduction des méfaits" among them.

Lowering the bar for everything would merge unrelated skills. Instead, pairs
in the gap are picked out separately and written to a review file, where a
person marks each one "merge" or "reject". Only approved pairs are combined,
and a rejection is remembered so the pair never comes back. Two rules keep
that list short enough to read: the two phrases have to be each other's
closest match in the other language, and neither may simply be the other
plus a word.

That "closest match" test is run twice, under two different measures. Plain
closeness is one. The problem with it alone is that a few vague phrases sit
near everything - "planification", "réseaux", "bureautique" - and they win
the closest-match contest against English phrases they have nothing to do
with, pushing out the pair that deserved it. The second measure discounts
each phrase by how close it sits to the other language in general, so being
popular stops counting as being similar. It is the standard correction in
the research on finding translation pairs in large text collections, and
here it recovered 53 real pairs the first measure had buried, among them
"accounts payable" with "comptes payables" and "de-escalation" with
"désescalade".

HOW WE AVOID OVER-MERGING:
Each group is named after its most common wording, and every other phrase in
the group has to resemble that name directly. Without this rule, groups grow
by chaining: A resembles B, B resembles C, and suddenly A and C are the same
skill even though they are unrelated. Here, a phrase that only reaches the
group through a chain is pushed out into its own skill instead.

We also deliberately set the bar high. The cost of wrongly splitting a skill
is a number that is too small; the cost of wrongly merging two skills is a
number that is simply wrong, and a reader cannot tell. We prefer the first.
""")

    merged_skill_counts = Counter(
        canonicalizer.canonical(phrase) for phrase in canonicalizer.phrases
    )
    cross_language_skills = sorted(
        (
            skill
            for skill, size in merged_skill_counts.items()
            if size > 1 and canonicalizer.crossed_languages(skill)
        ),
        key=lambda s: -merged_skill_counts[s],
    )

    print("\nWhat The Grouping Did")
    print("-" * 80)
    print(f"Skill phrases employers wrote: {raw_phrase_count:,}")
    print(
        f"Distinct skills after grouping: {raw_phrase_count - canonicalizer.phrases_merged:,}"
    )
    print(f"Phrases folded into another phrase: {canonicalizer.phrases_merged:,}")
    print(
        f"Skills that absorbed at least one other wording: {canonicalizer.groups_with_aliases:,}"
    )
    print(
        f"Skills built from both English and French wordings: {len(cross_language_skills):,}"
    )
    print(
        f"  of which approved by hand from the review file: {len(canonicalizer.approved_crosslang):,}"
    )
    pending_crosslang = len(canonicalizer.pending_crosslang)
    print(f"Translation candidates still awaiting a decision: {pending_crosslang:,}")
    if not pending_crosslang:
        print("  (every candidate pair has been looked at, approved or turned down)")

    print("\n\nSkills Built From Wordings In Both Languages")
    print("-" * 80)
    print("These are the ones to check first: we claimed an English wording and a")
    print("French wording mean the same skill. They are listed so the claim can be")
    print("disagreed with.")
    print("(The language is read off the wording itself, not off the posting. About")
    print(
        f"{english_share_in_french(data):.0%} of the skills listed in French postings were "
        "written in English, so"
    )
    print("the posting's language would have been the wrong thing to go by.)\n")
    CROSS_LANGUAGE_SHOWN = 40
    for skill in cross_language_skills[:CROSS_LANGUAGE_SHOWN]:
        members = [skill] + canonicalizer.aliases(skill)
        english = [p for p in members if canonicalizer.phrase_language(p) == "en"]
        french = [p for p in members if canonicalizer.phrase_language(p) == "fr"]
        print(f"  {namer.label(skill)}")
        print(f"      English wordings: {', '.join(english[:4]) if english else '-'}")
        print(f"      French wordings:  {', '.join(french[:4]) if french else '-'}")
    if len(cross_language_skills) > CROSS_LANGUAGE_SHOWN:
        print(f"\n  ...and {len(cross_language_skills) - CROSS_LANGUAGE_SHOWN:,} more.")

    if canonicalizer.rejected_crosslang:
        rejected = canonicalizer.rejected_crosslang
        worth_showing = [
            e for e in rejected if e["en_jobs"] + e["fr_jobs"] >= REJECTION_DETAIL_MIN
        ]

        print("\n\nTranslation Pairs We Turned Down")
        print("-" * 80)
        print("The model proposed these as the same skill and a person disagreed.")
        print("They are kept apart in every number in this report. Listing the")
        print("refusals matters as much as listing the merges: it is the same")
        print("judgement, and it is the half that leaves no trace in the results.")
        print(
            f"\nThe {len(worth_showing)} refusals affecting {REJECTION_DETAIL_MIN} or more postings:\n"
        )
        for entry in worth_showing:
            print(
                f"  {entry['en']} ({entry['en_jobs']})  /  {entry['fr']} ({entry['fr_jobs']})"
            )
            print(f"      similarity {entry['similarity']:.2f} - {entry['note']}")

        rest = [e for e in rejected if e not in worth_showing]
        if rest:
            mislabelled = sum(
                1 for e in rest if e["note"].startswith("both phrases are")
            )
            print(
                f"\n  A further {len(rest)} pairs were turned down at one or two postings each."
            )
            print(
                f"  {mislabelled} of those were not translation errors at all but pairs"
            )
            print("  where both phrases were the same language and the language")
            print("  classifier mislabelled one. The remaining")
            print(
                f"  {len(rest) - mislabelled} were real differences of meaning. Every refusal and its"
            )
            print("  reason is recorded in skill_crosslang_pairs.json.")

        print("\nOne kind of mistake dominates these refusals: the model matches a")
        print("subject to an activity performed on it. Santé mentale is the field,")
        print("not mental health assessment; changements climatiques is the subject,")
        print("not adaptation to it. Embedding similarity has no way to tell the")
        print("difference, which is the clearest argument for reviewing these by hand.")

    print("\n\nWHERE THIS FALLS SHORT")
    print("-" * 80)
    print("""
English and French wordings are still not always grouped, and the reason is
worth being specific about, because it is the kind of limit that hides
itself. A pair only reaches the review list if the two wordings pick each
other out as their closest match across the language divide. Two measures
get a say in that, and the second was added precisely because the first kept
losing real pairs to popular phrases - but both still compare one wording
against one other wording.

What neither measure can see is a translation split across several wordings
on one side. If French employers say the same thing four slightly different
ways, each of the four looks like a weaker match to the English phrase than
it really is, and the pair can fail the test even though the skill is
plainly the same. Those stay split, counted twice, with both halves too low.

So read a small count as "at least this many", not "exactly this many". The
skills most likely to be undercounted are ones used mainly in Quebec and
mainly in French, because their English wording is reported separately.

Counts are therefore always based on wordings employers actually wrote. The
tables do show a skill under both an English and a French name so the report
can be read in either language, but any name we had to supply ourselves is
marked with an asterisk and carries a count of zero. A starred name is a
convenience for the reader, never evidence that anyone asked for that skill
in that language.
""")

    # Part 1 has already shown the wordings behind every skill it named, so
    # those do not need spelling out again further down.
    namer.forget_pending()

    return cross_language_skills
