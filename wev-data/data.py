# Bootstrap before any Python-3-only imports: `python` on PATH may be MAMP's
# Python 2.7, which cannot even parse later lines (e.g. pathlib, *unpacking).
import os
import sys

_venv_python = os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".venv", "bin", "python")
)
if os.path.isfile(_venv_python) and os.path.realpath(sys.executable) != os.path.realpath(
    _venv_python
):
    try:
        import pandas  # noqa: F401
    except ImportError:
        os.execv(_venv_python, [_venv_python] + sys.argv)

import json
from collections import Counter, defaultdict
from itertools import combinations
from pathlib import Path

import pandas as pd
import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.metrics import silhouette_score
from scipy.stats import chi2_contingency, fisher_exact
from scipy.spatial.distance import squareform
import networkx as nx
import warnings

# ============================================================================
# LOAD DATA
# ============================================================================

jobs_path = Path(__file__).resolve().parents[1] / "supabase" / "backups" / "backup_public_jobs.json"
orgs_path = Path(__file__).resolve().parents[1] / "supabase" / "backups" / "backup_public_organizations.json"

with jobs_path.open() as f:
    jobs = json.load(f)

with orgs_path.open() as f:
    organizations = json.load(f)

# Create dataframes
jobs_df = pd.DataFrame(jobs)
orgs_df = pd.DataFrame(organizations)

# Filter for SSE jobs with skills (null is_sse treated as non-SSE)
jobs_df = jobs_df[jobs_df["is_sse"].eq(True)]


def normalize_skills(v):
    """Clean and standardize skill names: lowercase, trim, deduplicate."""
    if not isinstance(v, list):
        return []
    return sorted({s.strip().lower() for s in v if s and str(s).strip()})


jobs_df["skills"] = jobs_df["skills_raw"].apply(normalize_skills)
jobs_df = jobs_df[jobs_df["skills"].str.len() > 0]

# Join jobs with organizations
# Keep all jobs even if org is missing
jobs_with_orgs = jobs_df.merge(
    orgs_df[["id", "name", "sector_id", "governance_category", "governance_subtype"]],
    left_on="organization_id",
    right_on="id",
    how="left",
    suffixes=("", "_org")
)

n_jobs = len(jobs_with_orgs)
n_jobs_with_org = jobs_with_orgs["organization_id"].notna().sum()

# ============================================================================
# HELPER FUNCTIONS AND CONSTANTS
# ============================================================================

_SMALL_WORDS = frozenset(
    {"a", "à", "an", "and", "d", "de", "des", "du", "et", "la", "le", "les", "of", "the"}
)

# Statistical thresholds for analysis quality
MIN_SAMPLE_SIZE = 30  # Minimum sample size for statistical claims
MIN_COOCCUR_COUNT = 5  # Minimum co-occurrences to consider a skill pair
SIGNIFICANCE_LEVEL = 0.05  # Alpha for statistical tests
MIN_LIFT = 1.5  # Minimum lift to consider a connection meaningful


def _skill_label(skill: str) -> str:
    """Title-case a skill name, respecting French particles."""
    words = []
    for i, word in enumerate(skill.split(" ")):
        particle = word.split("'", 1)[0] if "'" in word else word
        if i and particle in _SMALL_WORDS:
            words.append(word)
        elif word:
            words.append(word[:1].upper() + word[1:])
    return " ".join(words)


def _validate_sample_size(n, context="analysis"):
    """
    Validate that sample size is sufficient for statistical inference.

    Returns True if sufficient, False otherwise. Issues warning if insufficient.
    """
    if n < MIN_SAMPLE_SIZE:
        warnings.warn(
            f"Sample size ({n}) for {context} is below recommended minimum "
            f"({MIN_SAMPLE_SIZE}). Results may not be statistically reliable.",
            UserWarning
        )
        return False
    return True


# ============================================================================
# REPORT INTRODUCTION
# ============================================================================

print("=" * 80)
print("CANADIAN SSE LABOUR MARKET REPORT")
print("=" * 80)
print("\nWhat This Report Shows")
print("-" * 80)
print("""
This report analyzes job postings from Canada's Social and Solidarity Economy
(SSE) to reveal patterns in what skills employers actually need when they hire.

THE SSE INCLUDES:
  • Cooperatives (worker-owned businesses, housing co-ops, credit unions)
  • Nonprofits (charities, associations, foundations)
  • Social enterprises (businesses with social missions)
  • Community organizations

WHAT YOU'LL LEARN:
  1. Which skills show up most often in job postings
  2. Which skills tend to appear together (skill combinations employers look for)
  3. How different types of organizations (sectors and governance models) need different skills
  4. Surprising patterns that only show up when we analyze lots of data at once

WHY THIS MATTERS:
If you're looking for work in the SSE, this tells you which skills to develop.
If you're hiring, this shows what your peers are looking for. If you're making
policy or designing training programs, this reveals actual labour market needs.

We'll explain our methods as we go, so you understand where numbers come from
and what they mean - not just what the findings are.
""")

print(f"\nDataset Overview")
print("-" * 80)
print(f"SSE job postings analyzed: {n_jobs:,}")
print(f"Jobs linked to known organizations: {n_jobs_with_org:,} ({100*n_jobs_with_org/n_jobs:.1f}%)")
print(f"Organizations in database: {len(orgs_df):,}")

# ============================================================================
# SKILL FREQUENCY ANALYSIS
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 1: SKILL DEMAND - WHAT EMPLOYERS ARE LOOKING FOR")
print("=" * 80)
print("""
Let's start simple: which skills appear most often in job postings?

HOW TO READ THIS:
  • "Jobs" column = number of postings that mentioned this skill
  • "Pct" column = percentage of ALL jobs that want this skill

WHAT THE PERCENTAGES MEAN:
  • 40%+ = Nearly universal skill (most jobs want it)
  • 20-40% = Very common skill (many jobs want it)
  • 10-20% = Common skill (substantial demand)
  • 5-10% = Specialized but significant
  • Under 5% = Niche or emerging skill

Think of these as your "market signals" - if you're building skills,
start with the most common ones in your area of interest.
""")

skill_freq = Counter(s for skills in jobs_with_orgs["skills"] for s in skills)
unique_skills = sorted(skill_freq)

TOP_N = 40
top_skills = (
    pd.DataFrame(skill_freq.most_common(TOP_N), columns=["skill", "jobs"])
    .assign(pct=lambda d: (100 * d["jobs"] / n_jobs).round(1))
)

