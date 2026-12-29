#!/usr/bin/env python3
"""Regenerate shared/taxonomy/sectors.json from the MASTER crosswalk workbook.

Usage:
  # openpyxl is in wev-scraper/requirements-dev.txt
  pip install openpyxl
  python3 scripts/import_sector_taxonomy_from_xlsx.py \
    ["path/to/SSE sector taxonomy MASTER.xlsx"]
"""

from __future__ import annotations

import datetime
import json
import re
import sys
import unicodedata
from pathlib import Path
from typing import Any

from openpyxl import load_workbook  # pyright: ignore[reportMissingModuleSource]

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_XLSX = ROOT / "shared" / "taxonomy" / "SSE sector taxonomy MASTER.xlsx"
OUT_JSON = ROOT / "shared" / "taxonomy" / "sectors.json"

CATEGORY_IDS = {
    "SSE_SEC_01": "social-health-care-services",
    "SSE_SEC_02": "education-knowledge",
    "SSE_SEC_03": "employment-workforce-integration",
    "SSE_SEC_04": "housing-collective-real-estate",
    "SSE_SEC_05": "arts-culture-media",
    "SSE_SEC_06": "recreation-tourism-hospitality",
    "SSE_SEC_07": "agriculture-food-systems",
    "SSE_SEC_08": "environment-circular-economy",
    "SSE_SEC_09": "financial-insurance-services",
    "SSE_SEC_10": "retail-consumer-goods",
    "SSE_SEC_11": "production-construction-transportation",
    "SSE_SEC_12": "technology-digital-infrastructure",
    "SSE_SEC_13": "business-professional-services",
    "SSE_SEC_14": "advocacy-rights-representation",
    "SSE_SEC_15": "community-development-philanthropy-volunteering",
    "SSE_SEC_16": "international-cooperation-development",
    "SSE_SEC_17": "other-nec",
    "SSE_FAC_18": "facet-role-function",
    "SSE_FAC_19": "facet-population-cause-geography",
    "SSE_FAC_20": "facet-employer-type",
}

# 1:1 French counterparts for the canonical English inclusions from Column 5 of the MASTER sheet
INCLUSIONS_FR: dict[str, list[str]] = {
    "SSE_SEC_01": [
        "Cliniques de santé",
        "soutien à domicile (EÉSAD)",
        "santé mentale",
        "soutien aux personnes handicapées",
        "soins aux aînés",
        "rétablissement des dépendances",
        "accueil des personnes réfugiées et immigrantes",
        "centres de jour",
        # Shelters are care, not housing (RULE_07): ISIC Rev. 4 puts temporary
        # homeless shelters in Section Q, class 8790 (not Section I lodging or
        # Section L real estate); NAICS Canada 2022 puts them in 624220
        # Community housing services, under sector 62 Health care and social
        # assistance.
        "refuges d'urgence et pour personnes en situation d'itinérance",
        "maisons d'hébergement pour femmes et pour jeunes",
    ],
    "SSE_SEC_02": [
        "Coopératives étudiantes",
        "CPE (Centres de la petite enfance)",
        "alphabétisation des adultes",
        "éducation populaire",
        "centres de recherche sociale",
        "ateliers communautaires",
    ],
    "SSE_SEC_03": [
        "Entreprises d'insertion (WISEs)",
        "entreprises adaptées",
        "programmes d'employabilité",
        "coopératives de transition professionnelle",
    ],
    "SSE_SEC_04": [
        "Coopératives d'habitation",
        "logements sociaux",
        "fiducies foncières communautaires (CLT)",
        "communautés intentionnelles",
    ],
    "SSE_SEC_05": [
        "Coopératives d'artistes",
        "radios et télévisions communautaires",
        "édition indépendante",
        "troupes de théâtre",
        "sites patrimoniaux",
        "bibliothèques publiques",
        "collectifs de production médiatique",
    ],
    "SSE_SEC_06": [
        "Centres récréatifs communautaires",
        "camps de vacances",
        "coopératives d'écotourisme",
        "cafés et bistrots autogérés",
        "microbrasseries solidaires",
    ],
    "SSE_SEC_07": [
        "Coopératives agricoles",
        "pôles alimentaires",
        "jardins communautaires",
        "cuisines collectives",
        "banques alimentaires",
        "coopératives forestières",
        "pêcheries durables",
    ],
    "SSE_SEC_08": [
        "Coopératives d'énergie renouvelable",
        "écocentres",
        "réemploi et recyclage",
        "outilthèques",
        "conservation de la faune",
        "action climatique",
    ],
    "SSE_SEC_09": [
        "Caisses populaires et coopératives financières",
        "mutuelles d'assurance",
        "fonds d'investissement solidaire",
        "banques de temps",
        "institutions financières de développement communautaire",
    ],
    "SSE_SEC_10": [
        "Coopératives de consommateurs",
        "épiceries coopératives",
        "boutiques équitables",
        "friperies",
        "clubs d'achat",
    ],
    "SSE_SEC_11": [
        "Manufactures ouvrières",
        "coopératives d'écoconstruction",
        "collectifs de coursiers à vélo",
        "transport communautaire",
    ],
    "SSE_SEC_12": [
        "Coopératives de plateformes",
        "fondations de logiciels libres",
        "fournisseurs d'accès Internet communautaires",
        "hébergement web éthique",
    ],
    "SSE_SEC_13": [
        "Cabinets de conseil coopératif",
        "services administratifs partagés",
        "coopératives d'entretien ménager",
        "collectifs d'aide juridique",
    ],
    "SSE_SEC_14": [
        "Organisations de défense des droits",
        "syndicats",
        "coalitions de mouvements sociaux",
        "fonds de défense juridique",
        "associations de locataires",
    ],
    "SSE_SEC_15": [
        "Sociétés d'aide au développement des collectivités",
        "pôles d'économie sociale",
        "fondations communautaires",
        "centres d'action bénévole",
        "centres de quartier",
    ],
    "SSE_SEC_16": [
        "Aide non gouvernementale internationale",
        "réseaux de commerce équitable transfrontaliers",
        "projets de solidarité internationale",
    ],
    "SSE_SEC_17": [
        "Coopératives funéraires",
        "ministères sociaux confessionnels",
        "refuges pour animaux",
        "coopératives de premiers répondants d'urgence",
    ],
}


