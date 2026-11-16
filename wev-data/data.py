import json
import os
import sys
from collections import Counter
from itertools import combinations
from pathlib import Path

# `python` on PATH is MAMP's x86_64 binary. `python3` starts, but it does not
# have the project packages. Re-run with the repo venv when pandas is missing.
_venv_python = Path(__file__).resolve().parents[1] / ".venv" / "bin" / "python"
if _venv_python.exists() and Path(sys.executable).resolve() != _venv_python.resolve():
    try:
        import pandas  # noqa: F401
    except ModuleNotFoundError:
        os.execv(_venv_python, [str(_venv_python), *sys.argv])

import pandas as pd

jobs_path = Path(__file__).resolve().parents[1] / "supabase" / "backups" / "backup_public_jobs.json"
with jobs_path.open() as f:
    jobs = json.load(f)

df = pd.DataFrame(jobs, columns=["id", "is_sse", "skills_raw"])
df = df[df["is_sse"]]


def normalize_skills(v):
    if not isinstance(v, list):
        return []
    return sorted({s.strip().lower() for s in v if s and str(s).strip()})


df["skills"] = df["skills_raw"].apply(normalize_skills)
df = df[df["skills"].str.len() > 0]

n_jobs = len(df)
skill_freq = Counter(s for skills in df["skills"] for s in skills)
pair_counts = Counter()
for skills in df["skills"]:
    if len(skills) < 2:
        continue
    pair_counts.update(combinations(skills, 2))

rows = []
for (a, b), count in pair_counts.items():
    # lift = P(a,b) / (P(a)P(b)); >1 means more often together than chance
    lift = (count * n_jobs) / (skill_freq[a] * skill_freq[b])
    rows.append({"skill_a": a, "skill_b": b, "count": count, "lift": lift})

cooccur = (
    pd.DataFrame(rows)
    .sort_values(["count", "lift"], ascending=False)
    .reset_index(drop=True)
)

# keep pairs that show up often enough that lift isn't noise
cooccur_lift = (
    cooccur[cooccur["count"] >= 5]
    .sort_values(["lift", "count"], ascending=False)
    .reset_index(drop=True)
)

TOP_N = 40  # frequency cutoff sits in the 30–50 band

top_skills = (
    pd.DataFrame(skill_freq.most_common(TOP_N), columns=["skill", "jobs"])
    .assign(pct=lambda d: (100 * d["jobs"] / n_jobs).round(1))
)


_SMALL_WORDS = frozenset(
    {"a", "à", "an", "and", "d", "de", "des", "du", "et", "la", "le", "les", "of", "the"}
)


def _skill_label(skill: str) -> str:
    words = []
    for i, word in enumerate(skill.split(" ")):
        particle = word.split("'", 1)[0] if "'" in word else word
        if i and particle in _SMALL_WORDS:
            words.append(word)
        elif word:
            words.append(word[:1].upper() + word[1:])
    return " ".join(words)


def in_demand_sentence(skills: pd.DataFrame, named: int = 10) -> str:
    """Prose claim: the most in-demand skills in the Canadian SSE."""
    head = skills.head(named)
    parts = [
        f"{_skill_label(row.skill)} ({int(row.jobs)} jobs, {row.pct}%)"
        for row in head.itertuples(index=False)
    ]
    if len(parts) == 1:
        listed = parts[0]
    elif len(parts) == 2:
        listed = f"{parts[0]} and {parts[1]}"
    else:
        listed = ", ".join(parts[:-1]) + f", and {parts[-1]}"
    return f"The most in-demand skills in the Canadian SSE are {listed}."


