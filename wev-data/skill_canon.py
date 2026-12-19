"""Collapse raw skill phrases into canonical skills.

`skills_raw` holds the phrases the extraction LLM wrote down, so one skill
reaches us as "excel", "microsoft excel", "ms excel" and "spreadsheets", and
again as its French equivalent. Counting those phrases directly splits demand
across labels, so everything is merged here before any analysis runs.

Three merge signals, in order of trust:

1. Core key - two phrases match once brand names, proficiency words and
   stopwords are stripped ("ms excel" and "excel avance" both reduce to
   "excel"). Purely lexical, so it is always trusted.
2. Embedding similarity - multilingual vectors above a high threshold, which
   is what links "project management" to "gestion de projet".
3. Overrides in skill_synonym_overrides.json, which force or forbid merges the
   first two get wrong, and can name a skill by hand.

Groups are then rebuilt around their most frequent member, so a phrase only
stays in a group if it is similar to that member directly. Without that step a
chain of near-matches (a~b, b~c) would pull unrelated skills into one skill.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np

_DIR = Path(__file__).resolve().parent
OVERRIDES_PATH = _DIR / "skill_synonym_overrides.json"
CROSSLANG_PATH = _DIR / "skill_crosslang_pairs.json"
CACHE_PATH = _DIR / ".cache" / "phrase_embeddings.npz"

EMBED_MODEL = "jinaai/jina-embeddings-v3"
# Pinned hub commits: the model, and the repo its custom code comes from
# (trust_remote_code). A new upload can't change the embeddings or run new code
# until these are bumped on purpose. The embedding cache is keyed by phrase
# only, so after a bump delete wev-data/.cache/ to re-embed with the new model.
EMBED_MODEL_REVISION = "ab036b023d30b4d1138c4c3bfa9f0c445ab455d6"
EMBED_CODE_REVISION = "bd55a5ec8e6c0fb1d6c26efb4b6a4a74ce8a88d3"
EMBED_DIM = 1024
EMBED_BATCH = 256

# Cosine thresholds. LINK_THRESHOLD proposes a merge; MEMBER_THRESHOLD is what a
# phrase must keep against the group's canonical label to stay in the group.
# Unrelated SSE skills sit around 0.60, translations and aliases around 0.85+.
LINK_THRESHOLD = 0.88
MEMBER_THRESHOLD = 0.84

# True translations often sit below LINK_THRESHOLD, because a multilingual
# model keeps some trace of which language a phrase is in and that pushes
# every cross-language pair apart. Merging on this lower bar automatically
# would be reckless, so pairs in this band are written to a review file
# instead and only merged once a person has approved them.
CROSSLANG_FLOOR = 0.78

# Neighbours averaged when measuring how "popular" a phrase is across the
# language divide. Used to cancel out hubs: see _crosslang_candidates.
CSLS_NEIGHBOURS = 4

# Tokens that qualify a skill (vendor, proficiency, grammar) without changing
# which skill is meant, plus EN/FR stopwords.
MODIFIER_TOKENS = frozenset(
    {
        # vendors and packaging
        "microsoft",
        "ms",
        "msft",
        "google",
        "adobe",
        "apple",
        "suite",
        "software",
        "logiciel",
        "logiciels",
        "tool",
        "tools",
        "outil",
        "outils",
        "platform",
        "platforms",
        "plateforme",
        "plateformes",
        # proficiency and filler
        "advanced",
        "advance",
        "avance",
        "avancee",
        "intermediate",
        "intermediaire",
        "basic",
        "basics",
        "beginner",
        "debutant",
        "strong",
        "excellent",
        "excellente",
        "good",
        "bonne",
        "solid",
        "proficiency",
        "proficient",
        "maitrise",
        "knowledge",
        "connaissance",
        "connaissances",
        "skill",
        "skills",
        "competence",
        "competences",
        "ability",
        "abilities",
        "capacite",
        "capacites",
        "experience",
        "experienced",
        # verbs that only wrap the real noun
        "use",
        "using",
        "utilisation",
        "utiliser",
        "usage",
        # stopwords
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "with",
        "to",
        "au",
        "aux",
        "avec",
        "dans",
        "de",
        "des",
        "du",
        "en",
        "et",
        "l",
        "la",
        "le",
        "les",
        "ou",
        "pour",
        "sur",
        "un",
        "une",
        "d",
    }
)

_FRENCH_ACCENTS = "éèêëàâçôöûùïîœæ"

# A French phrase of two or more words almost always contains one of these.
# Their absence is therefore decent evidence that a multi-word phrase is NOT
# French, which is the only way this set is used. Single words are exempt:
# "marchandisage" and "plomberie" need no function word to be French.
_FRENCH_FUNCTION_WORDS = frozenset(
    {
        "a",
        "au",
        "aux",
        "avec",
        "d",
        "dans",
        "de",
        "des",
        "du",
        "en",
        "et",
        "l",
        "la",
        "le",
        "les",
        "ou",
        "par",
        "pour",
        "sans",
        "sur",
        "un",
        "une",
    }
)

# How much more French than English (or the reverse) a phrase has to look,
# per character n-gram, before the classifier is allowed to commit. Short
# phrases carry little signal and a wrong language label is worse than an
# honest "don't know". Correct calls mostly score above 0.4; the phrases the
# classifier gets wrong cluster below 0.15.
LANGUAGE_MARGIN = 0.20

_WHITESPACE = re.compile(r"\s+")
_EDGE_PUNCT = re.compile(
    r"^[\s\-\u2013\u2014\u2022*\u00b7.,;:/\\()\[\]\"']+|[\s\-\u2013\u2014\u2022*\u00b7.,;:/\\()\[\]\"']+$"
)
_TOKEN = re.compile(r"[^\W_]+", re.UNICODE)


def normalize_phrase(raw) -> str:
    """Lowercase and tidy a raw phrase without changing which words it uses."""
    text = unicodedata.normalize("NFKC", str(raw)).lower()
    text = text.replace("\u2019", "'").replace("`", "'")
    text = _EDGE_PUNCT.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


class PhraseLanguageDetector:
    """Tells whether a skill phrase is written in English or French.

    This is a different question from which language the posting was in: about
    38% of the skill phrases extracted from French postings were written in
    English, so the posting's language cannot stand in for the phrase's.

    Rather than hand-maintain a word list, we learn from the corpus itself.
    Posting descriptions come with a language already attached and that label
    is right about 98% of the time, which is ample training data for a
    character n-gram model. Character n-grams suit the job because they key on
    spelling patterns ("-tion de", "ment", "gestion") and still work on
    fragments far shorter than a sentence.
    """

    def __init__(self, texts=None, languages=None):
        self._model = None
        self._vectorizer = None
        if texts is not None and languages is not None:
            self._fit(texts, languages)

    def _fit(self, texts, languages) -> None:
        try:
            from sklearn.feature_extraction.text import CountVectorizer
            from sklearn.naive_bayes import MultinomialNB
            from sklearn.pipeline import make_pipeline
        except ImportError:
            return

        samples, labels = [], []
        for text, language in zip(texts, languages, strict=False):
            if language in ("en", "fr") and isinstance(text, str) and len(text) > 200:
                # A slice is plenty and keeps training to a couple of seconds.
                samples.append(text[:1500])
                labels.append(language)

        if len(set(labels)) < 2:
            return

        model = make_pipeline(
            CountVectorizer(
                analyzer="char_wb", ngram_range=(1, 4), min_df=3, max_features=60000
            ),
            MultinomialNB(),
        )
        model.fit(samples, labels)
        self._vectorizer = model.steps[0][1]
        self._model = model.steps[1][1]

    def detect(self, phrase: str) -> str:
        """Return 'fr', 'en', or '?' when the phrase is too ambiguous to call."""
        language, margin = self.lean(phrase)
        return language if margin >= LANGUAGE_MARGIN else "?"

    def lean(self, phrase: str) -> tuple[str, float]:
        """Which language the phrase leans toward, and by how much.

        The margin is what makes this usable. Naive Bayes multiplies the
        evidence from every n-gram, so its probabilities saturate at 0 and 1
        and say nothing about how sure it is; dividing the log-likelihood
        ratio by the number of n-grams recovers a per-character margin that
        does. A lean below the threshold is still worth something as a
        tie-breaker even though it is too weak to decide on its own.
        """
        if any(character in phrase for character in _FRENCH_ACCENTS):
            return "fr", float("inf")
        if (
            self._model is None
            or self._vectorizer is None
            or not _TOKEN.findall(phrase)
        ):
            return "?", 0.0

        counts = self._vectorizer.transform([phrase])
        scores = self._model._joint_log_likelihood(counts)[0]
        best = int(scores.argmax())
        margin = (scores[best] - scores[1 - best]) / max(counts.sum(), 1)
        return str(self._model.classes_[best]), float(margin)


def _deaccent(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text)
    return "".join(c for c in decomposed if not unicodedata.combining(c))


def _singular(token: str) -> str:
    if (
        len(token) > 3
        and token.endswith("s")
        and not token.endswith(("ss", "us", "is"))
    ):
        return token[:-1]
    return token


def core_key(phrase: str) -> str:
    """Reduce a phrase to the words that decide which skill it is.

    Tokens are sorted so word-order variants ("service client" / "client
    service") land on the same key.
    """
    tokens = [_singular(_deaccent(t)) for t in _TOKEN.findall(phrase)]
    core = [t for t in tokens if t not in MODIFIER_TOKENS]
    if not core:
        core = tokens
    return " ".join(sorted(core))


class _UnionFind:
    def __init__(self, size: int):
        self._parent = list(range(size))

    def find(self, i: int) -> int:
        root = i
        while self._parent[root] != root:
            root = self._parent[root]
        while self._parent[i] != root:
            self._parent[i], i = root, self._parent[i]
        return root

    def union(self, a: int, b: int) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self._parent[rb] = ra


class _TrustedGroups:
    """Groups that must stay whole (the hand merges in the overrides file). A
    link that would put two phrases ruled apart ("split") into one group is
    refused, however indirect the route."""

    def __init__(self, phrases: list[str], splits: set[frozenset[str]]):
        self._union = _UnionFind(len(phrases))
        self._members = {i: {p} for i, p in enumerate(phrases)}
        self._apart: dict[str, set[str]] = defaultdict(set)
        for pair in splits:
            a, b = tuple(pair)
            self._apart[a].add(b)
            self._apart[b].add(a)

    def root(self, i: int) -> int:
        return self._union.find(i)

    def clash(self, a: set[str], b: set[str]) -> bool:
        """True if any phrase in one set was ruled apart from one in the other."""
        small, large = (a, b) if len(a) <= len(b) else (b, a)
        return any(self._apart[p] & large for p in small if p in self._apart)

    def join(self, i: int, j: int) -> bool:
        ri, rj = self.root(i), self.root(j)
        if ri == rj:
            return True
        if self.clash(self._members[ri], self._members[rj]):
            return False
        self._union.union(ri, rj)
        kept = self.root(ri)
        gone = rj if kept == ri else ri
        self._members[kept] |= self._members.pop(gone)
        return True


def _load_overrides(
    path: Path,
) -> tuple[list[list[str]], set[frozenset[str]], dict[str, str]]:
    if not path.exists():
        return [], set(), {}
    data = json.loads(path.read_text())
    merges = [[normalize_phrase(p) for p in group] for group in data.get("merge", [])]
    splits = {
        frozenset({normalize_phrase(pair[0]), normalize_phrase(pair[1])})
        for pair in data.get("split", [])
        if len(pair) == 2
    }
    names = {
        normalize_phrase(member): normalize_phrase(name)
        for member, name in data.get("name", {}).items()
        if not member.startswith("_")
    }
    return merges, splits, names


def _apply_names(mapping: dict[str, str], names: dict[str, str]) -> dict[str, str]:
    """Give chosen skills a hand-picked name instead of their most common wording.

    A skill is normally named after the wording employers used most, which
    can be a brand ("excel") even when the skill also covers other products
    ("google sheets"). `names` maps any wording in the skill to the name to
    use instead.
    """
    renamed: dict[str, str] = {}
    for member, name in names.items():
        canonical = mapping.get(member)
        if canonical is None:
            continue  # the wording does not occur in this data
        renamed[canonical] = name
    taken = set(mapping.values()) - set(renamed)
    clash = taken & set(renamed.values())
    if clash:
        raise ValueError(
            f"Skill name(s) already used by another skill: {sorted(clash)}"
        )
    return {
        phrase: renamed.get(canonical, canonical)
        for phrase, canonical in mapping.items()
    }


def _crosslang_candidates(phrases, vectors, languages, counts, same_group=None):
    """Propose English/French pairs that look like translations but did not merge.

    Only mutual nearest neighbours are proposed: the French phrase has to be
    the closest French phrase to the English one AND the other way round. A
    one-way rule attaches every French community term to "community
    engagement", because a common phrase is the nearest neighbour of many
    loosely related ones. Requiring the match to hold in both directions
    leaves one pair per concept.

    Mutual nearest neighbours are run twice, under two different measures,
    and anything either one proposes is put forward.

    The second measure exists because of hubness: in spaces with this many
    dimensions a few phrases sit near everything, and a vague French phrase
    like "planification" ends up the closest match for dozens of unrelated
    English ones. A true pair like "accounts payable" and "comptes payables"
    then loses the mutual test to a hub it has nothing to do with. CSLS
    (Conneau et al., 2018) cancels the effect by subtracting how close each
    phrase sits to the other language in general, so being popular stops
    counting as being similar. It is the same correction the bitext mining
    literature uses to pull translation pairs out of large corpora.

    A pair is dropped when one phrase's words are contained in the other's.
    Those are a phrase and a narrower version of itself ("salesforce" and
    "salesforce development"), not a translation, and merging them is a
    question about scope rather than about language.
    """
    english = [i for i, p in enumerate(phrases) if languages[p] == "en"]
    french = [i for i, p in enumerate(phrases) if languages[p] == "fr"]
    if not english or not french:
        return []

    similarities = vectors[english] @ vectors[french].T

    # How close each phrase sits to the other language in general. Hubs score
    # high here, which is what gets subtracted back out below.
    neighbours = min(CSLS_NEIGHBOURS, similarities.shape[0], similarities.shape[1])
    english_pull = np.sort(similarities, axis=1)[:, -neighbours:].mean(axis=1)
    french_pull = np.sort(similarities, axis=0)[-neighbours:, :].mean(axis=0)
    csls = 2 * similarities - english_pull[:, None] - french_pull[None, :]

    def mutual_pairs(score):
        best_french = score.argmax(axis=1)
        best_english = score.argmax(axis=0)
        return {
            (row, int(column))
            for row, column in enumerate(best_french)
            if best_english[column] == row
        }

    proposals = []
    for row, column in sorted(mutual_pairs(similarities) | mutual_pairs(csls)):
        similarity = float(similarities[row, column])
        if not CROSSLANG_FLOOR <= similarity < LINK_THRESHOLD:
            continue
        en_phrase = phrases[english[row]]
        fr_phrase = phrases[french[column]]
        if same_group is not None and same_group(en_phrase, fr_phrase):
            continue
        en_words = set(core_key(en_phrase).split())
        fr_words = set(core_key(fr_phrase).split())
        if en_words <= fr_words or fr_words <= en_words:
            continue
        proposals.append(
            {
                "en": en_phrase,
                "fr": fr_phrase,
                "similarity": round(similarity, 3),
                "en_jobs": counts[en_phrase],
                "fr_jobs": counts[fr_phrase],
            }
        )

    proposals.sort(key=lambda p: -(p["en_jobs"] + p["fr_jobs"]))
    return proposals


def _write_text_atomic(path: Path, text: str) -> None:
    """Write `text` to `path` so a failed write leaves the old file as it was.

    The text goes to a temporary file next to `path`, which replaces `path`
    only once it is fully written; on any failure the temporary file is
    removed and the old file is untouched.
    """
    fd, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        # mkstemp makes the file private; keep the permissions the old one had.
        os.chmod(temp, path.stat().st_mode & 0o777 if path.exists() else 0o644)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise


def _review_crosslang(proposals, path: Path = CROSSLANG_PATH):
    """Merge new proposals into the review file and return the verdicts.

    Decisions already recorded are left exactly as they are; new pairs are
    appended with a null decision, which means "do nothing yet". Nothing is
    merged on the strength of similarity alone.

    With `proposals` None (no embeddings this run) the saved verdicts are
    still returned, but the file is only read: there is no fresh evidence to
    record.
    """
    existing = json.loads(path.read_text()) if path.exists() else {}
    decisions = {
        (normalize_phrase(entry["en"]), normalize_phrase(entry["fr"])): entry
        for entry in existing.get("pairs", [])
        if entry.get("en") and entry.get("fr")
    }

    for proposal in proposals or []:
        key = (proposal["en"], proposal["fr"])
        if key in decisions:
            # Refresh the evidence, keep the verdict.
            decisions[key].update(
                {k: proposal[k] for k in ("similarity", "en_jobs", "fr_jobs")}
            )
        else:
            decisions[key] = {**proposal, "decision": None, "note": ""}

    ordered = sorted(
        decisions.values(), key=lambda e: -(e.get("en_jobs", 0) + e.get("fr_jobs", 0))
    )
    if proposals is None:
        return _verdicts(ordered)
    _write_text_atomic(
        path,
        json.dumps(
            {
                "_comment": (
                    "English/French pairs that look like the same skill but scored below "
                    f'the automatic merge bar of {LINK_THRESHOLD}. Set "decision" to "merge" '
                    'to combine the two into one skill, or "reject" to keep them apart '
                    'for good. null means undecided, and nothing happens. Use "note" to '
                    "record why. Re-running the report refreshes the counts but never "
                    "changes a decision you have made."
                ),
                "pairs": ordered,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )
    return _verdicts(ordered)


def _verdicts(entries):
    """(approved pairs, rejected entries, undecided entries) from the review file."""
    approved = [(e["en"], e["fr"]) for e in entries if e.get("decision") == "merge"]
    rejected = [e for e in entries if e.get("decision") == "reject"]
    pending = [e for e in entries if e.get("decision") not in ("merge", "reject")]
    return approved, rejected, pending


def _load_embedding_cache() -> dict[str, np.ndarray]:
    if not CACHE_PATH.exists():
        return {}
    with np.load(CACHE_PATH, allow_pickle=False) as stored:
        phrases = stored["phrases"]
        vectors = stored["vectors"].astype(np.float32)
    return {str(p): vectors[i] for i, p in enumerate(phrases)}


def _save_embedding_cache(cache: dict[str, np.ndarray]) -> None:
    CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    phrases = sorted(cache)
    vectors = np.vstack([cache[p] for p in phrases]).astype(np.float16)
    np.savez_compressed(CACHE_PATH, phrases=np.array(phrases), vectors=vectors)


def _load_model():
    """Load the embedding model, preferring the HuggingFace cache.

    Online, every load revalidates the files against the hub, which stalls for
    minutes behind a blocked proxy even when the weights are already local. So
    when the model is cached we switch HuggingFace to offline first. Both the
    environment variable and the already-imported constant are set, because
    huggingface_hub reads the environment at import time and transformers keeps
    its own copy of the flag.
    """
    import huggingface_hub.constants as hub_constants
    from huggingface_hub import try_to_load_from_cache

    cached = try_to_load_from_cache(
        EMBED_MODEL, "config.json", revision=EMBED_MODEL_REVISION
    )
    if isinstance(cached, str):
        os.environ["HF_HUB_OFFLINE"] = "1"
        hub_constants.HF_HUB_OFFLINE = True

    from transformers import AutoModel

    return AutoModel.from_pretrained(
        EMBED_MODEL,
        revision=EMBED_MODEL_REVISION,
        code_revision=EMBED_CODE_REVISION,
        trust_remote_code=True,
    )


def _encode(phrases: list[str], verbose: bool) -> np.ndarray:
    import torch

    if verbose:
        print(
            f"  Embedding {len(phrases):,} new phrases with {EMBED_MODEL} (first run is slow)..."
        )

    model = _load_model()
    device = "mps" if torch.backends.mps.is_available() else "cpu"
    model = model.to(device)
    model.eval()

    batches = []
    for start in range(0, len(phrases), EMBED_BATCH):
        with torch.no_grad():
            vectors = model.encode(
                phrases[start : start + EMBED_BATCH],
                task="text-matching",
                truncate_dim=EMBED_DIM,
            )
        batches.append(np.asarray(vectors, dtype=np.float32))
    return np.vstack(batches)


def embed_phrases(
    phrases: list[str], verbose: bool = True
) -> dict[str, np.ndarray] | None:
    """Return unit-length vectors per phrase, or None if embedding is unavailable."""
    cache = _load_embedding_cache()
    missing = [p for p in phrases if p not in cache]

    if missing:
        try:
            vectors = _encode(missing, verbose)
        except Exception as exc:  # noqa: BLE001 - any failure degrades to lexical merging
            if verbose:
                print(
                    f"  WARNING: embeddings unavailable ({type(exc).__name__}: {exc})."
                )
            return None
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        vectors = vectors / np.clip(norms, 1e-9, None)
        # Match the precision the cache stores, so a fresh run and a cached run
        # cannot land on opposite sides of a similarity threshold.
        vectors = vectors.astype(np.float16).astype(np.float32)
        cache.update({p: vectors[i] for i, p in enumerate(missing)})
        _save_embedding_cache(cache)

    return {p: cache[p] for p in phrases}


def _resolve_language(phrase: str, detector, phrase_languages) -> str:
    """Decide which language a phrase is written in: 'fr', 'en', or '?'.

    Read from the phrase itself. When the phrase is too short or too
    ambiguous to call outright, the language of the postings it appeared in
    breaks the tie - but only when those postings agree almost unanimously
    AND they agree with the way the phrase leans. Postings on their own are
    not enough: "group animation" and "human resources" are English phrases
    that appear almost only in French postings, and taking the posting's word
    for it files them as French.
    """
    language, margin = detector.lean(phrase)
    if margin >= LANGUAGE_MARGIN:
        return language

    # A weak lean toward English becomes a decision when the phrase has
    # several words and not one of them is French grammar. "Group animation"
    # is awkward English rather than French, however French the postings
    # around it were.
    tokens = _TOKEN.findall(phrase.lower())
    if (
        language == "en"
        and len(tokens) > 1
        and not set(tokens) & _FRENCH_FUNCTION_WORDS
    ):
        return "en"

    counts = phrase_languages.get(phrase)
    if not counts:
        return "?"
    official = {lang: n for lang, n in counts.items() if lang in ("en", "fr")}
    total = sum(official.values())
    if not total:
        return "?"
    dominant, top = max(official.items(), key=lambda kv: kv[1])
    if top / total >= 0.9 and dominant == language:
        return dominant
    return "?"


def _similar_pairs(phrases: list[str], vectors: np.ndarray, threshold: float):
    """Yield (i, j, similarity) for phrase pairs above the threshold."""
    block = 512
    for start in range(0, len(phrases), block):
        stop = min(start + block, len(phrases))
        sims = vectors[start:stop] @ vectors.T
        rows, cols = np.where(sims >= threshold)
        for row, col in zip(rows, cols, strict=False):
            i = start + int(row)
            j = int(col)
            if i < j:
                yield i, j, float(sims[row, col])


class SkillCanonicalizer:
    """Maps every raw phrase to the canonical label of its synonym group."""

    def __init__(
        self,
        mapping: dict[str, str],
        counts: Counter,
        phrase_languages: dict[str, Counter],
        detector: "PhraseLanguageDetector | None" = None,
        approved_crosslang: list | None = None,
        rejected_crosslang: list | None = None,
        pending_crosslang: list | None = None,
    ):
        self._mapping = mapping
        self._counts = counts
        self._phrase_languages = phrase_languages
        self._detector = detector or PhraseLanguageDetector()
        self.approved_crosslang = approved_crosslang or []
        self.rejected_crosslang = rejected_crosslang or []
        self.pending_crosslang = pending_crosslang or []
        self._aliases: dict[str, list[str]] = defaultdict(list)
        for phrase, canonical in mapping.items():
            if phrase != canonical:
                self._aliases[canonical].append(phrase)
        for canonical in self._aliases:
            self._aliases[canonical].sort(key=lambda p: (-counts[p], p))

        # Which official languages a skill was written in, taken from the
        # language of the postings it appeared in. Postings tagged "bilingual"
        # are left out, since they cannot tell us which language a given
        # phrase came from.
        self._languages: dict[str, set[str]] = defaultdict(set)
        for phrase, canonical in mapping.items():
            language = self.phrase_language(phrase)
            if language in ("en", "fr"):
                self._languages[canonical].add(language)

    def languages(self, canonical: str) -> set[str]:
        """Posting languages this skill was written in. Never inferred."""
        return self._languages.get(canonical, set())

    def language_tag(self, canonical: str) -> str:
        """Short marker for the report: EN, FR, EN+FR, or '?' when unknown."""
        seen = self.languages(canonical)
        if seen == {"en", "fr"}:
            return "EN+FR"
        if seen == {"en"}:
            return "EN"
        if seen == {"fr"}:
            return "FR"
        return "?"

    def phrase_language(self, phrase: str) -> str:
        """The language a phrase is written in: 'fr', 'en', or '?'."""
        return _resolve_language(phrase, self._detector, self._phrase_languages)

    def crossed_languages(self, canonical: str) -> bool:
        """True when this skill groups wordings from both languages."""
        return self.languages(canonical) == {"en", "fr"}

    def canonical(self, phrase: str) -> str:
        normalized = normalize_phrase(phrase)
        return self._mapping.get(normalized, normalized)

    def aliases(self, canonical: str) -> list[str]:
        return self._aliases.get(canonical, [])

    def written(self, phrase: str) -> bool:
        """True when employers wrote this wording; a hand-picked skill name
        (skill_synonym_overrides.json "name") may not be one of theirs."""
        return normalize_phrase(phrase) in self._mapping

    def apply(self, raw_skills) -> list[str]:
        """Canonicalize one job's skill list, dropping duplicates created by the merge."""
        if not isinstance(raw_skills, (list, tuple)):
            return []
        canonical = {
            self.canonical(skill)
            for skill in raw_skills
            if skill and str(skill).strip()
        }
        return sorted(c for c in canonical if c)

    @property
    def phrases(self) -> list[str]:
        """Every distinct raw phrase seen, before merging."""
        return sorted(self._mapping)

    @property
    def groups_with_aliases(self) -> int:
        return len(self._aliases)

    @property
    def phrases_merged(self) -> int:
        return sum(len(a) for a in self._aliases.values())


def build_canonicalizer(
    skill_lists, languages=None, detector=None, verbose: bool = True
) -> SkillCanonicalizer:
    """Build the phrase -> canonical skill map from every job's raw skills.

    `skill_lists` is any iterable of per-job raw skill lists. `languages` is an
    optional parallel iterable of posting languages, kept as weak evidence for
    phrases the `detector` cannot read on their own.
    """
    counts: Counter = Counter()
    phrase_languages: dict[str, Counter] = defaultdict(Counter)

    language_iter = iter(languages) if languages is not None else None
    for raw_skills in skill_lists:
        language = next(language_iter, None) if language_iter is not None else None
        if not isinstance(raw_skills, (list, tuple)):
            continue
        seen = {normalize_phrase(s) for s in raw_skills if s and str(s).strip()}
        seen = {p for p in seen if p}
        counts.update(seen)
        if language:
            for phrase in seen:
                phrase_languages[phrase][language] += 1

    phrases = sorted(counts)
    index = {phrase: i for i, phrase in enumerate(phrases)}
    merges, splits, names = _load_overrides(OVERRIDES_PATH)

    vectors_by_phrase = embed_phrases(phrases, verbose=verbose) if phrases else {}
    vectors = None
    if vectors_by_phrase:
        vectors = np.vstack([vectors_by_phrase[p] for p in phrases])
    elif verbose:
        print("  Falling back to lexical merging only (no cross-language merges).")

    by_core: dict[str, list[str]] = defaultdict(list)
    for phrase in phrases:
        by_core[core_key(phrase)].append(phrase)

    def resolve(extra_merges) -> dict[str, str]:
        """Run the whole merge pipeline and return phrase -> canonical skill."""
        union = _UnionFind(len(phrases))
        trusted: set[frozenset[str]] = set()
        # Hand merges are kept whole; a link that would join two phrases
        # ruled apart is refused.
        hand = _TrustedGroups(phrases, splits)

        def link(a: str, b: str, trust: bool, whole: bool = False) -> None:
            if a == b or a not in index or b not in index:
                return
            if frozenset({a, b}) in splits:
                return
            if whole and not hand.join(index[a], index[b]):
                return
            union.union(index[a], index[b])
            if trust:
                trusted.add(frozenset({a, b}))

        for group in by_core.values():
            for other in group[1:]:
                link(group[0], other, trust=True)

        for group in merges:
            present = [p for p in group if p in index]
            for other in present[1:]:
                link(present[0], other, trust=True, whole=True)

        for group in extra_merges:
            present = [p for p in group if p in index]
            for other in present[1:]:
                link(present[0], other, trust=True)

        if vectors is not None:
            for i, j, _ in _similar_pairs(phrases, vectors, LINK_THRESHOLD):
                link(phrases[i], phrases[j], trust=False)

        components: dict[int, dict[int, list[str]]] = defaultdict(dict)
        for phrase in phrases:
            i = index[phrase]
            components[union.find(i)].setdefault(hand.root(i), []).append(phrase)

        resolved: dict[str, str] = {}
        for blocks in components.values():
            for canonical, group in _split_by_leader(
                list(blocks.values()), counts, index, vectors, trusted, hand
            ):
                for phrase in group:
                    resolved[phrase] = canonical
        return resolved

    # Candidates are judged against the skills the pipeline actually produces,
    # so a pair that already ends up merged is never put up for review. That
    # needs a first pass before the approved merges can be applied.
    pending_crosslang: list[dict] = []
    rejected_crosslang: list[dict] = []
    approved_crosslang: list[tuple[str, str]] = []
    mapping = resolve([])

    # Saved verdicts apply on every run. Embeddings are needed only to find new
    # pairs and refresh their similarity; without them the file is just read.
    proposals = None
    if vectors is not None:
        detector = detector or PhraseLanguageDetector()
        phrase_language = {
            p: _resolve_language(p, detector, phrase_languages) for p in phrases
        }
        proposals = _crosslang_candidates(
            phrases,
            vectors,
            phrase_language,
            counts,
            same_group=lambda a, b: mapping[a] == mapping[b],
        )
    approved_crosslang, rejected_crosslang, pending_crosslang = _review_crosslang(
        proposals
    )
    # A pair somebody ruled out must not come back through any other route.
    splits.update(
        frozenset({normalize_phrase(e["en"]), normalize_phrase(e["fr"])})
        for e in rejected_crosslang
    )
    if approved_crosslang or rejected_crosslang:
        mapping = resolve(approved_crosslang)

    if verbose:
        print(
            f"  Cross-language review: {len(approved_crosslang)} approved merges applied, "
            f"{len(pending_crosslang)} pairs awaiting a decision in {CROSSLANG_PATH.name}."
        )

    mapping = _apply_names(mapping, names)

    return SkillCanonicalizer(
        mapping,
        counts,
        phrase_languages,
        detector,
        approved_crosslang,
        rejected_crosslang,
        pending_crosslang,
    )


def _split_by_leader(blocks, counts, index, vectors, trusted, hand):
    """Rebuild a component around its most frequent members.

    Everything keeps its link to the leader it was attached to, so a phrase that
    only reached the component through a chain of weak similarities ends up in
    its own group instead of widening an unrelated skill. A block is a hand
    merge, kept whole: it joins if any of its wordings would. Nothing joins a
    group holding a wording it was ruled apart from.
    """
    def top(block):
        return min(block, key=lambda p: (-counts[p], p))

    def attached(leader, phrase):
        if frozenset({leader, phrase}) in trusted:
            return True
        return vectors is not None and _cosine(vectors, index, leader, phrase) >= MEMBER_THRESHOLD

    remaining = sorted(blocks, key=lambda b: (-counts[top(b)], top(b)))
    while remaining:
        leader = top(remaining[0])
        group = list(remaining[0])
        members = set(group)
        leftover = []
        for block in remaining[1:]:
            if any(attached(leader, p) for p in block) and not hand.clash(members, set(block)):
                group.extend(block)
                members.update(block)
            else:
                leftover.append(block)
        yield leader, group
        remaining = leftover


def _cosine(vectors, index, a: str, b: str) -> float:
    return float(vectors[index[a]] @ vectors[index[b]])