def cell_value(ws: Any, row: int, col: int) -> Any:
    return ws.cell(row, col).value


def cell_str(ws: Any, row: int, col: int) -> str:
    value = cell_value(ws, row, col)
    if value is None:
        return ""
    return str(value)


def cell_float(ws: Any, row: int, col: int) -> float | None:
    value = cell_value(ws, row, col)
    if value is None:
        return None
    return float(value)


def source_key(header: str) -> str:
    h = re.sub(r"\s*\((SSE Core|Reference|Scraped.*?|Candidate)\)\s*$", "", header)
    replacements = {
        "Chantier de l'économie sociale": "chantier",
        "CMC / Canada Coops": "cmc",
        "Buy Social Canada": "buy_social_canada",
        "ILO / ISIC": "ilo_isic",
        "UNTFSSE / Social Economy Europe": "untfsse",
        "New Economy Coalition": "nec",
        "CSMO-ESAC Quebec survey": "csmo_esac",
        "Statistics Québec groups": "stats_quebec_groups",
        "Statistique Quebec": "statistique_quebec",
        "SolidarityEconomy.us": "solidarity_economy_us",
        "Toronto the Better": "toronto_the_better",
        "Charity Village": "charityvillage",
        "Work In Culture": "workinculture",
        "WorkInNonProfits": "workinnonprofits",
        "Ma Communauté": "macommunaute",
        "Eco Canada": "ecocanada",
        "Emplois Sociaux": "emplois_sociaux",
        "Reach Hire": "reach_hire",
        "Work Cabin": "work_cabin",
        "Climate Designers": "climate_designers",
        "Espace OBNL": "espace_obnl",
        "Imagine Canada": "imagine_canada",
        "SolidarityNYC": "solidarity_nyc",
        "CQCM": "cqcm",
        "CCEDNet": "ccednet",
        "RIPESS": "ripess",
        "ICA": "ica",
        "SEUK": "seuk",
        "USFWC": "usfwc",
        "Idealist": "idealist",
        "EcoWorks": "ecoworks",
        "GoodWork": "goodwork",
        "Centraide": "centraide",
        "CSI": "csi",
        "COCo": "coco",
        "CWCF": "cwcf",
        "ECVO": "ecvo",
        "ConnectJobs": "connectjobs",
        "Engagés": "engages",
        "ImpactPool": "impactpool",
        "Bmeaningful": "bmeaningful",
        "Environemplois": "environemplois",
        "Devex": "devex",
        "FoodWork": "foodwork",
        # Sources added with the 61-source workbook (verbatim native labels).
        "Canada Co-operative Business Association": "cmc",
        "Statistique Quebec groups": "stats_quebec_groups",
        "Cooperative Economics Alliance": "ceanyc",
        "UNTFSSE": "untfsse",
        "Social Economy Europe": "social_economy_europe",
        "Institut de la statistique du Québec": "isq",
        "SocioEco.org": "socioeco",
        "CEIQ": "ceiq",
        "CÉSIM": "cesim",
        "GSEF": "gsef",
        "ILO": "ilo",
        "UN ICNPO": "icnpo",
        "ISIC Rev. 4": "isic",
        "CRISES": "crises",
        "ISED": "ised",
        "Statistics Canada": "statcan_nonprofits",
        "OECD": "oecd",
        "European Commission": "eu_social_economy_gateway",
        "TIESS": "tiess",
        "RQ-ACA": "rq_aca",
        "TRPOCB": "trpocb",
        "CRA (Canada Revenue Agency)": "cra_t3010",
        "GIIN": "giin_iris",
        "Edmonton Chamber of Voluntary Organizations": "ecvo",
    }
    name = h.strip()
    if name in replacements:
        return replacements[name]
    # Longest prefix first, so "ILO / ISIC" is not read as "ILO".
    for old in sorted(replacements, key=len, reverse=True):
        if name.startswith(old):
            return replacements[old]
    text = unicodedata.normalize("NFKD", h)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")


