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
    assert decisions == {"job-1": {"rédaction": {"verdict": "keep", "quote": "rédaction"},
                                   "gestion de crise": {"verdict": "drop", "quote": None}}}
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


def _decide(path, verdict="drop"):
    path.write_text(path.read_text().replace("- ?:", f"- {verdict}:"))
    return read_review_file(path)


def test_a_label_or_quote_with_a_bar_or_line_break_keeps_its_decision(tmp_path):
    rows = [{"id": "job-1", "title": "Poste\nde nuit", "link": "https://x",
             "label": "lecture | écriture", "quote": "lire et\nécrire | id: job-2"}]
    decisions = _decide(write_review_file(rows, tmp_path))
    assert decisions == {"job-1": {"lecture | écriture": {"verdict": "drop", "quote": "lire et écrire | id: job-2"}}}
    stored = [{"label": "lecture | écriture", "quote": "lire et\nécrire | id: job-2", "verified": False}]
    assert apply_decisions(stored, decisions["job-1"]) == []


def test_two_runs_in_the_same_second_get_two_files(tmp_path):
    rows = [{"id": "job-1", "title": "t", "link": "", "label": "CRM", "quote": None}]
    assert write_review_file(rows, tmp_path) != write_review_file(rows, tmp_path)
    assert len(list(tmp_path.iterdir())) == 2


def test_an_old_answer_does_not_touch_a_re_extracted_skill(tmp_path):
    rows = [{"id": "job-1", "title": "t", "link": "", "label": "CRM", "quote": "a CRM"}]
    decisions = _decide(write_review_file(rows, tmp_path))["job-1"]
    new_quote = [{"label": "CRM", "quote": "Salesforce CRM", "verified": False}]
    now_verified = [{"label": "CRM", "quote": "a CRM", "verified": True}]
    assert apply_decisions(new_quote, decisions) == new_quote
    assert apply_decisions(now_verified, decisions) == now_verified


def test_plain_text_comparisons_are_not_taken_for_tags():
    from utils.job_quality import description_text

    text = "Applicants need <5 years of experience and Excel; salary > $50,000."
    assert description_text(text) == text
    assert description_text("<p>Hi <b>there</b></p><!-- note -->next") == "Hi there\nnext"


class _Jobs:
    """A fake jobs table: rows by id; the update for *fail_on* raises."""

    def __init__(self, rows, fail_on=None):
        self.rows, self.fail_on, self.requests = rows, fail_on, []

    def table(self, name):
        return _Query(self)


class _Query:
    def __init__(self, db):
        self.db, self.ids, self.update_id = db, None, None

    def select(self, *a):
        return self

    def in_(self, column, ids):
        self.ids = ids
        self.db.requests.append(len(ids))
        return self

    def update(self, values):
        self.update_id = True
        return self

    def eq(self, column, value):
        if self.update_id and value == self.db.fail_on:
            raise RuntimeError("database down")
        return self

    def execute(self):
        return self

    @property
    def data(self):
        return [r for r in self.db.rows if r["id"] in (self.ids or [])]


def _review_file(tmp_path, n):
    rows = [{"id": f"job-{i}", "title": "t", "link": "", "label": "CRM", "quote": None} for i in range(n)]
    path = write_review_file(rows, tmp_path)
    _decide(path)
    return path


def test_applying_a_large_review_file_fetches_every_job_in_chunks(tmp_path, monkeypatch, capsys):
    import scripts.apply_skill_review as review

    db = _Jobs([{"id": f"job-{i}", "is_sse": False,
                 "skills_raw": [{"label": "CRM", "quote": None, "verified": False}]} for i in range(250)])
    monkeypatch.setattr(review, "supabase", db)
    assert review.main([str(_review_file(tmp_path, 250))]) == 0
    assert db.requests == [100, 100, 50]
    assert capsys.readouterr().out.count("1 dropped") == 250


def test_the_retag_command_is_printed_when_a_later_write_fails(tmp_path, monkeypatch, capsys):
    import pytest

    import scripts.apply_skill_review as review

    db = _Jobs([{"id": f"job-{i}", "is_sse": True,
                 "skills_raw": [{"label": "CRM", "quote": None, "verified": False}]} for i in range(2)],
               fail_on="job-1")
    monkeypatch.setattr(review, "supabase", db)
    with pytest.raises(RuntimeError):
        review.main([str(_review_file(tmp_path, 2))])
    out = capsys.readouterr().out
    assert "--job-ids job-0" in out and "job-1\n" not in out.split("--job-ids")[1]


def test_labels_differing_only_in_spacing_are_one_skill():
    assert skill_labels(["case management", "case  management"]) == ["case management"]