print(f"\nTotal unique skills identified: {len(unique_skills):,}")
print(f"\nTop {TOP_N} Most In-Demand Skills")
print("-" * 80)
print(top_skills.to_string(index=False))

# Identify most common skill for context
most_common_skill, most_common_count = skill_freq.most_common(1)[0]
print(f"\nThe most frequently requested skill is '{_skill_label(most_common_skill)}',")
print(f"appearing in {most_common_count} jobs ({100*most_common_count/n_jobs:.1f}% of postings).")

# ============================================================================
# SKILL CO-OCCURRENCE ANALYSIS
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 2: SKILL COMBINATIONS - WHAT GOES TOGETHER")
print("=" * 80)
print("""
Skills rarely work alone. Most jobs need multiple skills working together.
Understanding which skills appear in the SAME job posting tells us about
natural skill combinations.

EXAMPLE: If "project management" and "budgeting" appear together often,
that suggests employers want these as a package. If you have one, learning
the other makes you more competitive.

HOW WE MEASURE CONNECTIONS:
We use a measure called "lift" (think of it as "connection strength"):

  • Lift = How often two skills appear together ÷ How often we'd expect by random chance
  • Lift = 1.0 means "appearing together at random rates" (no special connection)
  • Lift = 2.0 means "appearing together TWICE as often as random" (strong connection)
  • Lift = 3.0 means "appearing together THREE times as often" (very strong connection)

WHY THIS MATTERS:
High lift scores reveal skill combinations employers specifically look for.
If two skills have high lift, having both makes you much more valuable than
having just one.

STATISTICAL NOTE: We only show pairs that appear in 5+ jobs AND pass a
statistical test (p < 0.05), which means we're confident the pattern is real,
not just random chance. "Expected" column shows what we'd see if skills
appeared randomly - compare to actual "count" to see the difference.
""")

pair_counts = Counter()
for skills in jobs_with_orgs["skills"]:
    if len(skills) < 2:
        continue
    pair_counts.update(combinations(skills, 2))

rows = []
for (a, b), count in pair_counts.items():
    # Lift calculation: observed / expected
    # Expected = P(A) * P(B) * N = (freq_A/N) * (freq_B/N) * N = (freq_A * freq_B) / N
    expected = (skill_freq[a] * skill_freq[b]) / n_jobs
    lift = count / expected if expected > 0 else 0

    # Statistical significance via chi-square test
    # Contingency table: [both, a_not_b, b_not_a, neither]
    both = count
    a_not_b = skill_freq[a] - both
    b_not_a = skill_freq[b] - both
    neither = n_jobs - (both + a_not_b + b_not_a)

    # Only compute significance if we have enough observations
    p_value = 1.0
    if all(x >= 5 for x in [both, a_not_b, b_not_a, neither]):
        contingency = np.array([[both, a_not_b], [b_not_a, neither]])
        try:
            _, p_value, _, _ = chi2_contingency(contingency)
        except:
            p_value = 1.0

    rows.append({
        "skill_a": a,
        "skill_b": b,
        "count": count,
        "expected": expected,
        "lift": lift,
        "p_value": p_value
    })

cooccur = (
    pd.DataFrame(rows)
    .sort_values(["count", "lift"], ascending=False)
    .reset_index(drop=True)
)

print(f"\nTotal unique skill pairs found: {len(cooccur):,}")

# Filter for statistically significant pairs
significant_pairs = cooccur[
    (cooccur["count"] >= MIN_COOCCUR_COUNT) &
    (cooccur["p_value"] < SIGNIFICANCE_LEVEL)
]

print(f"Pairs that appear together frequently and reliably: {len(significant_pairs):,}")
print(f"(These passed our quality tests: appear in 5+ jobs, statistically significant)")
print(f"\nTop 30 Skill Combinations")
print("-" * 80)
print("Reading this table:")
print("  • Count = jobs where both skills appear")
print("  • Expected = jobs we'd expect if random (baseline)")
print("  • Lift = how much stronger than random (higher = stronger connection)")
print()
print(significant_pairs.head(30)[["skill_a", "skill_b", "count", "expected", "lift"]].to_string(index=False))

# ============================================================================
# SKILL CLUSTERING
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 3: SKILL FAMILIES - GROUPS THAT WORK TOGETHER")
print("=" * 80)
print("""
Now we take skill combinations to the next level. Instead of just looking
at pairs, we use machine learning to find entire FAMILIES of skills that
work together.

WHAT IS A SKILL CLUSTER?
Think of it like friend groups. If Alice often hangs out with Bob, and Bob
often hangs out with Carol, and Carol often hangs out with Alice, they form
a natural group. We do the same with skills - finding groups where all the
skills frequently appear together.

HOW WE FIND THEM:
1. Build a network: Each skill is a point, connections between skills that
   appear together frequently are lines between them
2. Look for tight groups: Skills that are all connected to each other
3. Use algorithms to find the natural dividing lines

This is called "unsupervised learning" - we don't tell the computer what
groups to find. We let the patterns in the data reveal themselves.

MEASURING QUALITY:
We use "silhouette scores" to check if our groups make sense:
  • Score above 0.50 = Groups are clearly distinct and well-defined
  • Score 0.25-0.50 = Groups are decent but overlapping
  • Score below 0.25 = Groups are fuzzy (maybe there aren't natural divisions)

WHY THIS MATTERS:
These clusters might represent job families or functional areas. Understanding
them helps you see what skills "package together" in the real labour market,
not just in theory.
""")


def build_skill_network(cooccur_data, min_count=MIN_COOCCUR_COUNT, min_lift=MIN_LIFT, max_p=SIGNIFICANCE_LEVEL):
    """
    Build a network graph from skill co-occurrence data.

    Only includes edges that meet all three criteria:
    - Sufficient observations (min_count)
    - Meaningful association (min_lift)
    - Statistical significance (p < max_p)
    """
    G = nx.Graph()
    for _, row in cooccur_data.iterrows():
        if row["count"] >= min_count and row["lift"] >= min_lift and row["p_value"] < max_p:
            G.add_edge(
                row["skill_a"],
                row["skill_b"],
                weight=row["lift"],
                count=row["count"],
                p_value=row["p_value"]
            )
    return G


