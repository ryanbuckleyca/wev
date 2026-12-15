"""Skills as {label, quote, verified}, and the review file for unverified ones."""

from utils.skill_quotes import checked_skills, quote_in_posting, skill_entries, skill_labels
from utils.skill_review import apply_decisions, read_review_file, write_review_file

POSTING = "Vous animerez des ateliers d’alphabétisation populaire. Excellent français écrit."


def test_a_quote_matches_despite_case_accents_and_curly_quotes():
    assert quote_in_posting("ateliers d'alphabetisation populaire", POSTING)


def test_a_paraphrase_a_translation_or_part_of_a_word_does_not_match():
    assert not quote_in_posting("animer des ateliers", POSTING)
    assert not quote_in_posting("popular literacy", POSTING)
    assert not quote_in_posting("ecri", POSTING)
    assert not quote_in_posting("", POSTING)


def test_old_plain_labels_and_new_objects_read_the_same_way():
    stored = ["Excel", {"label": "grant writing", "quote": "grant writing", "verified": True}]
    assert skill_entries(stored) == [
        {"label": "Excel", "quote": None, "verified": False},
        {"label": "grant writing", "quote": "grant writing", "verified": True},
    ]
    assert skill_labels(stored) == ["Excel", "grant writing"]
    assert skill_labels(None) == [] and skill_labels([]) == []


def test_blank_and_repeated_labels_are_dropped():
    assert skill_labels([" ", {"label": ""}, "CRM", "crm", {"skill": "CPR training"}]) == ["CRM", "CPR training"]


def test_verified_comes_from_the_posting_not_from_the_model():
    answer = [{"label": "alphabétisation populaire", "quote": "alphabétisation populaire", "verified": False},
              {"label": "rédaction", "quote": "rédaction de rapports", "verified": True}]
    assert [s["verified"] for s in checked_skills(answer, POSTING)] == [True, False]


def test_review_file_round_trip(tmp_path):
    rows = [
        {"id": "job-1", "title": "Formatrice", "link": "https://x", "label": "rédaction", "quote": "rédaction"},
        {"id": "job-1", "title": "Formatrice", "link": "https://x", "label": "gestion de crise", "quote": None},
    ]
    path = write_review_file(rows, tmp_path)
    text = path.read_text()
    assert '- ?: rédaction | "rédaction"' in text and "- ?: gestion de crise | (no quote)" in text
    assert read_review_file(path) == {}
    path.write_text(text.replace("- ?: rédaction", "- keep: rédaction").replace("- ?: gestion", "- drop: gestion"))
    decisions = read_review_file(path)
    assert decisions == {"job-1": {"rédaction": "keep", "gestion de crise": "drop"}}
    stored = [{"label": "rédaction", "quote": "rédaction", "verified": False},
              {"label": "gestion de crise", "quote": None, "verified": False},
              {"label": "français écrit", "quote": "français écrit", "verified": True}]
    assert apply_decisions(stored, decisions["job-1"]) == [
        {"label": "rédaction", "quote": "rédaction", "verified": True},
        {"label": "français écrit", "quote": "français écrit", "verified": True},
    ]


def test_nothing_to_check_writes_no_file(tmp_path):
    assert write_review_file([], tmp_path) is None
    assert list(tmp_path.iterdir()) == []


def test_quotes_are_checked_against_the_text_the_model_read():
    from scripts.unified_post_processor import _build_update_data

    posting = ("<p>Vous ma&icirc;trisez la comptabilit&eacute; et la suite d’<strong>Excel</strong>.</p>"
               "<ul><li>R&eacute;gime de retraite</li><li>Health &amp; dental</li></ul>" + "<p>Texte.</p>" * 40)
    answer = {
        "skills_raw": [{"label": "comptabilité", "quote": "la comptabilité"},
                       {"label": "Excel", "quote": "la suite d’ Excel"}],
        "benefits": [{"label": "pension", "quote": "Régime de retraite"},
                     {"label": "dental", "quote": "Health & dental"}],
        "qualifications": [],
    }
    job = {"description": posting, "language": "fr", "organizations": {"is_sse": True}}
    data = _build_update_data("skills", answer, job, "gemini")
    assert [s["verified"] for s in data["skills_raw"]] == [True, True]
    assert len(data["benefits"]) == 2


def test_the_review_list_query_is_built_without_error(monkeypatch):
    import scripts.apply_skill_review as review

    sent = {}

    class Query:
        def __getattr__(self, name):
            def call(*args, **kwargs):
                if name == "contains":
                    sent["value"] = args[1]
                return self
            return call

        @property
        def data(self):
            return []

    monkeypatch.setattr(review.supabase, "table", lambda name: Query())
    monkeypatch.setattr(review, "write_review_file", lambda rows: None)
    assert review.list_from_database() == 0
    assert sent["value"] == '[{"verified": false}]'
