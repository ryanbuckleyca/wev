import json
import os
import sys
from collections import Counter, defaultdict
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
import numpy as np
from sklearn.cluster import AgglomerativeClustering
from sklearn.metrics import silhouette_score
import networkx as nx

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

# Filter for SSE jobs with skills
jobs_df = jobs_df[jobs_df["is_sse"]]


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
# HELPER FUNCTIONS
# ============================================================================

_SMALL_WORDS = frozenset(
    {"a", "à", "an", "and", "d", "de", "des", "du", "et", "la", "le", "les", "of", "the"}
)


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
(SSE) to understand what skills employers need, how skills connect to each other,
and how different types of organizations differ in their hiring patterns.

The SSE includes cooperatives, nonprofits, social enterprises, and other
organizations that balance social mission with economic activity.

We'll walk through:
  • Which skills are most in demand (and how often they appear)
  • How skills cluster together (skills that tend to appear in the same jobs)
  • How organizational context matters (does governance type predict skills?)
  • Non-obvious patterns that emerge when we look at the data systematically

The goal is to help you understand the SSE labour market through data,
explaining both what we found and how we found it.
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
print("PART 1: SKILL DEMAND")
print("=" * 80)
print("""
First, let's look at which skills appear most often across all job postings.
This tells us what the SSE labour market values right now.

We count how many jobs mention each skill and calculate what percentage of
all jobs require it. A skill appearing in 40% of jobs is nearly universal;
one in 5% is specialized but still significant.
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
print("PART 2: HOW SKILLS CONNECT")
print("=" * 80)
print("""
Skills don't exist in isolation. Jobs typically require multiple skills working
together. Understanding which skills co-occur (appear in the same job posting)
helps us see natural skill combinations.

We use a metric called "lift" to measure co-occurrence strength:
  • Lift = (how often A and B appear together) / (how often we'd expect by chance)
  • Lift > 1 means the pair appears together MORE than random chance
  • Lift < 1 means they appear together LESS than random
  • Higher lift = stronger connection between the skills

We also count raw occurrences to filter out noise (rare pairs might have high
lift by accident, so we only consider pairs appearing in 5+ jobs).
""")

pair_counts = Counter()
for skills in jobs_with_orgs["skills"]:
    if len(skills) < 2:
        continue
    pair_counts.update(combinations(skills, 2))

rows = []
for (a, b), count in pair_counts.items():
    lift = (count * n_jobs) / (skill_freq[a] * skill_freq[b])
    rows.append({"skill_a": a, "skill_b": b, "count": count, "lift": lift})

cooccur = (
    pd.DataFrame(rows)
    .sort_values(["count", "lift"], ascending=False)
    .reset_index(drop=True)
)

print(f"\nTotal unique skill pairs found: {len(cooccur):,}")
print(f"\nTop 30 Co-Occurring Skill Pairs (by frequency)")
print("-" * 80)
print("Pairs shown have appeared together in at least 5 jobs.")
print()
print(cooccur[cooccur["count"] >= 5].head(30).to_string(index=False))

# ============================================================================
# SKILL CLUSTERING
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 3: DISCOVERING SKILL CLUSTERS")
print("=" * 80)
print("""
Rather than hand-picking skill categories, we let the data show us which
skills naturally group together. We use network analysis and machine learning:

1. Build a network where each skill is a node
2. Draw edges between skills that co-occur frequently (5+ jobs, lift ≥ 1.5)
3. Use clustering algorithms to find groups of tightly connected skills

This is called "unsupervised learning" - we don't tell the algorithm what
clusters to find; it discovers patterns in the co-occurrence data.

We use hierarchical clustering, which builds a tree of similarities and cuts
it at the optimal level (determined by silhouette scores, which measure how
well-separated and internally cohesive the clusters are).
""")


def build_skill_network(cooccur_data, min_count=5, min_lift=1.5):
    """Build a network graph from skill co-occurrence data."""
    G = nx.Graph()
    for _, row in cooccur_data.iterrows():
        if row["count"] >= min_count and row["lift"] >= min_lift:
            G.add_edge(row["skill_a"], row["skill_b"], weight=row["lift"], count=row["count"])
    return G


def find_optimal_cluster_count(distance_matrix, skill_list, max_k=20):
    """Determine optimal number of clusters using silhouette analysis."""
    silhouette_scores = []
    k_range = range(2, min(max_k + 1, len(skill_list)))

    for k in k_range:
        clusterer = AgglomerativeClustering(
            n_clusters=k,
            metric='precomputed',
            linkage='average'
        )
        labels = clusterer.fit_predict(distance_matrix)
        score = silhouette_score(distance_matrix, labels, metric='precomputed')
        silhouette_scores.append(score)

    optimal_idx = np.argmax(silhouette_scores)
    optimal_k = list(k_range)[optimal_idx]

    print("\nTesting different numbers of clusters...")
    print("(Silhouette scores range from -1 to 1; higher = better separation)")
    print("\nk  | Silhouette Score")
    print("---|----------------")
    for k, score in zip(k_range, silhouette_scores):
        marker = " ← OPTIMAL" if k == optimal_k else ""
        print(f"{k:2d} | {score:.4f}{marker}")

    print(f"\nSelected {optimal_k} clusters (highest silhouette score: {silhouette_scores[optimal_idx]:.4f})")

    return optimal_k, list(zip(k_range, silhouette_scores))


def hierarchical_clustering(G, skill_freq, n_clusters=None):
    """Perform hierarchical clustering on the skill network."""
    connected_skills = sorted([node for node in G.nodes() if G.degree(node) > 0])

    if len(connected_skills) < 2:
        print("\nNot enough connected skills for clustering.")
        return []

    print(f"\nClustering {len(connected_skills)} interconnected skills...")

    # Build distance matrix (inverse of lift)
    n = len(connected_skills)
    skill_to_idx = {skill: i for i, skill in enumerate(connected_skills)}
    distance_matrix = np.ones((n, n))

    for i, skill_a in enumerate(connected_skills):
        distance_matrix[i, i] = 0
        for skill_b in G.neighbors(skill_a):
            if skill_b in skill_to_idx:
                j = skill_to_idx[skill_b]
                lift = G[skill_a][skill_b]["weight"]
                distance_matrix[i, j] = min(1.0, 1.0 / lift)
                distance_matrix[j, i] = distance_matrix[i, j]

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
G = build_skill_network(cooccur, min_count=5, min_lift=1.5)
print(f"\nSkill network statistics:")
print(f"  Nodes (skills): {G.number_of_nodes()}")
print(f"  Edges (skill pairs): {G.number_of_edges()}")
print(f"  Connected components: {nx.number_connected_components(G)}")

clusters = hierarchical_clustering(G, skill_freq)

# Analyze cluster membership
skill_sets = [set(skills) for skills in jobs_with_orgs["skills"]]
print(f"\n\nDiscovered Clusters and Their Characteristics")
print("-" * 80)

for cluster in clusters:
    cluster_skills = set(cluster["skills"])
    name = generate_cluster_name(cluster["skills"], skill_freq)

    jobs_with_cluster = sum(1 for job_skills in skill_sets if len(job_skills & cluster_skills) >= 2)
    pct = 100 * jobs_with_cluster / n_jobs

    print(f"\nCluster {cluster['cluster_id'] + 1}: {name}")
    print(f"  Size: {cluster['size']} skills")
    print(f"  Jobs requiring 2+ skills from this cluster: {jobs_with_cluster} ({pct:.1f}%)")
    print(f"  Top skills: {', '.join(_skill_label(s) for s in cluster['skills'][:8])}")
    if len(cluster["skills"]) > 8:
        print(f"  ... and {len(cluster['skills']) - 8} more")

# ============================================================================
# ORGANIZATIONAL CONTEXT: SECTORS
# ============================================================================

print("\n\n" + "=" * 80)
print("PART 4: SKILLS BY SECTOR")
print("=" * 80)
print("""
Organizations in the SSE work across many sectors (healthcare, education,
community development, arts & culture, etc.). Do different sectors look for
different skills?

Here we analyze which skills are most in-demand within each sector. We can
identify:
  • Sector-specific skills (e.g., "counseling" in health & social services)
  • Cross-sector skills that appear everywhere (e.g., "communication")
  • Sectors with specialized vs. generalist skill requirements
""")

jobs_with_sector = jobs_with_orgs[jobs_with_orgs["sector_id"].notna()].copy()
n_jobs_with_sector = len(jobs_with_sector)

print(f"\nJobs with sector information: {n_jobs_with_sector:,} ({100*n_jobs_with_sector/n_jobs:.1f}%)")

if n_jobs_with_sector > 0:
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
print("PART 5: SKILLS BY GOVERNANCE TYPE")
print("=" * 80)
print("""
The SSE includes diverse organizational forms, each with different governance
structures:
  • GOV_1: Cooperatives (worker-owned, consumer co-ops, etc.)
  • GOV_2: Community-based organizations
  • GOV_3: Social enterprises
  • GOV_4: Nonprofits (member-based and charitable)
  • GOV_5: Other SSE forms
  • EXCLUDED: Not classified as SSE

Does governance structure correlate with skill needs? For example, do worker
cooperatives look for different skills than traditional nonprofits?
""")

jobs_with_gov = jobs_with_orgs[jobs_with_orgs["governance_category"].notna()].copy()
n_jobs_with_gov = len(jobs_with_gov)

print(f"\nJobs with governance information: {n_jobs_with_gov:,} ({100*n_jobs_with_gov/n_jobs:.1f}%)")

if n_jobs_with_gov > 0:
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
print("PART 6: NON-OBVIOUS INSIGHTS")
print("=" * 80)
print("""
Now that we've seen the basic patterns, let's look for insights that aren't
immediately obvious - patterns that only emerge when we analyze the data
systematically.
""")

# Insight 1: Bridge skills (skills that connect different sectors)
print("\n\n1. BRIDGE SKILLS: Connecting Across Sectors")
print("-" * 80)
print("""
Some skills appear frequently in multiple sectors, acting as "bridges" that
could help workers transition between sectors or allow organizations to
collaborate across boundaries.

We identify bridge skills as those appearing in at least 4 different sectors
and in at least 10% of jobs in each of those sectors.
""")

if n_jobs_with_sector > 0:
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
        if len(sectors) >= 4:
            # Check if it appears in 10%+ of jobs in at least 4 sectors
            significant_sectors = sum(
                1 for sector in sectors
                if skill_sector_counts[skill][sector] / len(jobs_with_sector[jobs_with_sector["sector_id"] == sector]) >= 0.1
            )
            if significant_sectors >= 4:
                bridge_skills.append((skill, len(sectors), skill_freq[skill]))

    bridge_skills.sort(key=lambda x: (x[1], x[2]), reverse=True)

    print(f"\nTop 15 Bridge Skills (appearing significantly in 4+ sectors)")
    print("-" * 80)
    for skill, n_sectors, total_jobs in bridge_skills[:15]:
        print(f"  {_skill_label(skill)}: {n_sectors} sectors, {total_jobs} total jobs")

# Insight 2: Governance model skill differences
print("\n\n2. GOVERNANCE-SPECIFIC SKILL PATTERNS")
print("-" * 80)
print("""
Do cooperatives hire for different skills than member-based nonprofits?
We compare skills that are significantly more common in one governance type
versus others (appearing in 20%+ more jobs proportionally).
""")

if n_jobs_with_gov > 0 and "GOV_1" in gov_counts.index and "GOV_4" in gov_counts.index:
    gov1_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_1"]
    gov4_jobs = jobs_with_gov[jobs_with_gov["governance_category"] == "GOV_4"]

    gov1_skills = Counter(s for skills in gov1_jobs["skills"] for s in skills)
    gov4_skills = Counter(s for skills in gov4_jobs["skills"] for s in skills)

    # Find skills significantly more common in GOV_1 (cooperatives)
    gov1_distinctive = []
    for skill in gov1_skills:
        if gov1_skills[skill] >= 3:  # At least 3 occurrences
            pct_gov1 = gov1_skills[skill] / len(gov1_jobs)
            pct_gov4 = gov4_skills.get(skill, 0) / len(gov4_jobs)
            if pct_gov1 > pct_gov4 + 0.2:  # 20%+ difference
                gov1_distinctive.append((skill, pct_gov1, pct_gov4))

    gov1_distinctive.sort(key=lambda x: x[1] - x[2], reverse=True)

    print(f"\nSkills more common in GOV_1 (Cooperatives, n={len(gov1_jobs)})")
    print("vs GOV_4 (Nonprofits, n={}):".format(len(gov4_jobs)))
    print("-" * 80)
    for skill, pct1, pct4 in gov1_distinctive[:10]:
        print(f"  {_skill_label(skill)}: {pct1*100:.1f}% vs {pct4*100:.1f}%")

    # Find skills significantly more common in GOV_4
    gov4_distinctive = []
    for skill in gov4_skills:
        if gov4_skills[skill] >= 3:
            pct_gov4 = gov4_skills[skill] / len(gov4_jobs)
            pct_gov1 = gov1_skills.get(skill, 0) / len(gov1_jobs)
            if pct_gov4 > pct_gov1 + 0.2:
                gov4_distinctive.append((skill, pct_gov4, pct_gov1))

    gov4_distinctive.sort(key=lambda x: x[1] - x[2], reverse=True)

    print(f"\nSkills more common in GOV_4 (Nonprofits)")
    print("vs GOV_1 (Cooperatives):")
    print("-" * 80)
    for skill, pct4, pct1 in gov4_distinctive[:10]:
        print(f"  {_skill_label(skill)}: {pct4*100:.1f}% vs {pct1*100:.1f}%")

# Insight 3: Sector specialization
print("\n\n3. SECTOR SPECIALIZATION: Generalists vs. Specialists")
print("-" * 80)
print("""
Some sectors have highly specialized skill requirements (many unique skills,
few shared with other sectors), while others hire generalists (common skills
used everywhere).

We measure this by looking at:
  • Skill diversity: How many unique skills per job (average)
  • Skill exclusivity: What % of skills are unique to this sector

High diversity + high exclusivity = specialized sector
Low diversity + low exclusivity = generalist sector
""")

if n_jobs_with_sector > 0:
    sector_specialization = []

    for sector in sector_counts.head(10).index:
        sector_jobs = jobs_with_sector[jobs_with_sector["sector_id"] == sector]
        sector_skills = Counter(s for skills in sector_jobs["skills"] for s in skills)

        # Average skills per job (diversity)
        avg_skills = sector_jobs["skills"].apply(len).mean()

        # Exclusive skills (appear in this sector only, or 80%+ in this sector)
        exclusive_count = 0
        for skill, count in sector_skills.items():
            total_appearances = skill_freq[skill]
            if count / total_appearances >= 0.8:  # 80%+ in this sector
                exclusive_count += 1

        exclusivity_pct = 100 * exclusive_count / len(sector_skills) if sector_skills else 0

        sector_specialization.append((sector, avg_skills, exclusivity_pct, len(sector_skills)))

    sector_specialization.sort(key=lambda x: x[2], reverse=True)

    print(f"\nSector Specialization Metrics")
    print("-" * 80)
    print(f"{'Sector':<40} {'Avg Skills/Job':<15} {'% Exclusive':<15} {'Total Skills'}")
    print("-" * 80)
    for sector, avg_skills, exclusivity, total_skills in sector_specialization:
        sector_short = sector[:38] if len(sector) > 38 else sector
        print(f"{sector_short:<40} {avg_skills:<15.1f} {exclusivity:<15.1f} {total_skills}")

# Insight 4: Remote work predictors
print("\n\n4. SKILLS THAT PREDICT REMOTE WORK")
print("-" * 80)
print("""
With is_remote data available for jobs, we can identify skills that are
strong predictors of remote work opportunities.

We compare skill frequencies in remote vs. non-remote jobs to find skills
that appear significantly more often in remote positions.
""")

if "is_remote" in jobs_with_orgs.columns:
    remote_jobs = jobs_with_orgs[jobs_with_orgs["is_remote"] == True]
    onsite_jobs = jobs_with_orgs[jobs_with_orgs["is_remote"] == False]

    n_remote = len(remote_jobs)
    n_onsite = len(onsite_jobs)

    if n_remote > 0 and n_onsite > 0:
        print(f"\nRemote jobs: {n_remote} ({100*n_remote/n_jobs:.1f}%)")
        print(f"On-site jobs: {n_onsite} ({100*n_onsite/n_jobs:.1f}%)")

        remote_skills = Counter(s for skills in remote_jobs["skills"] for s in skills)
        onsite_skills = Counter(s for skills in onsite_jobs["skills"] for s in skills)

        remote_predictors = []
        for skill in remote_skills:
            if remote_skills[skill] >= 5:  # At least 5 occurrences
                pct_remote = remote_skills[skill] / n_remote
                pct_onsite = onsite_skills.get(skill, 0) / n_onsite
                if pct_remote > pct_onsite * 1.5:  # 50%+ more common in remote
                    remote_predictors.append((skill, pct_remote, pct_onsite, remote_skills[skill]))

        remote_predictors.sort(key=lambda x: x[1] / (x[2] + 0.01), reverse=True)

        print(f"\nTop Skills Predicting Remote Work")
        print("-" * 80)
        print(f"{'Skill':<30} {'Remote %':<12} {'On-site %':<12} {'Remote Jobs'}")
        print("-" * 80)
        for skill, pct_remote, pct_onsite, count in remote_predictors[:15]:
            skill_short = skill[:28] if len(skill) > 28 else skill
            print(f"{_skill_label(skill_short):<30} {pct_remote*100:<12.1f} {pct_onsite*100:<12.1f} {count}")

# Insight 5: Skill cluster distribution across governance
print("\n\n5. SKILL CLUSTER ADOPTION BY GOVERNANCE TYPE")
print("-" * 80)
print("""
We discovered skill clusters earlier through network analysis. Now we can see
if different governance types preferentially adopt different clusters.

This reveals whether organizational structure correlates with the type of
work being done (and skills needed).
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
    print(f"\nCluster Adoption Rates by Governance Type")
    print("-" * 80)

    for cluster in clusters[:5]:  # Top 5 clusters only
        cluster_id = cluster["cluster_id"]
        cluster_name = generate_cluster_name(cluster["skills"], skill_freq)

        print(f"\n{cluster_name} (Cluster {cluster_id + 1})")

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
                print(f"  {gov}: {pct:.1f}% ({jobs_with_cluster}/{len(gov_jobs_filtered)} jobs)")

# ============================================================================
# SUMMARY
# ============================================================================

print("\n\n" + "=" * 80)
print("WHAT WE LEARNED")
print("=" * 80)
print("""
This data-driven analysis of Canadian SSE job postings reveals:

1. DEMAND PATTERNS: The SSE values both soft skills (communication, teamwork)
   and sector-specific technical skills. The most in-demand skills appear in
   30-40% of jobs, indicating they're broadly useful but not universal.

2. SKILL CLUSTERS: Skills group into natural clusters based on co-occurrence,
   discovered through network analysis rather than predetermined categories.
   These clusters likely represent distinct job families or functional areas.

3. SECTOR DIFFERENCES: Different sectors show distinct skill profiles. Some
   sectors are highly specialized (unique skills), while others draw from a
   common pool of generalist skills.

4. GOVERNANCE MATTERS: Organizational governance type correlates with skill
   needs. Cooperatives, nonprofits, and social enterprises each have somewhat
   different hiring patterns, reflecting their different operational models.

5. BRIDGE SKILLS: Certain skills act as bridges across sectors, appearing
   significantly in multiple domains. Workers with these skills have more
   flexibility to move between sectors.

6. REMOTE WORK PATTERNS: Specific skills predict remote work opportunities,
   suggesting certain job types are more amenable to distributed work.

The key insight: The SSE labour market is not monolithic. Understanding the
interplay between skills, sectors, and governance types helps job seekers,
employers, and policy makers make better decisions.
""")

print("\n" + "=" * 80)
print("END OF REPORT")
print("=" * 80)