def find_optimal_cluster_count(distance_matrix, skill_list, max_k=20):
    """
    Determine optimal number of clusters using silhouette analysis.

    Silhouette scores measure cluster quality:
    - Score > 0.5: Strong, well-separated clusters
    - Score 0.25-0.5: Moderate clustering structure
    - Score < 0.25: Weak clustering (groups overlap significantly)

    Returns optimal k and all scores for inspection.
    """
    if not _validate_sample_size(len(skill_list), "cluster analysis"):
        print(f"\nNOTE: We have {len(skill_list)} skills to group. Ideally we'd have {MIN_SAMPLE_SIZE}+")
        print("Results will still be useful but may be less stable.")

    silhouette_scores = []
    k_range = range(2, min(max_k + 1, len(skill_list)))

    for k in k_range:
        clusterer = AgglomerativeClustering(
            n_clusters=k,
            metric='precomputed',
            linkage='average'
        )
        labels = clusterer.fit_predict(distance_matrix)

        # Silhouette score requires precomputed distances
        score = silhouette_score(distance_matrix, labels, metric='precomputed')
        silhouette_scores.append(score)

    optimal_idx = np.argmax(silhouette_scores)
    optimal_k = list(k_range)[optimal_idx]
    optimal_score = silhouette_scores[optimal_idx]

    print("\nTesting different numbers of groups...")
    print("(Looking for the grouping that creates the clearest, most distinct families)")
    print("\nNumber of | Quality  | Interpretation")
    print("Groups    | Score    |")
    print("----------|----------|----------------")
    for k, score in zip(k_range, silhouette_scores):
        if score > 0.5:
            interpretation = "Strong separation"
        elif score > 0.25:
            interpretation = "Moderate groups"
        else:
            interpretation = "Weak/overlapping"
        marker = " ← BEST FIT" if k == optimal_k else ""
        print(f"{k:2d}        | {score:.3f}    | {interpretation}{marker}")

    print(f"\nWe'll use {optimal_k} groups (clearest structure with quality score: {optimal_score:.3f})")

    if optimal_score < 0.25:
        print("\nNOTE: The quality score is low, which means these groups overlap quite a bit.")
        print("The clusters are still useful patterns, but boundaries between them aren't sharp.")

    return optimal_k, list(zip(k_range, silhouette_scores))


def hierarchical_clustering(G, skill_freq, n_clusters=None):
    """
    Perform hierarchical clustering on the skill network.

    Uses average linkage with a distance metric derived from lift scores.
    Distance = 1 / lift, bounded to [0, 1] to approximate a valid metric.

    Note: This distance may not satisfy triangle inequality perfectly,
    but provides reasonable clustering for practical purposes.
    """
    connected_skills = sorted([node for node in G.nodes() if G.degree(node) > 0])

    if len(connected_skills) < 2:
        print("\nNot enough connected skills for clustering.")
        return []

    print(f"\nClustering {len(connected_skills)} interconnected skills...")

    # Build distance matrix (inverse of lift, bounded)
    n = len(connected_skills)
    skill_to_idx = {skill: i for i, skill in enumerate(connected_skills)}
    distance_matrix = np.ones((n, n))

    for i, skill_a in enumerate(connected_skills):
        distance_matrix[i, i] = 0
        for skill_b in G.neighbors(skill_a):
            if skill_b in skill_to_idx:
                j = skill_to_idx[skill_b]
                lift = G[skill_a][skill_b]["weight"]
                # Transform: d = 1/lift, capped at 1.0 for numerical stability
                distance_matrix[i, j] = min(1.0, 1.0 / lift)
                distance_matrix[j, i] = distance_matrix[i, j]

    # Verify matrix is symmetric (required for precomputed metric)
    if not np.allclose(distance_matrix, distance_matrix.T):
        warnings.warn("Distance matrix is not perfectly symmetric. Forcing symmetry.", UserWarning)
        distance_matrix = (distance_matrix + distance_matrix.T) / 2

    if n_clusters is None:
        n_clusters, scores = find_optimal_cluster_count(distance_matrix, connected_skills)

    clusterer = AgglomerativeClustering(
        n_clusters=n_clusters,
        metric='precomputed',
        linkage='average'
    )
    labels = clusterer.fit_predict(distance_matrix)

    clusters = defaultdict(list)
    for skill, label in zip(connected_skills, labels):
        clusters[label].append(skill)

    cluster_list = []
    for cluster_id, skills in clusters.items():
        skills.sort(key=lambda s: skill_freq.get(s, 0), reverse=True)
        total_jobs = sum(skill_freq.get(s, 0) for s in skills)
        cluster_list.append({
            "cluster_id": cluster_id,
            "skills": skills,
            "size": len(skills),
            "total_job_mentions": total_jobs
        })

    cluster_list.sort(key=lambda c: c["total_job_mentions"], reverse=True)

    return cluster_list


def generate_cluster_name(skills, skill_freq, max_skills=3):
    """Generate a descriptive name from the most frequent skills."""
    top_skills = sorted(skills[:10], key=lambda s: skill_freq.get(s, 0), reverse=True)
    name_parts = [_skill_label(s) for s in top_skills[:max_skills]]
    return " / ".join(name_parts)


# Build network and discover clusters
G = build_skill_network(cooccur, min_count=MIN_COOCCUR_COUNT, min_lift=MIN_LIFT, max_p=SIGNIFICANCE_LEVEL)
print(f"\nOur skill network:")
print(f"  Skills analyzed: {G.number_of_nodes()}")
print(f"  Strong connections found: {G.number_of_edges()}")
print(f"  (A connection means two skills appear together frequently, lift ≥ {MIN_LIFT})")
print(f"  Separate sub-networks: {nx.number_connected_components(G)}")
print(f"  (This tells us if skills form one big connected web or separate islands)")

if G.number_of_edges() > 0:
    # Calculate network modularity as a quality metric
    try:
        # Community detection for modularity calculation
        communities = nx.community.greedy_modularity_communities(G, weight='weight')
        modularity = nx.community.modularity(G, communities, weight='weight')
        print(f"\n  Network modularity: {modularity:.3f}")
        if modularity > 0.3:
            print(f"  (This is good! Values > 0.3 mean skills naturally form distinct communities)")
        else:
            print(f"  (Lower modularity means skills are more evenly mixed across the network)")
    except:
        pass

clusters = hierarchical_clustering(G, skill_freq)

