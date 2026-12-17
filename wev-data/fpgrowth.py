"""Frequent-pattern mining over skill transactions.

Skill families in the report are frequent itemsets rather than geometric
clusters: we mine the sets of skills that actually co-occur in enough postings,
then keep the closed ones so each family is reported at its fullest extent
instead of once per subset.

FP-Growth is implemented here rather than pulled from a library so the report
runs with nothing beyond the repo venv.
"""

from __future__ import annotations

from collections import Counter, defaultdict


class _Node:
    __slots__ = ("item", "count", "parent", "children")

    def __init__(self, item, count, parent):
        self.item = item
        self.count = count
        self.parent = parent
        self.children: dict = {}


def _build_tree(transactions, min_count: int):
    """Build an FP-tree from (items, weight) pairs.

    Returns the per-item node lists and the item supports that survived
    `min_count`; the root itself is never needed by the caller.
    """
    counts: Counter = Counter()
    for items, weight in transactions:
        for item in items:
            counts[item] += weight
    support = {item: count for item, count in counts.items() if count >= min_count}
    if not support:
        return {}, {}

    root = _Node(None, 0, None)
    nodes: dict = defaultdict(list)

    for items, weight in transactions:
        frequent = [i for i in items if i in support]
        if not frequent:
            continue
        # Most frequent first, so shared prefixes collapse onto the same branch.
        frequent.sort(key=lambda i: (-support[i], i))

        current = root
        for item in frequent:
            child = current.children.get(item)
            if child is None:
                child = _Node(item, 0, current)
                current.children[item] = child
                nodes[item].append(child)
            child.count += weight
            current = child

    return nodes, support


def _mine(
    nodes, support, min_count: int, suffix: frozenset, max_len, found: dict
) -> None:
    for item in sorted(support, key=lambda i: (support[i], i)):
        pattern = suffix | {item}
        found[frozenset(pattern)] = support[item]

        if max_len is not None and len(pattern) >= max_len:
            continue

        conditional = []
        for node in nodes[item]:
            path = []
            parent = node.parent
            while parent is not None and parent.item is not None:
                path.append(parent.item)
                parent = parent.parent
            if path:
                conditional.append((path, node.count))

        if conditional:
            sub_nodes, sub_support = _build_tree(conditional, min_count)
            if sub_support:
                _mine(sub_nodes, sub_support, min_count, pattern, max_len, found)


def frequent_itemsets(transactions, min_count: int, max_len: int | None = None) -> dict:
    """Mine every itemset appearing in at least `min_count` transactions.

    `transactions` is an iterable of item collections (one per job).
    Returns {frozenset(items): support count}.
    """
    weighted = [(list(set(items)), 1) for items in transactions if items]
    nodes, support = _build_tree(weighted, min_count)
    if not support:
        return {}

    found: dict = {}
    _mine(nodes, support, min_count, frozenset(), max_len, found)
    return found


def _subsets_with_equal_support(itemsets, require_equal_support: bool) -> set:
    """Collect itemsets that a larger frequent itemset already accounts for."""
    by_length: dict = defaultdict(list)
    for itemset in itemsets:
        by_length[len(itemset)].append(itemset)

    redundant = set()
    for length, larger_sets in by_length.items():
        smaller = by_length.get(length - 1)
        if not smaller:
            continue
        smaller_lookup = set(smaller)
        for larger in larger_sets:
            for item in larger:
                subset = larger - {item}
                if subset not in smaller_lookup:
                    continue
                if not require_equal_support or itemsets[subset] == itemsets[larger]:
                    redundant.add(subset)
    return redundant


def closed_itemsets(itemsets: dict) -> dict:
    """Keep itemsets with no superset of the same support.

    A closed itemset is the fullest description of a co-occurrence pattern:
    if "budgeting" and "grant writing" always show up with "fundraising", only
    the three-skill set is reported.
    """
    redundant = _subsets_with_equal_support(itemsets, require_equal_support=True)
    return {items: count for items, count in itemsets.items() if items not in redundant}


def maximal_itemsets(itemsets: dict) -> dict:
    """Keep itemsets that have no frequent superset at all."""
    redundant = _subsets_with_equal_support(itemsets, require_equal_support=False)
    return {items: count for items, count in itemsets.items() if items not in redundant}