# The note under the SSSOM table ("SSSOM v0.9 namespace note: sse_tax: expands to …").
SSSOM_FOOTER_RE = re.compile(r"^SSSOM\b.*\bnote\b", re.I)


def split_list(text: str) -> list[str]:
    """Split a scope-note list on commas and semicolons outside brackets,
    so "shelters (SSE_SEC_01, RULE_07)" stays one item."""
    parts: list[str] = []
    depth = 0
    current = ""
    for ch in text:
        if ch in "([":
            depth += 1
        elif ch in ")]" and depth:
            depth -= 1
        if ch in ",;" and not depth:
            parts.append(current)
            current = ""
        else:
            current += ch
    parts.append(current)
    return [part.strip(" .") for part in parts if part.strip(" .")]


def parse_scope(scope: str) -> tuple[list[str], list[str], str | None]:
    inclusions: list[str] = []
    exclusions: list[str] = []
    usage: str | None = None
    if not scope:
        return inclusions, exclusions, usage
    match = re.search(r"Inclusions:\s*(.+?)(?:\.\s*Exclusions:|$)", scope, re.I | re.S)
    if match:
        inclusions = split_list(match.group(1))
    match = re.search(r"Exclusions:\s*(.+)$", scope, re.I | re.S)
    if match:
        exclusions = split_list(match.group(1))
    match = re.search(r"Usage:\s*(.+)$", scope, re.I | re.S)
    if match:
        usage = match.group(1).strip()
    return inclusions, exclusions, usage


def parse_definition_examples(definition: str) -> list[str]:
    """Pull documented e.g. facet values (Accounting, Youth, Non-Profit, …)."""
    match = re.search(r"\be\.g\.,?\s*(.+?)\)", definition, re.I | re.S)
    if not match:
        return []
    return [
        part.strip(" .")
        for part in re.split(r",|;", match.group(1))
        if part.strip(" .") and len(part.strip(" .")) < 80
    ]