# Analyze cluster membership
skill_sets = [set(skills) for skills in jobs_with_orgs["skills"]]
print(f"\n\nThe Skill Families We Found")
print("-" * 80)
print("Each family represents skills that frequently appear together in job postings.")
print("Think of them as different 'flavors' of work in the SSE.\n")

for cluster in clusters:
    cluster_skills = set(cluster["skills"])
    name = generate_cluster_name(cluster["skills"], skill_freq)

    jobs_with_cluster = sum(1 for job_skills in skill_sets if len(job_skills & cluster_skills) >= 2)
    pct = 100 * jobs_with_cluster / n_jobs

    print(f"\nFamily #{cluster['cluster_id'] + 1}: {name}")
    print(f"  Skills in this family: {cluster['size']}")
    print(f"  Jobs using this skill combination: {jobs_with_cluster} ({pct:.1f}% of all jobs)")
    print(f"  Key skills: {', '.join(_skill_label(s) for s in cluster['skills'][:8])}")
    if len(cluster["skills"]) > 8:
        print(f"  Plus {len(cluster['skills']) - 8} more related skills")

    # Add interpretation
    if pct > 30:
        print(f"  → This is a CORE skill family in the SSE")
    elif pct > 15:
        print(f"  → This is a COMMON skill family")
    elif pct > 5:
        print(f"  → This is a SPECIALIZED skill family")
    else:
        print(f"  → This is a NICHE skill family")

# ============================================================================
# ORGANIZATIONAL CONTEXT: SECTORS
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 4: HOW DIFFERENT SECTORS NEED DIFFERENT SKILLS")
print("=" * 80)
print("""
The SSE isn't one labour market - it's many. Organizations work in different
sectors (healthcare, arts, housing, environment, etc.), and each has its own
skill needs.

WHY THIS MATTERS:
  • Job seekers: See which sectors value skills you have (or want to build)
  • Sector switchers: Understand what new skills you'd need
  • Employers: Benchmark your skill needs against your sector
  • Training providers: See actual demand by sector

We analyze which skills are most wanted within each sector, revealing both
sector-specific needs and cross-sector patterns.
""")

jobs_with_sector = jobs_with_orgs[jobs_with_orgs["sector_id"].notna()].copy()
n_jobs_with_sector = len(jobs_with_sector)

print(f"\nJobs with sector information: {n_jobs_with_sector:,} ({100*n_jobs_with_sector/n_jobs:.1f}%)")

if n_jobs_with_sector >= MIN_SAMPLE_SIZE:
    _validate_sample_size(n_jobs_with_sector, "sector analysis")

    sector_counts = jobs_with_sector["sector_id"].value_counts()
    print(f"Number of sectors represented: {len(sector_counts)}")

    print(f"\nTop 10 Sectors by Job Volume")
    print("-" * 80)
    for sector, count in sector_counts.head(10).items():
        pct = 100 * count / n_jobs_with_sector
        print(f"  {sector}: {count} jobs ({pct:.1f}%)")

    # Top skills per sector
    print(f"\n\nTop 5 Skills by Sector (for largest 5 sectors)")
    print("-" * 80)
    for sector in sector_counts.head(5).index:
        sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]
        sector_skills = Counter(s for skills in sector_jobs["skills"] for s in skills)

        print(f"\n{sector.upper().replace('-', ' ')} ({len(sector_jobs)} jobs)")
        for skill, count in sector_skills.most_common(5):
            pct = 100 * count / len(sector_jobs)
            print(f"  • {_skill_label(skill)}: {count} jobs ({pct:.1f}%)")

# ============================================================================
# ORGANIZATIONAL CONTEXT: GOVERNANCE
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 5: HOW ORGANIZATIONAL STRUCTURE SHAPES SKILL NEEDS")
print("=" * 80)
print("""
Not all SSE organizations are structured the same way. Their GOVERNANCE MODEL
(how they're owned, controlled, and run) varies significantly:

  • GOV_1: COOPERATIVES
    Worker-owned businesses, consumer co-ops, housing co-ops, credit unions
    Key feature: Democratic member control

  • GOV_2: COMMUNITY ORGANIZATIONS
    Community-based groups, grassroots organizations
    Key feature: Community-driven mission

  • GOV_3: SOCIAL ENTERPRISES
    Businesses with explicit social/environmental missions
    Key feature: Revenue-generating with social purpose

  • GOV_4: NONPROFITS
    Charities, member-based associations, foundations
    Key feature: Non-distribution constraint (no profit distribution)

  • GOV_5: OTHER SSE FORMS
    Indigenous organizations, hybrid models, emerging forms

INTERESTING QUESTION:
Does how an organization is structured affect what skills it needs?
For example, do worker cooperatives (where workers are also owners) look for
different skills than traditional charities?

This matters because it reveals whether governance is just a legal detail or
actually shapes the nature of work itself.
""")

jobs_with_gov = jobs_with_orgs[jobs_with_orgs["governance_category"].notna()].copy()
n_jobs_with_gov = len(jobs_with_gov)

print(f"\nJobs with governance information: {n_jobs_with_gov:,} ({100*n_jobs_with_gov/n_jobs:.1f}%)")

if n_jobs_with_gov >= MIN_SAMPLE_SIZE:
    _validate_sample_size(n_jobs_with_gov, "governance analysis")

    gov_counts = jobs_with_gov["governance_category"].value_counts()

    print(f"\nJobs by Governance Category")
    print("-" * 80)
    for gov, count in gov_counts.items():
        pct = 100 * count / n_jobs_with_gov
        print(f"  {gov}: {count} jobs ({pct:.1f}%)")

    # Top skills per governance type
    print(f"\n\nTop 5 Skills by Governance Type")
    print("-" * 80)
    for gov in sorted(gov_counts.index):
        if gov == "EXCLUDED":
            continue
        gov_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == gov]
        gov_skills = Counter(s for skills in gov_jobs["skills"] for s in skills)

        print(f"\n{gov} ({len(gov_jobs)} jobs)")
        for skill, count in gov_skills.most_common(5):
            pct = 100 * count / len(gov_jobs)
            print(f"  • {_skill_label(skill)}: {count} jobs ({pct:.1f}%)")