# A posting counts for a cluster when it lists at least two of these skills.
# English and French labels are one cluster.
CLUSTERS = [
    {
        "name": "Direct support",
        "tier": "large",
        "summary": (
            "Case management with crisis intervention, or intervention psychosociale "
            "with écoute active and gestion de crise."
        ),
        "languages": {
            "English": {
                "case management", "crisis intervention", "harm reduction",
                "trauma-informed care", "active listening", "crisis management",
                "psychosocial intervention", "mental health support",
                "addiction support", "peer support", "psychosocial assessment",
                "motivational interviewing",
            },
            "French": {
                "intervention psychosociale", "écoute active", "gestion de crise",
                "intervention de crise", "réduction des méfaits",
                "accompagnement psychosocial", "gestion de cas", "travail de rue",
                "intervention de proximité", "prévention des itss", "relation d'aide",
                "intervention sociale", "accompagnement social", "résolution de conflits",
            },
        },
    },
    {
        "name": "Funding and leadership",
        "tier": "large",
        "summary": (
            "Fundraising with planning, grant writing, and donor work. "
            "The French ads say planification stratégique, gestion financière, and gouvernance."
        ),
        "languages": {
            "English": {
                "fundraising", "strategic planning", "grant writing",
                "financial management", "donor stewardship", "board governance",
                "donor relations", "proposal writing", "prospect research",
                "major gift fundraising", "major gifts", "fundraising strategy",
            },
            "French": {
                "planification stratégique", "gestion financière", "gouvernance",
                "collecte de fonds", "recherche de financement",
                "développement philanthropique", "rédaction de subventions",
                "recherche de subventions",
            },
        },
    },
    {
        "name": "Communications",
        "tier": "large",
        "summary": "Canva with social media, writing, and WordPress.",
        "languages": {
            "English": {
                "canva", "social media management", "wordpress", "content creation",
                "copywriting", "mailchimp", "graphic design", "public relations",
                "media relations", "email marketing",
            },
            "French": {
                "gestion des réseaux sociaux", "création de contenu",
                "relations publiques", "gestion des médias sociaux",
                "relations médias", "organisation d'événements",
            },
        },
    },
    {
        "name": "Bookkeeping",
        "tier": "other",
        "summary": (
            "Payables and receivables, QuickBooks, payroll, bank reconciliation. "
            "Fundraising ads ask for grants and donors. Bookkeeping ads ask for the books."
        ),
        "languages": {
            "": {
                "bookkeeping", "accounts payable", "accounts receivable",
                "quickbooks", "quickbooks online", "payroll", "payroll administration",
                "bank reconciliation", "financial reporting", "tenue de livres",
                "comptabilité",
            },
        },
    },
    {
        "name": "Office administration",
        "tier": "other",
        "summary": (
            "Customer service with reception, data entry, and record keeping. "
            "In French: service à la clientèle with soutien administratif and accueil."
        ),
        "languages": {
            "English": {
                "administrative support", "customer service", "data entry",
                "record keeping", "reception",
            },
            "French": {
                "soutien administratif", "service à la clientèle",
                "saisie de données", "accueil", "tâches administratives",
            },
        },
    },
    {
        "name": "Running programs",
        "tier": "other",
        "summary": (
            "Staff supervision, program management, team leadership, and budget management."
        ),
        "languages": {
            "": {
                "staff supervision", "program management", "team leadership",
                "budget management",
            },
        },
    },
    {
        "name": "Kitchen and counter",
        "tier": "other",
        "summary": "Food preparation, inventory, cash handling, menu planning, and food safety.",
        "languages": {
            "": {
                "food preparation", "inventory management", "cash handling",
                "menu planning", "food safety", "kitchen sanitation",
                "food safety and sanitation", "smart serve",
            },
        },
    },
    {
        "name": "Community organizing",
        "tier": "other",
        "summary": "Organisation communautaire, éducation populaire, and défense des droits.",
        "languages": {
            "": {
                "organisation communautaire", "éducation populaire", "défense des droits",
            },
        },
    },
    {
        "name": "Gardens and urban agriculture",
        "tier": "other",
        "summary": "Horticulture with agriculture urbaine and landscaping.",
        "languages": {
            "": {
                "horticulture", "agriculture urbaine", "aménagement paysager",
                "landscaping", "ecological restoration", "gardening",
                "urban agriculture",
            },
        },
    },
    {
        "name": "Web",
        "tier": "other",
        "summary": "HTML, CSS, and JavaScript, often with WordPress.",
        "languages": {
            "": {"css", "html", "javascript", "web development"},
        },
    },
    {
        "name": "First aid",
        "tier": "small",
        "summary": "First aid with CPR.",
        "languages": {
            "": {
                "first aid", "cpr", "standard first aid", "premiers soins",
                "rcr", "basic first aid",
            },
        },
    },
    {
        "name": "Woodworking",
        "tier": "small",
        "summary": "Woodworking with workplace safety.",
        "languages": {
            "": {"ébénisterie", "santé et sécurité au travail"},
        },
    },
    {
        "name": "Stage",
        "tier": "small",
        "summary": "Stage management with production management.",
        "languages": {
            "": {"production management", "stage management"},
        },
    },
    {
        "name": "Homework help",
        "tier": "small",
        "summary": "Aide aux devoirs and soutien scolaire.",
        "languages": {
            "": {"aide aux devoirs", "soutien scolaire"},
        },
    },
]