def validate_category_ids(seen_codes: list[str]) -> None:
    """Require every MASTER CATEGORY_IDS code exactly once before writing JSON."""
    counts: dict[str, int] = {}
    for code in seen_codes:
        counts[code] = counts.get(code, 0) + 1

    expected = set(CATEGORY_IDS)
    observed = set(counts)
    missing = sorted(expected - observed)
    unexpected = sorted(observed - expected)
    duplicates = sorted(code for code, n in counts.items() if n > 1)

    problems: list[str] = []
    if missing:
        problems.append(f"missing: {', '.join(missing)}")
    if unexpected:
        problems.append(f"unexpected: {', '.join(unexpected)}")
    if duplicates:
        problems.append(f"duplicate: {', '.join(duplicates)}")
    if problems:
        raise SystemExit(
            "CATEGORY_IDS validation failed — refusing to write sectors.json ("
            + "; ".join(problems)
            + ")"
        )


def validate_source_keys(sources: list[dict[str, Any]]) -> None:
    """Reject empty or duplicate source_key values before importing category rows."""
    seen: dict[str, int] = {}
    for src in sources:
        key = str(src.get("key") or "").strip()
        col = int(src["column"])
        if not key:
            raise SystemExit(
                f"source_key validation failed — empty key at column {col}; "
                "refusing to write sectors.json"
            )
        if key in seen:
            raise SystemExit(
                f"source_key validation failed — duplicate key {key!r} at columns "
                f"{seen[key]} and {col}; refusing to write sectors.json"
            )
        seen[key] = col
        src["key"] = key


# ── Workbook layout ────────────────────────────────────────────────────────
# Sheets and columns are found by name, not position: the workbook has been
# reorganized (numbered sheet names, extra metadata columns, source tiers).

SOURCE_TIERS = {"tier 1": "sse_core", "tier 2": "reference", "tier 3": "scraped", "tier 4": "candidate"}
_SOURCE_SUFFIX = r"\s*\((SSE Core|Reference|Scraped.*?|Candidate)\)\s*$"


def find_sheet(workbook: Any, name: str) -> Any:
    """The sheet called *name*, with or without a number prefix ("4-Logic & Decision Rules")."""
    for ws in workbook.worksheets:
        if re.sub(r"^\d+\s*-\s*", "", ws.title).strip().lower() == name.lower():
            return ws
    raise SystemExit(f"Workbook has no sheet named {name!r} (found: {', '.join(workbook.sheetnames)})")


def find_header_row(ws: Any, first_header: str, max_row: int = 10) -> int:
    for row in range(1, max_row + 1):
        if cell_str(ws, row, 1).strip().lower() == first_header.lower():
            return row
    raise SystemExit(f"Sheet {ws.title!r}: no header row starting with {first_header!r}")


def header_map(ws: Any, row: int) -> dict[int, str]:
    """{column: header} for the non-empty cells of *row*."""
    out: dict[int, str] = {}
    for col in range(1, ws.max_column + 1):
        text = " ".join(cell_str(ws, row, col).split())
        text = re.sub(r"^\d+\s*\|\s*", "", text)  # "16 | CQCM (SSE Core)"
        if text:
            out[col] = text
    return out


def find_optional_column(headers: dict[int, str], *needles: str) -> int | None:
    """First column whose header contains one of *needles* (case-insensitive)."""
    for needle in needles:
        for col, header in headers.items():
            if needle.lower() in header.lower():
                return col
    return None


def find_column(headers: dict[int, str], *needles: str) -> int:
    col = find_optional_column(headers, *needles)
    if col is None:
        raise SystemExit(f"Missing column: none of {needles} in {list(headers.values())}")
    return col


def source_kinds(ws: Any, header_row: int, headers: dict[int, str], first: int) -> dict[int, str]:
    """Kind of each source column: from the tier band above the headers when
    the sheet has one ("Tier 2 — Reference …"), else from the header suffix."""
    tiers: list[tuple[int, str]] = []
    if header_row > 1:
        for col, text in header_map(ws, header_row - 1).items():
            tier = next((k for t, k in SOURCE_TIERS.items() if text.lower().startswith(t)), None)
            if tier:
                tiers.append((col, tier))
    kinds: dict[int, str] = {}
    for col, header in headers.items():
        if col < first:
            continue
        band = [kind for start, kind in tiers if start <= col]
        if band:
            kinds[col] = band[-1]
        elif "(Reference)" in header:
            kinds[col] = "reference"
        elif "(Scraped" in header:
            kinds[col] = "scraped"
        elif "(Candidate)" in header:
            kinds[col] = "candidate"
        else:
            kinds[col] = "sse_core"
    return kinds