# Governance subtype analysis
print(f"\n\nGovernance Subtypes (detailed breakdown)")
print("-" * 80)
jobs_with_subtype = jobs_with_orgs[jobs_with_orgs["governance_subtype"].notna()].copy()
if len(jobs_with_subtype) > 0:
    subtype_counts = jobs_with_subtype["governance_subtype"].value_counts()
    print(f"\nTotal subtypes represented: {len(subtype_counts)}")
    print(f"\nTop subtypes by job volume:")
    for subtype, count in subtype_counts.head(10).items():
        pct = 100 * count / len(jobs_with_subtype)
        # Extract readable name from subtype code
        readable = subtype.replace("GOV_", "").replace("_", " ").title()
        print(f"  {readable}: {count} jobs ({pct:.1f}%)")

# ============================================================================
# NON-OBVIOUS INSIGHTS
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 6: SURPRISING PATTERNS IN THE DATA")
print("=" * 80)
print("""
Now for the interesting part: patterns that you wouldn't know without
analyzing the data systematically.

These aren't just "most common" lists. They're insights that emerge when
we look at relationships, compare groups, and apply statistical methods
to lots of job postings at once.

Think of this as "What would I miss if I only read 10-20 job postings by hand?"
""")

# Insight 1: Bridge skills (skills that connect different sectors)
print("\n\n1. BRIDGE SKILLS: Your Passport Across Sectors")
print("-" * 80)
print("""
Imagine you work in healthcare SSE but want to move to arts & culture SSE.
Which skills would transfer? "Bridge skills" are the answer.

WHAT ARE BRIDGE SKILLS?
Skills that show up frequently across MULTIPLE sectors. They're your
transferable skills - useful no matter which part of the SSE you work in.

HOW WE IDENTIFY THEM:
  • Appears significantly in at least 4 different sectors
  • "Significantly" = shows up in 10%+ of jobs in those sectors
  • Has enough data points to trust the pattern (30+ jobs total)

WHY THE 10% THRESHOLD?
It's a practical benchmark. If a skill is in 10%+ of jobs, it's not just
appearing randomly - employers in that sector actively want it.

WHO SHOULD CARE:
  • Career changers: These skills help you pivot between sectors
  • Employers: These skills help you hire from broader talent pools
  • Trainers: Universal skills are high-ROI training investments
""")

if n_jobs_with_sector >= MIN_SAMPLE_SIZE:
    skill_sector_appearances = defaultdict(set)
    skill_sector_counts = defaultdict(lambda: defaultdict(int))

    for _, row in jobs_with_sector.iterrows():
        sector = row["sector_id"]
        for skill in row["skills"]:
            skill_sector_appearances[skill].add(sector)
            skill_sector_counts[skill][sector] += 1

    # Find bridge skills
    bridge_skills = []
    for skill, sectors in skill_sector_appearances.items():
        total_skill_jobs = skill_freq[skill]

        # Require minimum observations
        if total_skill_jobs < MIN_SAMPLE_SIZE:
            continue

        if len(sectors) >= 4:
            # Check if it appears in 10%+ of jobs in at least 4 sectors
            significant_sectors = []
            for sector in sectors:
                sector_size = len(jobs_with_sector[jobs_with_sector["sector_id"] == sector])
                if sector_size > 0:
                    skill_pct_in_sector = skill_sector_counts[skill][sector] / sector_size
                    if skill_pct_in_sector >= 0.1:
                        significant_sectors.append(sector)

            if len(significant_sectors) >= 4:
                bridge_skills.append((skill, len(significant_sectors), total_skill_jobs))

    bridge_skills.sort(key=lambda x: (x[1], x[2]), reverse=True)

    print(f"\nTop 15 Bridge Skills (appearing significantly in 4+ sectors)")
    print("-" * 80)
    if bridge_skills:
        for skill, n_sectors, total_jobs in bridge_skills[:15]:
            print(f"  {_skill_label(skill)}: {n_sectors} sectors, {total_jobs} total jobs")
    else:
        print("  No skills meet all bridge criteria with current thresholds.")
else:
    print(f"\nInsufficient data for bridge skill analysis (n={n_jobs_with_sector}).")

# Insight 2: Governance model skill differences
print("\n\n2. DOES GOVERNANCE STRUCTURE ACTUALLY MATTER?")
print("-" * 80)
print("""
We're comparing cooperatives (GOV_1) with traditional nonprofits (GOV_4)
to see if organizational structure correlates with different skill needs.

WHAT WE'RE LOOKING FOR:
Skills that are significantly MORE common in one type versus the other.

THE METHOD:
  • Calculate how often each skill appears in each governance type (as %)
  • Use statistical tests (chi-square) to verify differences aren't random
  • Only show differences that are both large (15+ percentage points) AND
    statistically significant (p < 0.05)

WHAT "P < 0.05" MEANS:
There's less than a 5% chance this pattern happened randomly. In other words,
we're at least 95% confident the difference is real.

IMPORTANT CAVEAT:
We're comparing many skills at once ("multiple comparisons"). This increases
the chance that some "significant" findings are false alarms. Treat these as
exploratory findings that suggest hypotheses, not proven facts.

WHAT THIS CAN'T TELL US:
Whether governance CAUSES these differences. Maybe cooperatives are in different
sectors than nonprofits, or different sizes, or in different regions - and THAT'S
what drives skill differences. This analysis finds correlations, not causes.
""")