CLUSTER_TIER_INTRO = {
    "large": "The three large ones, each a few hundred ads:",
    "other": "Other jobs the same employers advertise, with their own skill lists:",
    "small": (
        "Smaller trades that still repeat. Each of these is only a handful "
        "to a few dozen ads, and the skills on them barely appear anywhere else:"
    ),
}


def _matches(skills, labels, minimum=2):
    return len(skills & labels) >= minimum


def cluster_coverage(skill_sets):
    """Return per-cluster rows and how the clusters split the postings."""
    rows = []
    membership = [0] * len(skill_sets)
    missing = []
    for cluster in CLUSTERS:
        union = set()
        lang_counts = {}
        for language, labels in cluster["languages"].items():
            labels = set(labels)
            union |= labels
            for label in labels:
                if label not in skill_freq:
                    missing.append(label)
            if language:
                lang_counts[language] = sum(
                    _matches(skills, labels) for skills in skill_sets
                )
        hits = [i for i, skills in enumerate(skill_sets) if _matches(skills, union)]
        for i in hits:
            membership[i] += 1
        rows.append({
            "cluster": cluster["name"],
            "tier": cluster["tier"],
            "summary": cluster["summary"],
            "ads": len(hits),
            "pct": round(100 * len(hits) / n_jobs, 1),
            "english": lang_counts.get("English", ""),
            "french": lang_counts.get("French", ""),
        })
    covered = sum(k > 0 for k in membership)
    two_clusters = sum(k > 1 for k in membership)
    return rows, covered, two_clusters, sorted(set(missing))


def print_cluster_report(skill_sets):
    rows, covered, two_clusters, missing = cluster_coverage(skill_sets)
    if missing:
        print("\nCluster labels missing from the data:")
        print(", ".join(missing))

    print(
        "\nSkill clusters. A posting counts when it lists at least two skills "
        f"from the cluster. English and French labels are one cluster. "
        f"{n_jobs:,} SSE postings with skills."
    )
    current_tier = None
    for row in rows:
        if row["tier"] != current_tier:
            current_tier = row["tier"]
            print(f"\n{CLUSTER_TIER_INTRO[current_tier]}")
        langs = []
        if row["english"] != "":
            langs.append(f"English {row['english']}")
        if row["french"] != "":
            langs.append(f"French {row['french']}")
        lang_note = f" {', '.join(langs)}." if langs else ""
        print(
            f"\n{row['cluster']}: {row['ads']} ads ({row['pct']}%).{lang_note}"
        )
        print(row["summary"])

    print(
        f"\nTogether these clusters cover {covered:,} ads "
        f"({100 * covered / n_jobs:.1f}%). "
        f"{two_clusters} postings fall in two clusters."
    )
    table = pd.DataFrame(rows).drop(columns=["tier", "summary"])
    print("\nCluster coverage:")
    print(table.to_string(index=False))


unique_skills = sorted(skill_freq)
skill_sets = [set(skills) for skills in df["skills"]]

print(f"SSE jobs with skills: {n_jobs}")
print(df.shape)
print(f"unique skills: {len(unique_skills)}")

print(f"\n{in_demand_sentence(top_skills)}")
print(f"\nSkill frequency (top {TOP_N} by job count):")
print(top_skills.to_string(index=False))

print_cluster_report(skill_sets)

print(f"\nunique pairs: {len(cooccur)}")
print("\nTop co-occurring pairs (by count):")
print(cooccur.head(30).to_string(index=False))