def workbook_version(ws: Any, header_row: int, default: str = "2.5") -> str:
    for row in range(1, header_row):
        match = re.search(r"\bv(\d+(?:\.\d+)+)\b", cell_str(ws, row, 1))
        if match:
            return match.group(1)
    return default


def write_sectors_json(payload: dict[str, Any]) -> None:
    """Atomically replace sectors.json after a successful temp write."""
    import os
    import stat
    import tempfile

    OUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    # The temp file is created readable by its owner only; give it the old
    # file's permissions (or the usual 0644 for a new file) before it replaces it.
    try:
        mode = stat.S_IMODE(OUT_JSON.stat().st_mode)
    except FileNotFoundError:
        mode = 0o644
    tmp_fd, tmp_path_str = tempfile.mkstemp(
        suffix=".tmp",
        prefix=f".{OUT_JSON.name}.",
        dir=OUT_JSON.parent,
        text=True,
    )
    tmp_path = Path(tmp_path_str)
    try:
        with os.fdopen(tmp_fd, 'w', encoding='utf-8') as f:
            f.write(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
        tmp_path.chmod(mode)
        tmp_path.replace(OUT_JSON)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def main() -> int:
    xlsx = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_XLSX
    workbook = load_workbook(xlsx, data_only=True)
    worksheet = find_sheet(workbook, "Final Crosswalk (Full)")
    header_row = find_header_row(worksheet, "Category ID")
    headers = header_map(worksheet, header_row)
    col_label_en = find_column(headers, "Unified Sector Term (EN)")
    col_label_fr = find_column(headers, "Libellé Privilégié (FR)")
    col_definition = find_column(headers, "skos:definition")
    col_scope = find_column(headers, "skos:scopeNote")
    col_predicate = find_column(headers, "SKOS Mapping Predicate", "SKOS Predicate")
    col_match_type = find_column(headers, "SSSOM Match Type")
    col_confidence = find_column(headers, "SSSOM Confidence")
    col_compound = find_column(headers, "Compound Mapping Rule")
    # Source taxonomies are every column after the "Notes" column.
    first_source = find_column(headers, "Notes") + 1
    kinds = source_kinds(worksheet, header_row, headers, first_source)
    sources: list[dict[str, Any]] = []
    for col, header in sorted(headers.items()):
        if col < first_source:
            continue
        sources.append(
            {
                "key": source_key(header),
                "label": re.sub(_SOURCE_SUFFIX, "", header).strip(),
                "kind": kinds[col],
                "column": col,
            }
        )

    validate_source_keys(sources)

    seen_category_codes: list[str] = []
    sectors: list[dict[str, Any]] = []
    facets: list[dict[str, Any]] = []
    for row in range(header_row + 1, worksheet.max_row + 1):
        cat_id = cell_str(worksheet, row, 1).strip()
        if not re.match(r"^SSE_(SEC|FAC)_\d+$", cat_id):
            continue
        seen_category_codes.append(cat_id)
        label_en = cell_str(worksheet, row, col_label_en)
        label_fr = cell_str(worksheet, row, col_label_fr)
        definition = cell_str(worksheet, row, col_definition)
        scope = cell_str(worksheet, row, col_scope)
        inclusions, exclusions, usage = parse_scope(scope)
        kind = "facet" if cat_id.startswith("SSE_FAC_") else "sector"
        if cat_id not in CATEGORY_IDS:
            # Collected for validate_category_ids; skip building an entry.
            continue
        entry_id = CATEGORY_IDS[cat_id]
        term_crosswalk: dict[str, str] = {}
        for src in sources:
            raw = cell_str(worksheet, row, int(src["column"]))
            if not raw:
                continue
            term_crosswalk[str(src["key"])] = raw
        # Preferred labels only as global aliases. Source-board terms stay in
        # term_crosswalk so reverse-lookup keeps source ownership (e.g. CMC).
        # Facet definitions document searchable example values (Accounting,
        # Youth, Non-Profit); keep those as global aliases beside umbrella labels.
        example_terms = parse_definition_examples(definition) if kind == "facet" else []
        all_aliases = {label_en, label_fr, *example_terms}
        signals_en: list[str] = []
        for inclusion in inclusions:
            piece = re.split(r"[/(]", inclusion)[0].strip()
            if piece and len(piece) < 80:
                signals_en.append(piece)
        if kind == "facet" and example_terms:
            signals_en = list(dict.fromkeys([*example_terms, *signals_en]))
        # MASTER sheet supplies English unified definition/scope only; leave FR
        # definition/boundary/example empty rather than copying English text.
        # The workbook's own wording: re-joining the split list would turn
        # "emergency, homeless, women's and youth shelters" into separate items.
        exclusions_text = re.search(r"Exclusions:\s*(.+?)\s*$", scope, re.I | re.S)
        boundary_en = (
            f"Exclusions: {exclusions_text.group(1).rstrip('.')}."
            if exclusions and exclusions_text
            else (usage or "")
        )
        inclusions_fr = INCLUSIONS_FR.get(cat_id, [])
        entry: dict[str, Any] = {
            "id": entry_id,
            "category_id": cat_id,
            "kind": kind,
            "label_en": label_en,
            "label_fr": label_fr,
            "definition_en": definition,
            "definition_fr": "",
            "scope_note_en": scope,
            "inclusions": inclusions,
            "inclusions_fr": inclusions_fr,
            "exclusions": exclusions,
            "signals_en": signals_en[:12],
            "signals_fr": inclusions_fr[:12],
            "example_en": (
                f"Example: {'; '.join(inclusions[:3])}."
                if inclusions
                else (f"Example: {'; '.join(example_terms[:3])}." if example_terms else "")
            ),
            "example_fr": (
                f"Exemple : {'; '.join(inclusions_fr[:3])}."
                if inclusions_fr
                else ""
            ),
            "boundary_note_en": boundary_en,
            "boundary_note_fr": "",
            "skos": {
                "mapping_predicate": cell_str(worksheet, row, col_predicate) or None,
                "sssom_match_type": cell_str(worksheet, row, col_match_type) or None,
                "sssom_confidence": cell_float(worksheet, row, col_confidence),
                "compound_mapping_rule": cell_str(worksheet, row, col_compound) or None,
            },
            "aliases": sorted(
                (a for a in all_aliases if a),
                key=lambda s: (len(s), s.lower()),
            ),
            "term_crosswalk": term_crosswalk,
        }
        if kind == "facet":
            entry["usage"] = usage
            facets.append(entry)
        else:
            sectors.append(entry)

    validate_category_ids(seen_category_codes)

    # Sort sectors by category_id for stable output order
    sectors.sort(key=lambda s: s["category_id"])

    rules_ws = find_sheet(workbook, "Logic & Decision Rules")
    rules_header_row = find_header_row(rules_ws, "Rule ID")
    rule_headers = header_map(rules_ws, rules_header_row)
    col_target = find_column(rule_headers, "Target")
    col_issue = find_column(rule_headers, "Issue")
    col_rule = find_column(rule_headers, "Decision Rule", "Formal decision rule")
    col_expression = find_optional_column(rule_headers, "mapping expression")
    col_reference = find_column(rule_headers, "Literature")
    decision_rules: list[dict[str, Any]] = []
    for row in range(rules_header_row + 1, rules_ws.max_row + 1):
        rule_id = cell_str(rules_ws, row, 1).strip()
        if not re.match(r"^RULE_\d+$", rule_id):
            continue
        rule = {
            "id": rule_id,
            "target": cell_str(rules_ws, row, col_target),
            "issue": cell_str(rules_ws, row, col_issue),
            "rule": cell_str(rules_ws, row, col_rule),
            "reference": cell_str(rules_ws, row, col_reference),
        }
        if col_expression:
            rule["expression"] = cell_str(rules_ws, row, col_expression)
        decision_rules.append(rule)

    sssom_ws = find_sheet(workbook, "SSSOM Mapping Set (Export)")
    sssom_header_row = find_header_row(sssom_ws, "subject_id")
    sssom_columns = sorted(header_map(sssom_ws, sssom_header_row).items())
    sssom_headers = [h for _, h in sssom_columns]

    # Validate required SSSOM headers before processing mapping rows
    required_sssom_headers = [
        "subject_id",
        "subject_label",
        "predicate_id",
        "object_id",
        "object_label",
        "match_type",
        "confidence",
    ]
    missing_headers = [h for h in required_sssom_headers if h not in sssom_headers]
    if missing_headers:
        print(
            f"ERROR: SSSOM sheet missing required headers: {', '.join(missing_headers)}",
            file=sys.stderr,
        )
        print(f"Found headers: {sssom_headers}", file=sys.stderr)
        raise SystemExit(1)

    # Check for duplicate headers (e.g., two subject_id columns)
    seen_headers: dict[str, int] = {}
    for i, header in enumerate(sssom_headers, start=1):
        if header in seen_headers:
            print(
                f"ERROR: SSSOM sheet has duplicate header '{header}' at columns {seen_headers[header]} and {i}",
                file=sys.stderr,
            )
            raise SystemExit(1)
        seen_headers[header] = i

    sssom: list[dict[str, Any]] = []
    # Read SSSOM mappings until we hit a blank subject_id (dynamic boundary)
    row = sssom_header_row + 1
    while row <= sssom_header_row + 1000:  # Safety limit to prevent infinite loop
        record = {header: cell_value(sssom_ws, row, col) for col, header in sssom_columns}
        subject_id = str(record.get("subject_id") or "").strip()
        # The table ends at a blank row or at the namespace note under it.
        if not subject_id or SSSOM_FOOTER_RE.match(subject_id):
            break
        if not re.match(r"^sse_tax:\S+$", subject_id):
            # A mistyped id must not quietly end the table and drop the rows after it.
            print(f"ERROR: SSSOM row {row}: subject_id {subject_id!r} is not an sse_tax: id", file=sys.stderr)
            raise SystemExit(1)
        confidence = record.get("confidence")
        if confidence is not None:
            record["confidence"] = float(confidence)
        for key, value in record.items():
            # Excel turns typed dates (2026-12-14) into date cells.
            if isinstance(value, (datetime.date, datetime.datetime)):
                record[key] = value.date().isoformat() if isinstance(value, datetime.datetime) else value.isoformat()
        sssom.append(record)
        row += 1

    # Verify all expected subjects were read (17 sectors + 3 facets = 20)
    expected_subjects = set(CATEGORY_IDS.keys())
    found_subjects = {str(r.get("subject_id", "")).split(":")[-1] for r in sssom}
    missing_subjects = expected_subjects - found_subjects
    if missing_subjects:
        print(
            f"ERROR: SSSOM sheet missing mappings for: {', '.join(sorted(missing_subjects))}",
            file=sys.stderr,
        )
        print(f"Found {len(found_subjects)} mappings, expected {len(expected_subjects)}", file=sys.stderr)
        raise SystemExit(1)

    version = workbook_version(worksheet, header_row)
    out = {
        "version": version,
        "description": (
            f"Unified SSE Sector Taxonomy Crosswalk v{version} (FAIR & SKOS). "
            "17 industry sectors + 3 non-sector facets "
            "(role, population/cause, employer type). "
            "Imported from SSE sector taxonomy MASTER.xlsx."
        ),
        "source_workbook": "shared/taxonomy/SSE sector taxonomy MASTER.xlsx",
        "crosswalk_sources": {
            str(src["key"]): {"label": src["label"], "kind": src["kind"]} for src in sources
        },
        "legacy_id_map": {
            "care-health-social-services": "social-health-care-services",
            "arts-culture-information": "arts-culture-media",
            "manufacturing-production": "production-construction-transportation",
            "community-civic-infrastructure": "community-development-philanthropy-volunteering",
            "agriculture-food-systems": "agriculture-food-systems",
            "education-knowledge": "education-knowledge",
            "environment-circular-economy": "environment-circular-economy",
            "financial-insurance-services": "financial-insurance-services",
            "housing-collective-real-estate": "housing-collective-real-estate",
            "retail-consumer-goods": "retail-consumer-goods",
            "technology-digital-infrastructure": "technology-digital-infrastructure",
        },
        "decision_rules": decision_rules,
        "sssom_mappings": sssom,
        "sectors": sectors,
        "facets": facets,
    }
    write_sectors_json(out)
    print(f"Wrote {OUT_JSON} ({len(sectors)} sectors, {len(facets)} facets)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