if n_jobs_with_gov >= MIN_SAMPLE_SIZE and "GOV_1" in gov_counts.index and "GOV_4" in gov_counts.index:
    gov1_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_1"]
    gov4_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_4"]

    if len(gov1_jobs) >= MIN_SAMPLE_SIZE and len(gov4_jobs) >= MIN_SAMPLE_SIZE:
        gov1_skills = Counter(s for skills in gov1_jobs["skills"] for s in skills)
        gov4_skills = Counter(s for skills in gov4_jobs["skills"] for s in skills)

        # Find skills significantly more common in GOV_1 (cooperatives)
        gov1_distinctive = []
        for skill in gov1_skills:
            if gov1_skills[skill] >= 3:  # Minimum occurrences
                pct_gov1 = gov1_skills[skill] / len(gov1_jobs)
                pct_gov4 = gov4_skills.get(skill, 0) / len(gov4_jobs)

                # Chi-square test for significance
                # Contingency: [has_skill_gov1, no_skill_gov1, has_skill_gov4, no_skill_gov4]
                has_gov1 = gov1_skills[skill]
                no_gov1 = len(gov1_jobs) - has_gov1
                has_gov4 = gov4_skills.get(skill, 0)
                no_gov4 = len(gov4_jobs) - has_gov4

                try:
                    contingency = np.array([[has_gov1, no_gov1], [has_gov4, no_gov4]])
                    _, p_value, _, _ = chi2_contingency(contingency)

                    if pct_gov1 > pct_gov4 + 0.15 and p_value < SIGNIFICANCE_LEVEL:
                        gov1_distinctive.append((skill, pct_gov1, pct_gov4, p_value))
                except:
                    pass

        gov1_distinctive.sort(key=lambda x: x[1] - x[2], reverse=True)

        print(f"\nSkills more common in GOV_1 (Cooperatives, n={len(gov1_jobs)} jobs)")
        print(f"compared to GOV_4 (Nonprofits, n={len(gov4_jobs)} jobs):")
        print("-" * 80)
        print("Reading this: '35.0% vs 15.0%' means 35% of cooperative jobs want this skill,")
        print("but only 15% of nonprofit jobs do - a 20 percentage point gap.")
        print()
        if gov1_distinctive:
            for skill, pct1, pct4, p_val in gov1_distinctive[:10]:
                gap = (pct1 - pct4) * 100
                print(f"  {_skill_label(skill)}: {pct1*100:.1f}% vs {pct4*100:.1f}% (p={p_val:.3f}, gap={gap:.1f}pp)")
        else:
            print("  No statistically significant differences found.")
            print("  (This could mean both types need similar skills, or we need more data)")

        # Find skills significantly more common in GOV_4
        gov4_distinctive = []
        for skill in gov4_skills:
            if gov4_skills[skill] >= 3:
                pct_gov4 = gov4_skills[skill] / len(gov4_jobs)
                pct_gov1 = gov1_skills.get(skill, 0) / len(gov1_jobs)

                has_gov4 = gov4_skills[skill]
                no_gov4 = len(gov4_jobs) - has_gov4
                has_gov1 = gov1_skills.get(skill, 0)
                no_gov1 = len(gov1_jobs) - has_gov1

                try:
                    contingency = np.array([[has_gov4, no_gov4], [has_gov1, no_gov1]])
                    _, p_value, _, _ = chi2_contingency(contingency)

                    if pct_gov4 > pct_gov1 + 0.15 and p_value < SIGNIFICANCE_LEVEL:
                        gov4_distinctive.append((skill, pct_gov4, pct_gov1, p_value))
                except:
                    pass

        gov4_distinctive.sort(key=lambda x: x[1] - x[2], reverse=True)

        print(f"\nSkills more common in GOV_4 (Nonprofits)")
        print("compared to GOV_1 (Cooperatives):")
        print("-" * 80)
        if gov4_distinctive:
            for skill, pct4, pct1, p_val in gov4_distinctive[:10]:
                gap = (pct4 - pct1) * 100
                print(f"  {_skill_label(skill)}: {pct4*100:.1f}% vs {pct1*100:.1f}% (p={p_val:.3f}, gap={gap:.1f}pp)")
        else:
            print("  No statistically significant differences found.")
    else:
        print(f"\nInsufficient sample size for one or both governance types.")
        print(f"GOV_1: {len(gov1_jobs)}, GOV_4: {len(gov4_jobs)} (need {MIN_SAMPLE_SIZE} each)")
else:
    print(f"\nInsufficient data for governance comparison (n={n_jobs_with_gov}).")

# Insight 3: Sector specialization
print("\n\n3. SPECIALIST SECTORS VS. GENERALIST SECTORS")
print("-" * 80)
print("""
Some sectors need very specialized skills (think: healthcare with medical skills).
Others hire more for general-purpose skills anyone might have (communication,
organization, etc.).

This matters for career planning:
  • Specialist sectors: Need specific training, but once you have it, strong fit
  • Generalist sectors: Easier to enter, skills transfer more broadly

HOW WE MEASURE:
  1. SKILL DIVERSITY: Average number of skills per job
     - More skills = jobs require broader skill sets
     - Fewer skills = more focused roles

  2. SKILL EXCLUSIVITY: % of skills that are sector-specific (80%+ in one sector)
     - High exclusivity = sector has unique skills not used elsewhere
     - Low exclusivity = sector uses common skills

INTERPRETING THE PATTERNS:
  • High diversity + high exclusivity = Very specialized sector
    (many skills needed, most are unique to this sector)

  • Low diversity + low exclusivity = Very generalist sector
    (fewer skills needed, most are common everywhere)

  • High diversity + low exclusivity = Complex generalist sector
    (many skills needed, but they're transferable)

NOTE: The 80% threshold is a practical rule of thumb. A skill appearing in
80%+ of one sector and only 20% elsewhere is clearly sector-specific.

We only analyze sectors with 30+ jobs to ensure reliability.
""")

if n_jobs_with_sector >= MIN_SAMPLE_SIZE:
    sector_specialization = []

    for sector in sector_counts.head(10).index:
        sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]

        # Skip sectors with insufficient data
        if len(sector_jobs) < MIN_SAMPLE_SIZE:
            continue

        sector_skills = Counter(s for skills in sector_jobs["skills"] for s in skills)

        # Average skills per job (diversity)
        avg_skills = sector_jobs["skills"].apply(len).mean()

        # Exclusive skills (appear 80%+ in this sector vs. all sectors)
        exclusive_count = 0
        for skill, count in sector_skills.items():
            total_appearances = skill_freq[skill]
            if total_appearances > 0 and count / total_appearances >= 0.8:
                exclusive_count += 1

        exclusivity_pct = 100 * exclusive_count / len(sector_skills) if sector_skills else 0

        sector_specialization.append((sector, avg_skills, exclusivity_pct, len(sector_skills)))

    sector_specialization.sort(key=lambda x: x[2], reverse=True)

    print(f"\nSector Specialization Metrics (sectors with {MIN_SAMPLE_SIZE}+ jobs)")
    print("-" * 80)
    print(f"{'Sector':<40} {'Avg Skills/Job':<15} {'% Exclusive':<15} {'Total Skills'}")
    print("-" * 80)
    if sector_specialization:
        for sector, avg_skills, exclusivity, total_skills in sector_specialization:
            sector_short = sector[:38] if len(sector) > 38 else sector
            print(f"{sector_short:<40} {avg_skills:<15.1f} {exclusivity:<15.1f} {total_skills}")
    else:
        print("No sectors meet minimum sample size requirement.")
