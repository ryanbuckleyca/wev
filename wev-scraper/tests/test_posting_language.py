"""The posting's own language (jobs.language) and what the job asks for (jobs.language_required)."""

from scripts.unified_post_processor import _build_update_data
from utils.posting_language import detect_posting_language, language_requirements

FRENCH = (
    "Nous recherchons une personne pour animer des ateliers dans notre organisme et pour "
    "soutenir les familles du quartier avec une approche communautaire.\n"
    "Exigences : maîtrise du français à l'oral et à l'écrit; anglais fonctionnel, un atout."
)
ENGLISH = (
    "We are looking for a coordinator to run our programs and to support the families in "
    "the neighbourhood with a community approach.\n"
    "Requirements: bilingual French/English is an asset."
)


def test_written_language_comes_from_the_text():
    assert detect_posting_language(FRENCH) == "fr"
    assert detect_posting_language(ENGLISH) == "en"
    assert detect_posting_language("Apply now") is None  # too little text to tell


def test_a_posting_written_in_both_languages_is_bilingual():
    english = " ".join([ENGLISH.split("\n")[0]] * 4)
    french = " ".join([FRENCH.split("\n")[0]] * 4)
    assert detect_posting_language(f"{english}\n{french}") == "bilingual"
    # One English line in a French posting does not make it bilingual.
    assert detect_posting_language(f"{french}\n{ENGLISH.split(chr(10))[0]}") == "fr"


def test_requirements_keep_only_quotes_found_in_the_posting():
    items = [
        {"language": "fr", "level": "required", "quote": "maîtrise du français à l'oral et à l'écrit"},
        {"language": "en", "level": "asset", "quote": "anglais fonctionnel, un atout"},
        {"language": "es", "level": "asset", "quote": "espagnol, un atout"},  # not in the posting
        {"language": "de", "level": "sometimes", "quote": "anglais fonctionnel"},  # bad level
    ]
    assert language_requirements(items, FRENCH) == [
        {"language": "fr", "level": "required", "quote": "maîtrise du français à l'oral et à l'écrit"},
        {"language": "en", "level": "asset", "quote": "anglais fonctionnel, un atout"},
    ]


def test_bilingual_means_french_and_english_and_required_beats_asset():
    items = [
        {"language": "bilingual", "level": "asset", "quote": "bilingual French/English is an asset"},
        {"language": "English", "level": "required", "quote": "bilingual French/English"},
    ]
    assert language_requirements(items, ENGLISH) == [
        {"language": "fr", "level": "asset", "quote": "bilingual French/English is an asset"},
        {"language": "en", "level": "required", "quote": "bilingual French/English"},
    ]


def test_no_list_leaves_the_column_alone_and_empty_means_none_stated():
    assert language_requirements(None, FRENCH) is None
    assert language_requirements([], FRENCH) == []


def test_processing_sets_the_written_language_and_the_requirements():
    job = {"description": FRENCH, "language": "bilingual", "language_required": None}
    answer = {
        "language": "en",  # the model is wrong; the text decides
        "language_required": [
            {"language": "fr", "level": "required", "quote": "maîtrise du français à l'oral et à l'écrit"}
        ],
    }
    data = _build_update_data("skills", answer, job, "gemini")
    assert data["language"] == "fr"
    assert data["language_required"] == [
        {"language": "fr", "level": "required", "quote": "maîtrise du français à l'oral et à l'écrit"}
    ]


def test_summary_runs_leave_both_language_fields_alone():
    job = {"description": FRENCH, "language": "en"}
    data = _build_update_data("summary", {"summary": "x", "language_required": []}, job)
    assert "language" not in data
    assert "language_required" not in data


def test_one_line_english_then_french_posting_is_bilingual():
    english = " ".join([ENGLISH.split("\n")[0]] * 4)
    french = " ".join([FRENCH.split("\n")[0]] * 4)
    # Many postings arrive as one long line, French version after the English.
    assert detect_posting_language(f"{english} (la version française suit) {french}") == "bilingual"


def test_three_letter_codes_become_two_letter_codes():
    items = [{"language": "fra", "level": "required", "quote": "maîtrise du français"}]
    assert language_requirements(items, FRENCH)[0]["language"] == "fr"


def test_a_posting_made_of_short_list_items_is_judged_by_them():
    items = "\n".join(
        [
            "Gestion des activités communautaires",
            "Animation des ateliers collectifs",
            "Soutien aux familles du quartier",
            "Accueil des nouveaux bénévoles",
            "Planification des rencontres publiques",
            "Suivi des dossiers administratifs",
            "Préparation des documents internes",
            "Communication avec les organismes partenaires",
        ]
    )
    assert detect_posting_language(items + "\nPlease send your resume and cover letter to us.") == "fr"


def test_items_that_all_fail_the_checks_are_unknown_not_none_stated():
    items = [{"language": "es", "level": "required", "quote": "espagnol requis"}]  # not in the posting
    assert language_requirements(items, FRENCH) is None


def test_a_partial_read_only_fills_an_empty_column_with_what_it_found():
    long_text = FRENCH + "\n" + ("Autres tâches connexes. " * 3000)
    found = [{"language": "fr", "level": "required", "quote": "maîtrise du français à l'oral et à l'écrit"}]
    empty = {"description": long_text, "language": "fr", "language_required": None}
    data = _build_update_data("skills", {"language_required": found}, empty, "gemini")
    assert data["language_required"] == found
    # "None stated" from a partial read is not trusted, and a stored answer is kept.
    data = _build_update_data("skills", {"language_required": []}, empty, "gemini")
    assert "language_required" not in data
    stored = dict(empty, language_required=[{"language": "en", "level": "asset", "quote": "x"}])
    data = _build_update_data("skills", {"language_required": found}, stored, "gemini")
    assert "language_required" not in data


def test_a_bilingual_posting_with_one_word_per_line_is_bilingual():
    english = " ".join([ENGLISH.split("\n")[0]] * 4)
    french = " ".join([FRENCH.split("\n")[0]] * 4)
    assert detect_posting_language("\n".join(f"{english} {french}".split())) == "bilingual"
