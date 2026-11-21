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


def build_skill_network(cooccur_data, min_count=5, min_lift=1.5):
    """Build a network graph from skill co-occurrence data.

    Edges represent skills that appear together frequently (>= min_count)
    and more often than random chance (lift >= min_lift).
    Edge weights are the lift values.
    """
    G = nx.Graph()
    for _, row in cooccur_data.iterrows():
        if row["count"] >= min_count and row["lift"] >= min_lift:
            G.add_edge(row["skill_a"], row["skill_b"], weight=row["lift"], count=row["count"])
    return G


def find_optimal_cluster_count(distance_matrix, skill_list, max_k=20):
    """Determine optimal number of clusters using silhouette analysis.

    Returns the optimal k and a summary of scores for different k values.
    """
    print("\n" + "="*80)
    print("CLUSTER COUNT SELECTION")
    print("="*80)
    print("\nTesting different numbers of clusters using silhouette analysis.")
    print("Silhouette scores range from -1 to 1, where higher is better.")
    print("A high score means clusters are dense and well-separated.\n")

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

    # Find optimal k (highest silhouette score)
    optimal_idx = np.argmax(silhouette_scores)
    optimal_k = list(k_range)[optimal_idx]

    # Print table of scores
    print("k  | Silhouette Score")
    print("---|----------------")
    for k, score in zip(k_range, silhouette_scores):
        marker = " <-- OPTIMAL" if k == optimal_k else ""
        print(f"{k:2d} | {score:.4f}{marker}")

    print(f"\nSelected {optimal_k} clusters (highest silhouette score: {silhouette_scores[optimal_idx]:.4f})")

    return optimal_k, list(zip(k_range, silhouette_scores))


def community_detection_clustering(G, skill_freq):
    """Use network community detection to find skill clusters.

    Uses the Louvain method (via networkx's greedy modularity) to find
    communities in the skill co-occurrence network.
    """
    print("\n" + "="*80)
    print("COMMUNITY DETECTION (Alternative Method)")
    print("="*80)
    print("\nUsing greedy modularity maximization to detect communities")
    print("in the skill co-occurrence network.\n")

    communities = list(nx.community.greedy_modularity_communities(G))

    print(f"Found {len(communities)} communities")
    print(f"Modularity score: {nx.community.modularity(G, communities):.4f}")
    print("(Modularity ranges from -0.5 to 1; higher means stronger community structure)\n")

    # Convert to cluster format
    clusters = []
    for i, community in enumerate(communities):
        skills = sorted(community, key=lambda s: skill_freq.get(s, 0), reverse=True)
        total_jobs = sum(skill_freq.get(s, 0) for s in skills)
        clusters.append({
            "cluster_id": i,
            "skills": skills,
            "size": len(skills),
            "total_job_mentions": total_jobs
        })

    # Sort by total job mentions
    clusters.sort(key=lambda c: c["total_job_mentions"], reverse=True)

    return clusters


def hierarchical_clustering(G, skill_freq, n_clusters=None):
    """Perform hierarchical clustering on the skill network.

    Converts the network to a distance matrix and applies agglomerative clustering.
    If n_clusters is None, determines the optimal number automatically.
    """
    print("\n" + "="*80)
    print("HIERARCHICAL CLUSTERING")
    print("="*80)

    # Get connected skills (nodes with at least one edge)
    connected_skills = sorted([node for node in G.nodes() if G.degree(node) > 0])

    if len(connected_skills) < 2:
        print("\nNot enough connected skills for clustering.")
        return []

    print(f"\nClustering {len(connected_skills)} skills that co-occur with others.")
    print("Using agglomerative clustering with average linkage.\n")

    # Build distance matrix (inverse of lift, scaled)
    n = len(connected_skills)
    skill_to_idx = {skill: i for i, skill in enumerate(connected_skills)}
    distance_matrix = np.ones((n, n))

    for i, skill_a in enumerate(connected_skills):
        distance_matrix[i, i] = 0
        for skill_b in G.neighbors(skill_a):
            if skill_b in skill_to_idx:
                j = skill_to_idx[skill_b]
                lift = G[skill_a][skill_b]["weight"]
                # Convert lift to distance: higher lift = lower distance
                # Use 1/lift, capped at 1.0
                distance_matrix[i, j] = min(1.0, 1.0 / lift)
                distance_matrix[j, i] = distance_matrix[i, j]

    # Determine optimal number of clusters if not specified
    if n_clusters is None:
        n_clusters, scores = find_optimal_cluster_count(distance_matrix, connected_skills)

    # Perform clustering
    clusterer = AgglomerativeClustering(
        n_clusters=n_clusters,
        metric='precomputed',
        linkage='average'
    )
    labels = clusterer.fit_predict(distance_matrix)

    # Group skills by cluster
    clusters = defaultdict(list)
    for skill, label in zip(connected_skills, labels):
        clusters[label].append(skill)

    # Convert to sorted list format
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

    # Sort by total job mentions (largest clusters first)
    cluster_list.sort(key=lambda c: c["total_job_mentions"], reverse=True)

    return cluster_list


def generate_cluster_name(skills, skill_freq, max_skills=3):
    """Generate a descriptive name from the most frequent skills in the cluster."""
    top_skills = sorted(skills[:10], key=lambda s: skill_freq.get(s, 0), reverse=True)
    name_parts = [_skill_label(s) for s in top_skills[:max_skills]]
    return " / ".join(name_parts)