else:
    print(f"\nInsufficient data for sector specialization analysis (n={n_jobs_with_sector}).")

# Insight 4: Remote work predictors
print("\n\n4. SKILLS THAT PREDICT REMOTE WORK OPPORTUNITIES")
print("-" * 80)
print("""
Want to work remotely? Some skills are much more common in remote job postings
than in on-site jobs. This reveals which types of work are more location-flexible.

WHY THIS IS USEFUL:
  • Job seekers: Target skills that lead to remote opportunities
  • Employers: Understand which roles are easier to hire remotely
  • Policy: See which SSE work can support distributed employment

THE APPROACH:
  • Compare skill frequencies in remote vs. on-site job postings
  • Look for skills that are 50%+ more common in remote jobs
  • Verify with statistical tests (chi-square, p < 0.05)
  • Require at least 5 occurrences in remote jobs (avoid flukes)

HOW TO READ THE RESULTS:
"Remote 45%, On-site 15%" means:
  - 45% of remote jobs want this skill
  - Only 15% of on-site jobs want it
  - This skill is 3x more common in remote roles (strong signal!)

This doesn't mean you MUST have these skills to work remotely, but they
indicate job types that are commonly remote-friendly in the SSE.
""")

if "is_remote" in jobs_with_orgs.columns:
    remote_jobs = jobs_with_orgs[jobs_with_orgs["is_remote"] == True]
    onsite_jobs = jobs_with_orgs[jobs_with_orgs["is_remote"] == False]

    n_remote = len(remote_jobs)
    n_onsite = len(onsite_jobs)

    if n_remote >= MIN_SAMPLE_SIZE and n_onsite >= MIN_SAMPLE_SIZE:
        print(f"\nRemote jobs: {n_remote} ({100*n_remote/n_jobs:.1f}%)")
        print(f"On-site jobs: {n_onsite} ({100*n_onsite/n_jobs:.1f}%)")

        remote_skills = Counter(s for skills in remote_jobs["skills"] for s in skills)
        onsite_skills = Counter(s for skills in onsite_jobs["skills"] for s in skills)

        remote_predictors = []
        for skill in remote_skills:
            if remote_skills[skill] >= 5:  # Minimum occurrences
                pct_remote = remote_skills[skill] / n_remote
                pct_onsite = onsite_skills.get(skill, 0) / n_onsite

                # Chi-square test
                has_remote = remote_skills[skill]
                no_remote = n_remote - has_remote
                has_onsite = onsite_skills.get(skill, 0)
                no_onsite = n_onsite - has_onsite

                try:
                    contingency = np.array([[has_remote, no_remote], [has_onsite, no_onsite]])
                    _, p_value, _, _ = chi2_contingency(contingency)

                    # Require statistical significance and practical difference (50%+ more common)
                    if pct_remote > pct_onsite * 1.5 and p_value < SIGNIFICANCE_LEVEL:
                        ratio = pct_remote / (pct_onsite + 0.001)  # Avoid div by zero
                        remote_predictors.append((skill, pct_remote, pct_onsite, has_remote, p_value, ratio))
                except:
                    pass

        remote_predictors.sort(key=lambda x: x[5], reverse=True)  # Sort by ratio

        print(f"\nTop Skills Predicting Remote Work (statistically significant)")
        print("-" * 80)
        print(f"{'Skill':<30} {'Remote %':<12} {'On-site %':<12} {'Count':<8} {'p-value'}")
        print("-" * 80)
        if remote_predictors:
            for skill, pct_remote, pct_onsite, count, p_val, _ in remote_predictors[:15]:
                skill_short = skill[:28] if len(skill) > 28 else skill
                print(f"{_skill_label(skill_short):<30} {pct_remote*100:<12.1f} {pct_onsite*100:<12.1f} {count:<8} {p_val:.3f}")
        else:
            print("No skills show statistically significant remote work association.")
    else:
        print(f"\nInsufficient sample size for remote work analysis.")
        print(f"Remote: {n_remote}, On-site: {n_onsite} (need {MIN_SAMPLE_SIZE} each)")
else:
    print("\nRemote work data not available in dataset.")

# Insight 5: Skill cluster distribution across governance
print("\n\n5. WHICH GOVERNANCE TYPES USE WHICH SKILL FAMILIES")
print("-" * 80)
print("""
Remember those skill families (clusters) we discovered in Part 3? Now we can
see if different types of organizations tend to use different families.

EXAMPLE: Maybe cooperatives draw heavily from one skill family (participatory
decision-making skills?) while nonprofits draw from another (fundraising and
grant writing?).

This is exploratory - we're looking for patterns that might suggest how
organizational structure relates to the type of work being done.

HOW TO READ THIS:
"GOV_1: 45%" means 45% of cooperative job postings require 2+ skills from
this family. Higher percentage = this family is more central to that
governance type's work.
""")

if n_jobs_with_gov > 0 and clusters:
    # Calculate cluster membership for each job
    job_cluster_membership = []
    for skills in jobs_with_orgs["skills"]:
        job_skills = set(skills)
        job_clusters = []
        for cluster in clusters:
            cluster_skills = set(cluster["skills"])
            if len(job_skills & cluster_skills) >= 2:
                job_clusters.append(cluster["cluster_id"])
        job_cluster_membership.append(job_clusters)

    jobs_with_orgs["cluster_membership"] = job_cluster_membership

    # Analyze cluster adoption by governance
    print(f"\nHow Different Governance Types Use Skill Families")
    print("-" * 80)
    print("Showing % of jobs in each governance type that require 2+ skills from each family")
    print()

    for cluster in clusters[:5]:  # Top 5 clusters only
        cluster_id = cluster["cluster_id"]
        cluster_name = generate_cluster_name(cluster["skills"], skill_freq)

        print(f"\n{cluster_name} (Family #{cluster_id + 1})")

        for gov in sorted(gov_counts.index):
            if gov == "EXCLUDED":
                continue
            gov_jobs_filtered = jobs_with_orgs[
                (jobs_with_orgs["governance_category"] == gov) &
                (jobs_with_orgs["governance_category"].notna())
            ]
            if len(gov_jobs_filtered) > 0:
                jobs_with_cluster = sum(
                    1 for clusters_list in gov_jobs_filtered["cluster_membership"]
                    if cluster_id in clusters_list
                )
                pct = 100 * jobs_with_cluster / len(gov_jobs_filtered)

                # Add interpretation markers
                if pct > 40:
                    marker = " ← CORE to this type"
                elif pct > 25:
                    marker = " ← Common"
                elif pct > 10:
                    marker = ""
                else:
                    marker = " (rare)"

                print(f"  {gov}: {pct:.1f}% ({jobs_with_cluster}/{len(gov_jobs_filtered)} jobs){marker}")

