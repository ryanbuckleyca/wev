"""Repairing CSI jobs that were given another card's employer (scripts/repair_csi_employers.py)."""

from scripts.repair_csi_employers import compare, named_in_text, url_key

NABORS = {"id": 1, "name": "NABORS", "alternative_names": ["North American Baptist Outreach"]}
SHORESH = {"id": 2, "name": "Shoresh Jewish Environmental Programs", "alternative_names": []}
ORGS = {1: NABORS, 2: SHORESH}


def _job(job_id, url, org_id, description="We are hiring."):
    return {
        "id": job_id,
        "job_title": "Coordinator",
        "listing_url": url,
        "organization_id": org_id,
        "description": description,
    }


def test_url_key_ignores_scheme_www_and_end_slash():
    assert url_key("https://www.socialinnovation.org/jobs/a/") == url_key("http://socialinnovation.org/jobs/a")
    assert url_key("https://socialinnovation.org/jobs/a?ref=x#top") == "socialinnovation.org/jobs/a"


def test_named_in_text_matches_whole_names_and_other_names():
    assert named_in_text(SHORESH, "<p>Join Shoresh Jewish Environmental Programs!</p>")
    assert named_in_text(NABORS, "north american baptist outreach is hiring")
    assert not named_in_text(NABORS, "The neighbours of Toronto")  # 'nabors' not a whole word here
    assert not named_in_text(None, "anything") and not named_in_text(NABORS, None)


def test_compare_sorts_right_relink_and_unlisted():
    jobs = [
        _job("a", "https://socialinnovation.org/jobs/a/", 1),  # card agrees
        _job("b", "https://socialinnovation.org/jobs/b/", 2),  # card names NABORS
        _job("c", "https://socialinnovation.org/jobs/c/", 2, "Shoresh Jewish Environmental Programs seeks..."),
        _job("d", "https://socialinnovation.org/jobs/d/", 2),  # card without "Hosted by"
    ]
    cards = {
        url_key("https://socialinnovation.org/jobs/a"): {"organization": "NABORS"},
        url_key("https://socialinnovation.org/jobs/b"): {"organization": "  NABORS "},
        url_key("https://socialinnovation.org/jobs/d"): {},
    }
    result = compare(jobs, cards, ORGS)
    assert [r["job"]["id"] for r in result["right"]] == ["a"]
    assert [(r["job"]["id"], r["host"]) for r in result["relink"]] == [("b", "NABORS")]
    unlisted = {r["job"]["id"]: r for r in result["unlisted"]}
    assert unlisted["c"]["named"] is True
    assert unlisted["d"].get("no_host") is True


def test_a_job_with_no_stored_employer_is_relinked():
    result = compare([_job("e", "https://socialinnovation.org/jobs/e", None)],
                     {url_key("https://socialinnovation.org/jobs/e"): {"organization": "NABORS"}}, ORGS)
    assert [r["job"]["id"] for r in result["relink"]] == ["e"]


def test_relink_update_clears_the_old_sse_answer_and_keeps_the_contract_type():
    from scripts.repair_csi_employers import relink_update

    update = relink_update(7, "NABORS", {"employment_type": "Full Time"})
    assert update == {"organization_id": 7, "organization": "NABORS", "is_sse": None, "employment_type": "full-time"}
    assert "employment_type" not in relink_update(7, "NABORS", {})


class _Query:
    """Records the filters of one jobs update; its result is set by the test."""

    def __init__(self, outcome, calls):
        self.outcome, self.calls, self.filters = outcome, calls, []

    def update(self, row):
        self.row = row
        return self

    def eq(self, column, value):
        self.filters.append((column, value))
        return self

    def is_(self, column, value):
        self.filters.append((column, "is " + value))
        return self

    def execute(self):
        self.calls.append(self)
        if isinstance(self.outcome, Exception):
            raise self.outcome

        class _Result:
            data = self.outcome

        return _Result()


def test_relink_writes_each_id_as_it_goes_and_skips_failures_and_changed_jobs(monkeypatch, tmp_path):
    import scripts.repair_csi_employers as repair
    import utils.organization_resolver as resolver_module

    class _Resolver:
        def resolve(self, raw_name, **_):
            return {"NABORS": 1, "Equality Fund": 3, "SHORESH": 2}.get(raw_name)

    monkeypatch.setattr(resolver_module, "create_resolver", lambda: _Resolver())
    outcomes = iter([[{"id": "a"}], RuntimeError("check_violation"), [], [{"id": "e"}]])
    calls: list = []

    class _Supabase:
        def table(self, name):
            assert name == "jobs"
            return _Query(next(outcomes), calls)

    monkeypatch.setattr(repair, "supabase", _Supabase())
    rows = [
        {"job": _job("a", "u/a", 2), "org": SHORESH, "card": {}, "host": "NABORS"},
        {"job": _job("b", "u/b", 2), "org": SHORESH, "card": {}, "host": "NABORS"},  # refused
        {"job": _job("c", "u/c", 2), "org": SHORESH, "card": {}, "host": "Equality Fund"},  # changed since
        {"job": _job("x", "u/x", 2), "org": SHORESH, "card": {}, "host": "Nobody"},  # no employer
        {"job": _job("s", "u/s", 2), "org": SHORESH, "card": {}, "host": "SHORESH"},  # same employer
        {"job": _job("e", "u/e", None), "org": None, "card": {}, "host": "NABORS"},
    ]
    ids_path = tmp_path / "relinked.txt"
    assert repair.relink(rows, ids_path) == ["a", "e"]
    assert ids_path.read_text() == "a\ne\n"
    # Each update only applies while the job still has the employer that was compared.
    assert calls[0].filters == [("id", "a"), ("organization_id", 2)]
    assert calls[-1].filters == [("id", "e"), ("organization_id", "is null")]
    assert len(calls) == 4  # the same-employer job is not written