def analyze_cluster_language(skills):
    """Determine if cluster is primarily English, French, or mixed."""
    # Simple heuristic: look for common French words/patterns
    french_indicators = {
        "de", "des", "du", "la", "le", "les", "et", "à",
        "gestion", "soutien", "éducation", "intervention"
    }

    french_count = 0
    english_count = 0

    for skill in skills:
        words = set(skill.lower().split())
        if words & french_indicators:
            french_count += 1
        else:
            english_count += 1

    if french_count > english_count * 2:
        return "French-dominant"
    elif english_count > french_count * 2:
        return "English-dominant"
    else:
        return "Mixed"


def print_cluster_analysis(clusters, skill_sets, n_jobs):
    """Print detailed analysis of discovered clusters."""
    print("\n" + "="*80)
    print("DISCOVERED SKILL CLUSTERS")
    print("="*80)
    print(f"\nFound {len(clusters)} skill clusters from co-occurrence analysis.")
    print("Clusters are ordered by total job mentions (sum of all skill frequencies).\n")

    membership = [set() for _ in skill_sets]

    for cluster in clusters:
        cluster_skills = set(cluster["skills"])
        name = generate_cluster_name(cluster["skills"], skill_freq)
        language = analyze_cluster_language(cluster["skills"])

        # Count jobs that have at least 2 skills from this cluster
        jobs_with_cluster = 0
        for i, job_skills in enumerate(skill_sets):
            overlap = len(job_skills & cluster_skills)
            if overlap >= 2:
                jobs_with_cluster += 1
                membership[i].add(cluster["cluster_id"])

        pct = 100 * jobs_with_cluster / n_jobs

        print(f"\nCluster {cluster['cluster_id'] + 1}: {name}")
        print(f"  Language: {language}")
        print(f"  Size: {cluster['size']} skills")
        print(f"  Jobs with 2+ skills from cluster: {jobs_with_cluster} ({pct:.1f}%)")
        print(f"  Total skill mentions across all jobs: {cluster['total_job_mentions']}")
        print(f"  Top skills: {', '.join(cluster['skills'][:8])}")
        if len(cluster["skills"]) > 8:
            print(f"  ... and {len(cluster['skills']) - 8} more")

    # Overall coverage statistics
    jobs_in_any_cluster = sum(1 for m in membership if len(m) > 0)
    jobs_in_multiple = sum(1 for m in membership if len(m) > 1)

    print(f"\n{'='*80}")
    print("COVERAGE SUMMARY")
    print("="*80)
    print(f"Jobs in at least one cluster: {jobs_in_any_cluster} ({100*jobs_in_any_cluster/n_jobs:.1f}%)")
    print(f"Jobs in multiple clusters: {jobs_in_multiple} ({100*jobs_in_multiple/n_jobs:.1f}%)")

    # Cluster size distribution
    cluster_sizes = [c["size"] for c in clusters]
    print(f"\nCluster size distribution:")
    print(f"  Min: {min(cluster_sizes)} skills")
    print(f"  Max: {max(cluster_sizes)} skills")
    print(f"  Mean: {np.mean(cluster_sizes):.1f} skills")
    print(f"  Median: {np.median(cluster_sizes):.0f} skills")


unique_skills = sorted(skill_freq)
skill_sets = [set(skills) for skills in df["skills"]]

print("="*80)
print("SSE JOB SKILLS ANALYSIS")
print("="*80)
print(f"\nSSE jobs with skills: {n_jobs}")
print(f"Unique skills: {len(unique_skills)}")

print(f"\n{in_demand_sentence(top_skills)}")
print(f"\nSkill frequency (top {TOP_N} by job count):")
print(top_skills.to_string(index=False))

print(f"\n\nUnique skill pairs: {len(cooccur)}")
print("\nTop co-occurring pairs (by count):")
print(cooccur.head(30).to_string(index=False))

# Build skill network and discover clusters
print("\n\n" + "="*80)
print("BUILDING SKILL CO-OCCURRENCE NETWORK")
print("="*80)
print("\nCreating network where edges connect skills that:")
print("  - Co-occur in at least 5 jobs")
print("  - Have lift >= 1.5 (appear together more than random chance)")

G = build_skill_network(cooccur, min_count=5, min_lift=1.5)
print(f"\nNetwork statistics:")
print(f"  Nodes (skills): {G.number_of_nodes()}")
print(f"  Edges (co-occurrences): {G.number_of_edges()}")
print(f"  Connected components: {nx.number_connected_components(G)}")

# Use hierarchical clustering as the primary method
clusters = hierarchical_clustering(G, skill_freq)

# Also show community detection results for comparison
community_clusters = community_detection_clustering(G, skill_freq)

# Print detailed analysis of hierarchical clusters
print_cluster_analysis(clusters, skill_sets, n_jobs)

# Print summary comparison with community detection
print(f"\n\n{'='*80}")
print("COMPARISON: COMMUNITY DETECTION vs HIERARCHICAL CLUSTERING")
print("="*80)
print(f"\nCommunity detection found {len(community_clusters)} clusters")
print(f"Hierarchical clustering found {len(clusters)} clusters")
print("\nBoth methods group skills that co-occur frequently.")
print("Hierarchical clustering (used above) optimizes for cluster quality via silhouette score.")
print("Community detection maximizes network modularity.")