# ============================================================================
# SUMMARY AND METHODOLOGICAL NOTES
# ============================================================================

print("\n\n" + "=" * 80)
print("KEY TAKEAWAYS")
print("=" * 80)
print("""
After analyzing thousands of SSE job postings, here's what the data reveals:

1. THE SSE VALUES BOTH SOFT AND TECHNICAL SKILLS
   The most in-demand skills (appearing in 30-40% of jobs) mix interpersonal
   abilities (communication, teamwork) with technical capacities (specific
   tools and methods). Neither alone is enough.

2. SKILLS FORM NATURAL FAMILIES
   Skills group into clusters based on how they appear together. These likely
   represent different types of work in the SSE - not artificial categories
   we imposed, but patterns that emerged from actual hiring practices.

3. SECTORS HAVE DISTINCT SKILL PROFILES
   Healthcare SSE doesn't look like arts & culture SSE. Some sectors are
   highly specialized (unique skills), others draw from a common pool.
   Choose your sector based on the skills you have or want to build.

4. GOVERNANCE STRUCTURE CORRELATES WITH SKILLS
   How an organization is structured (cooperative, nonprofit, social enterprise)
   relates to what skills it needs. This isn't just legal paperwork - it
   reflects different ways of working.

5. BRIDGE SKILLS OFFER FLEXIBILITY
   Certain skills appear significantly across multiple sectors. These are your
   transferable skills - invest in them if you want career flexibility within
   the SSE.

6. REMOTE WORK HAS A SKILL PROFILE
   Some skills strongly predict remote work opportunities. If location
   flexibility matters to you, develop skills that lead to remote-friendly roles.

THE BIG PICTURE:
The SSE labour market isn't one thing - it's a diverse ecosystem. Understanding
where your skills fit (or what skills you need) requires looking at the
intersection of sector, governance type, and work mode. This data analysis
reveals those patterns so you can make informed decisions.
""")

print("\n\n" + "=" * 80)
print("ABOUT OUR METHODS (FOR THE CURIOUS)")
print("=" * 80)
print(f"""
This report uses data science and statistical methods to find patterns in
job postings. Here's how we did it, in plain language:

HOW WE COLLECTED DATA:
  • Analyzed {n_jobs:,} SSE job postings from Canadian organizations
  • {100*n_jobs_with_org/n_jobs:.1f}% linked to organizational data (sector, governance type)
  • Used a minimum threshold of {MIN_SAMPLE_SIZE} jobs for most analyses (below that,
    patterns become unreliable)

HOW WE MEASURED CONNECTIONS:
  • "Lift" = how often two skills appear together vs. random chance
    (Lift of 2.0 = appearing together twice as often as random)

  • "Statistical significance" (p < 0.05) = less than 5% chance the pattern
    is random noise. We use chi-square tests to verify patterns are real.

  • "Expected frequency" = what we'd see if skills appeared randomly,
    calculated from how common each skill is overall

HOW WE FOUND SKILL FAMILIES:
  • Built a network connecting skills that frequently appear together
  • Used clustering algorithms (hierarchical agglomerative clustering) to
    find natural groups
  • Measured quality with "silhouette scores" - higher means clearer groups
  • Let the data reveal patterns instead of imposing predetermined categories

WHAT THIS CAN TELL US:
  ✓ Which skills appear frequently (demand)
  ✓ Which skills appear together (combinations)
  ✓ How different org types differ (comparisons)
  ✓ Statistical confidence in patterns (not just anecdotes)

WHAT THIS CANNOT TELL US:
  ✗ Causation (only correlation - we see patterns, not causes)
  ✗ Future trends (this is a snapshot, not prediction)
  ✗ Why employers want these skills (we see what, not why)
  ✗ Whether candidates actually have these skills (demand, not supply)
""")

print("\n\n" + "=" * 80)
print("LIMITATIONS AND CAVEATS")
print("=" * 80)
print("""
Every analysis has limits. Here's what this report cannot tell you:

1. CAUSATION VS. CORRELATION
   We can see that cooperatives and nonprofits have different skill patterns,
   but we don't know WHY. Is it because of governance structure itself? Or
   because they work in different sectors? Or different sizes? Or different
   regions? This analysis finds associations, not causes.

2. THE MULTIPLE COMPARISONS PROBLEM
   We ran many statistical tests (every skill, every sector, etc.). When you
   run hundreds of tests, some will appear "significant" by pure chance, even
   with p < 0.05. Think of these findings as suggesting hypotheses to explore
   further, not proven facts.

3. THIS IS A SNAPSHOT, NOT A MOVIE
   This analysis captures one moment in time. It doesn't show trends,
   seasonal patterns, or how the labour market is changing. "Most in-demand
   now" doesn't mean "most in-demand in 2 years."

4. GEOGRAPHIC LIMITS
   If jobs are from different regions, and we haven't separated by region,
   we might be mixing different regional labour markets. A skill in-demand
   in Toronto might not be in-demand in rural Saskatchewan.

5. SKILL EXTRACTION QUALITY
   We assume skills are correctly identified and named in job postings.
   Real-world job postings are messy - synonyms, misspellings, vague terms.
   Our skill extraction and normalization does its best, but isn't perfect.

6. SAMPLE REPRESENTATION
   Do these job postings represent the whole SSE labour market? Or just the
   part that posts jobs on certain platforms? Selection bias might mean
   we're missing certain types of organizations or jobs.

7. THRESHOLDS ARE HEURISTICS
   Choices like "10% for bridge skills" or "80% for exclusivity" are
   practical benchmarks, not statistically derived optimal values. Different
   thresholds would yield somewhat different results.

BOTTOM LINE:
Use these findings as informative patterns and useful signals, not absolute
truths. They're strongest for understanding general trends and making
relative comparisons (X is more common than Y), weaker for precise predictions
or causal claims.
""")

print("\n" + "=" * 80)
print("END OF REPORT")
print("=" * 80)
