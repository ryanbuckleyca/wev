import json

import pytest

import newsletter_social
from newsletter_social import LIMITS, Mention, build_post, choose_tags, parse_post
from social_handles import HandleCache, compact, pick_profile, profile_url

HTML = """
<figure><figcaption>Photo by <a href="https://unsplash.com/@a">A B</a> on Unsplash</figcaption></figure>
<h3><strong>Hands at the Loom</strong></h3>
<p><strong><a href="https://coco-net.org/">COCo</a></strong> - Quebec</p>
<p><strong>Mission:</strong> Community organizations.</p>
<h3>New colours </h3>
<p><strong>Watch <a href="https://y.com/1">A Film</a></strong> directed by Ryusuke Hamaguchi</p>
<p><strong>Read</strong><br><strong><a href="https://y.com/2">A Book</a></strong> by Kelly Hayes and Mariame Kaba<br>Moved by care.</p>
<p><a href="https://y.com/3">A Song</a> by Florence and the Machine</p>
<h3>Threads in Motion</h3>
<p><strong>Who:</strong> Le Chaînon<br><strong>Where:</strong> Montréal<br><br><strong>Who:</strong> Le Chaînon<br></p>
"""


def test_parse_post():
    mentions, photos, article = parse_post(HTML)
    assert [(m.name, m.section) for m in mentions] == [
        ("COCo", "art"),
        ("Ryusuke Hamaguchi", "art"),
        ("Kelly Hayes", "art"),
        ("Mariame Kaba", "art"),
        ("Florence and the Machine", "art"),
        ("Le Chaînon", "jobs"),
    ]
    assert mentions[0].website == "https://coco-net.org/"
    assert mentions[-1].location == "Montréal"
    assert [m.work for m in mentions[1:4]] == ["A Film", "A Book", "A Book"]
    assert photos == ["Photo by A B on Unsplash"]
    assert "Who:" not in article


def test_profile_url_rejects_posts():
    assert profile_url("https://www.instagram.com/p/abc/", "instagram") is None
    assert profile_url("https://www.facebook.com/events/1", "facebook") is None
    assert profile_url("https://ca.linkedin.com/company/coco/about", "linkedin") == (
        "https://www.linkedin.com/company/coco/",
        "coco",
    )


def test_pick_profile_needs_the_name_and_a_clear_winner():
    other = {"url": "https://www.instagram.com/somebody/", "title": "Somebody (@somebody)"}
    one = {"url": "https://www.instagram.com/lechainon/", "title": "Le Chaînon (@lechainon)"}
    two = {"url": "https://www.instagram.com/lechainonmtl/", "title": "Le Chaînon (@lechainonmtl)"}
    assert pick_profile("Le Chaînon", "instagram", [other]) is None
    assert pick_profile("Le Chaînon", "instagram", [one, two]) is None
    two["text"] = "Montréal"
    assert pick_profile("Le Chaînon", "instagram", [one, two], hints=["Montréal"]) == two["url"]


def _rows(mentions, tagged=()):
    return {
        compact(m.name): {
            "instagram": f"https://www.instagram.com/{compact(m.name)}/",
            "instagram_tagged_at": "2026-12-01" if m.name in tagged else None,
        }
        for m in mentions
    }


def test_over_the_limit_drops_previously_tagged_first():
    limit = LIMITS["instagram"]["mentions"]
    mentions = [Mention(f"Org {i}", "jobs") for i in range(limit + 2)]
    rows = _rows(mentions, tagged={"Org 0", "Org 1"})
    assert choose_tags(mentions, rows, "instagram") == {compact(m.name) for m in mentions[2:]}


def test_under_the_limit_previously_tagged_are_still_tagged():
    mentions = [Mention("Org A", "art"), Mention("Org B", "jobs")]
    copy = {"quote": "q", "intro": "In this issue.", "hashtags": [f"#t{i}" for i in range(9)]}
    post = build_post(
        "instagram", mentions, _rows(mentions, tagged={"Org A"}), copy, "https://x", None
    )
    assert "Art and inspiration by @orga" in post
    assert "Jobs by @orgb" in post
    assert post.strip().endswith("#t4")


def test_name_without_its_article_needs_context():
    other = {"url": "https://www.facebook.com/interstices/", "title": "Interstices"}
    assert pick_profile("Les Interstices", "facebook", [other], hints=["Montreal"]) is None
    real = {
        "url": "https://www.linkedin.com/company/les-interstices---atelier/",
        "title": "",
        "text": "Montréal",
    }
    assert pick_profile("Les Interstices", "linkedin", [other, real], hints=["Montreal"]) == real["url"]


def test_acronym_needs_context():
    name = "Community Action Partnership (CAP)"
    page = {"url": "https://www.instagram.com/cap/", "title": "CAP (@cap)"}
    website = "https://www.capmontreal.org/"
    assert pick_profile(name, "instagram", [page], website=website) is None
    page["text"] = "Visit capmontreal.org"
    assert pick_profile(name, "instagram", [page], website=website) == page["url"]


def test_an_artist_needs_their_work_on_the_page():
    page = {
        "url": "https://www.instagram.com/kellyhayes/",
        "title": "Kelly Hayes (@kellyhayes)",
        "text": "Realtor in Phoenix AZ",
    }
    args = ("Kelly Hayes", "instagram", [page])
    assert pick_profile(*args, is_artist=True, hints=["", "Let This Radicalize You"]) is None
    page["text"] = "Co-author of Let This Radicalize You"
    assert pick_profile(*args, is_artist=True, hints=["", "Let This Radicalize You"]) == page["url"]


def test_only_earlier_issues_count_as_posted(tmp_path, monkeypatch):
    for slug, date in (("old", "2026-11-24"), ("current", "2026-12-08")):
        (tmp_path / slug).mkdir()
        (tmp_path / slug / "manifest.json").write_text(
            json.dumps({"post_date": date, "tagged": {"instagram": [slug]}})
        )
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    from social_handles import HandleCache

    client = FakeClient([{"name_key": k, "name": k} for k in ("old", "current")])
    for _ in range(2):
        pending = newsletter_social.earlier_posted("2026-12-08")
        newsletter_social.mark_earlier_posted(HandleCache(client), pending)
    assert [r.get("instagram_tagged_at") for r in client.social_handles.rows] == ["2026-11-24", None]


def test_earlier_tags_count_for_this_draft_before_anything_is_saved(tmp_path, monkeypatch):
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "manifest.json").write_text(
        json.dumps({"post_date": "2026-11-24", "tagged": {"instagram": ["coco"]}})
    )
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    pending = newsletter_social.earlier_posted("2026-12-08")
    rows = {"coco": {"instagram": "https://www.instagram.com/coco/"}}
    newsletter_social.apply_earlier_tags(rows, pending)
    assert rows["coco"]["instagram_tagged_at"]
    # Nothing is saved until mark_earlier_posted runs after the draft is written.
    assert "marked" not in json.loads((tmp_path / "old" / "manifest.json").read_text())


@pytest.mark.parametrize(
    "reply",
    [
        '{"quote": "Article.", "intro": ["In this issue."], "hashtags": ["#A"]}',
        '{"quote": "Article.", "intro": "In this issue.", "hashtags": [3]}',
    ],
)
def test_write_copy_retries_copy_of_the_wrong_shape(monkeypatch, reply):
    good = '{"quote": "Article.", "intro": "In this issue.", "hashtags": ["#A"]}'
    calls = []

    class Recovers:
        def complete(self, prompt):
            calls.append(prompt)
            return reply if len(calls) == 1 else good

    monkeypatch.setattr("llm.factory.get_fallback_llm_provider", Recovers)
    copy = newsletter_social.write_copy("Title", "Article.", [])
    assert len(calls) == 2
    assert (copy["intro"], copy["hashtags"]) == ("In this issue.", ["#A"])

    class AlwaysBad:
        def complete(self, prompt):
            return reply

    monkeypatch.setattr("llm.factory.get_fallback_llm_provider", AlwaysBad)
    with pytest.raises(SystemExit, match="run again"):
        newsletter_social.write_copy("Title", "Article.", [])


def test_a_none_set_by_hand_survives_the_first_search(monkeypatch):
    found = {
        "instagram": "https://www.instagram.com/someoneelse/",
        "linkedin": "https://www.linkedin.com/company/coco/",
        "facebook": None,
    }
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    from social_handles import HandleCache

    cache = HandleCache(FakeClient())
    newsletter_social.set_handles(cache, "COCo", ["instagram=none"])
    row = newsletter_social.resolve(Mention("COCo", "jobs"), cache, NoOrgs(), refresh=False)
    assert row["instagram"] == ""
    assert row["linkedin"] == found["linkedin"]
    row = newsletter_social.resolve(Mention("COCo", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["instagram"] == ""
    assert not newsletter_social.choose_tags([Mention("COCo", "jobs")], {"coco": row}, "instagram")


def test_write_copy_exits_when_no_reply_is_usable(monkeypatch):
    class Provider:
        def complete(self, prompt):
            return "{not json}"

    monkeypatch.setattr("llm.factory.get_fallback_llm_provider", Provider)
    with pytest.raises(SystemExit, match="run again"):
        newsletter_social.write_copy("Title", "Article.", [])


def test_write_copy_retries_hashtags_given_as_one_string(monkeypatch):
    class Provider:
        def complete(self, prompt):
            return '{"quote": "q", "intro": "In this issue.", "hashtags": "#A #B"}'

    monkeypatch.setattr("llm.factory.get_fallback_llm_provider", Provider)
    with pytest.raises(SystemExit, match="run again"):
        newsletter_social.write_copy("Title", "Article.", [])


def test_set_name_is_still_searched_for_other_platforms(monkeypatch):
    hand = "https://www.instagram.com/byhand/"
    found = {
        "instagram": "https://www.instagram.com/other/",
        "linkedin": "https://www.linkedin.com/company/found/",
        "facebook": None,
    }
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    from social_handles import HandleCache

    client = FakeClient()
    cache = HandleCache(client)
    newsletter_social.set_handles(cache, "Org", ["instagram=@byhand"])
    assert "searched_at" not in client.social_handles.rows[0]
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, NoOrgs(), refresh=False)
    assert row["instagram"] == hand
    assert row["linkedin"] == found["linkedin"]
    assert row["searched_at"]


def test_refresh_keeps_the_organization_link_when_the_name_is_ambiguous(monkeypatch):
    class Orgs:
        def find_by_name(self, name):
            return [{"id": 7, "location": "Montréal"}, {"id": 8, "location": "Québec"}]

    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: {})
    from social_handles import HandleCache

    row = {"name_key": "org", "name": "Org", "organization_id": 7, "searched_at": "2026-12-01"}
    cache = HandleCache(FakeClient([row]))
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["organization_id"] == 7


def test_a_legacy_none_survives_refreshes_for_another_subject(monkeypatch):
    found = {"instagram": "https://www.instagram.com/theband/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    row = {"name_key": "cap", "name": "CAP", "instagram": "", "searched_at": "2026-12-01"}
    cache = HandleCache(FakeClient([row]))
    row = newsletter_social.resolve(Mention("CAP", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["instagram"] == ""
    band = Mention("CAP", "music", is_artist=True)
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=True)
    assert row["instagram"] == ""


def test_a_refresh_that_learns_nothing_keeps_the_subject_evidence(monkeypatch):
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: {})
    row = {
        "name_key": "cap",
        "name": "CAP",
        "instagram": "https://www.instagram.com/capcharity/",
        "searched_at": "2026-12-01",
        "checked_for": {"kind": "organization", "organization_id": None, "website": "cap.org"},
    }
    cache = HandleCache(FakeClient([row]))
    row = newsletter_social.resolve(Mention("CAP", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["checked_for"]["website"] == "cap.org"
    other = Mention("CAP", "jobs", website="https://cap-quebec.ca")
    row = newsletter_social.resolve(other, cache, NoOrgs(), refresh=False)
    assert row["conflict"] and row["instagram"] is None


def test_a_refresh_that_finds_a_new_profile_does_not_borrow_the_old_organization(monkeypatch):
    class TwoOrgs:
        def find_by_name(self, name):
            return [{"id": 7}, {"id": 8}]

    class Org7:
        def find_by_name(self, name):
            return [{"id": 7, "website": "https://cap.org"}]

    found = {"instagram": "https://www.instagram.com/capquebec/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    row = {
        "name_key": "cap",
        "name": "CAP",
        "instagram": "https://www.instagram.com/capcharity/",
        "organization_id": 7,
        "searched_at": "2026-12-01",
        "checked_for": {"kind": "organization", "organization_id": 7, "website": None},
    }
    cache = HandleCache(FakeClient([row]))
    quebec = Mention("CAP", "jobs", website="https://cap-quebec.ca")
    row = newsletter_social.resolve(quebec, cache, TwoOrgs(), refresh=True)
    assert row["instagram"] == found["instagram"]
    row = newsletter_social.resolve(Mention("CAP", "jobs"), cache, Org7(), refresh=False)
    assert row["conflict"] and row["instagram"] is None


def test_website_and_town_must_match_whole():
    from social_handles import mentions_host, mentions_place

    assert mentions_host("Visit coco-net.org/about today", "coco-net.org")
    assert mentions_host("See coco-net.org.", "coco-net.org")
    assert mentions_host("Visit www.coco-net.org", "coco-net.org")
    assert mentions_host("https://www.coco-net.org/fr", "coco-net.org")
    assert mentions_host("info@coco-net.org", "coco-net.org")
    assert not mentions_host("coco-net.org.example.net", "coco-net.org")
    assert not mentions_host("notcoco-net.org", "coco-net.org")
    assert mentions_place("Based in Montréal, QC", "Montreal")
    assert mentions_place("Laval", "Laval")
    assert not mentions_place("Based in Lavaltrie", "Laval")


class FakeTable:
    """Just enough of the supabase query builder for HandleCache, in memory."""

    def __init__(self, rows=None):
        self.rows = rows if rows is not None else []

    def _query(self, action, values=None, **opts):
        return _Query(self, action, values, opts)

    def select(self, *_):
        return self._query("select")

    def update(self, values):
        return self._query("update", values)

    def upsert(self, row, on_conflict, ignore_duplicates=False):
        return self._query("upsert", row, ignore=ignore_duplicates, key=on_conflict)


class _Query:
    def __init__(self, table, action, values, opts):
        self.table, self.action, self.values, self.opts = table, action, values, opts
        self.tests = []

    def eq(self, column, value):
        self.tests.append(lambda r: r.get(column) == value)
        return self

    def is_(self, column, value):
        assert value == "null"
        self.tests.append(lambda r: r.get(column) is None)
        return self

    def in_(self, column, values):
        self.tests.append(lambda r: r.get(column) in values)
        return self

    def lt(self, column, value):
        self.tests.append(lambda r: r.get(column) is not None and r[column] < value)
        return self

    def limit(self, _):
        return self

    def execute(self):
        rows = self.table.rows
        if self.action == "upsert":
            key = self.opts["key"]
            match = [r for r in rows if r[key] == self.values[key]]
            if not match:
                rows.append(dict(self.values))
            elif not self.opts["ignore"]:
                match[0].update(self.values)
            return type("R", (), {"data": match or rows[-1:]})
        hits = [r for r in rows if all(t(r) for t in self.tests)]
        if self.action == "update":
            for r in hits:
                r.update(self.values)
        return type("R", (), {"data": [dict(r) for r in hits]})


class FakeClient:
    def __init__(self, rows=None):
        self.social_handles = FakeTable(rows)

    def table(self, name):
        return self.social_handles


class NoOrgs:
    def find_by_name(self, name):
        return []


def test_a_saved_profile_is_not_reused_for_someone_else(monkeypatch):
    from social_handles import HandleCache

    searches = []
    found = {"instagram": "https://www.instagram.com/capband/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(
        newsletter_social, "find_profiles", lambda name, **kw: searches.append(kw) or found
    )
    client = FakeClient(
        [
            {
                "name_key": "cap",
                "name": "CAP",
                "instagram": "https://www.instagram.com/capcharity/",
                "searched_at": "2026-12-01T00:00:00+00:00",
                "checked_for": {"kind": "organization", "organization_id": 7, "website": None},
            }
        ]
    )
    cache = HandleCache(client)

    class Charity:
        def find_by_name(self, name):
            return [{"id": 7}]

    # The same organization reuses it without a search.
    row = newsletter_social.resolve(Mention("CAP", "jobs"), cache, Charity(), refresh=False)
    assert row["instagram"].endswith("/capcharity/") and not searches

    # A band of the same name does not: it is left untagged and flagged.
    band = Mention("CAP", "art", is_artist=True)
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=False)
    assert row["instagram"] is None and "--refresh" in row["conflict"]
    assert not choose_tags([band], {"cap": row}, "instagram")
    assert not searches and client.social_handles.rows[0]["instagram"].endswith("/capcharity/")
    assert "not used" in newsletter_social.review_line(row, "instagram")

    # --refresh makes the band the subject, without keeping the charity's link.
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=True)
    assert row["instagram"] == found["instagram"]
    assert row["organization_id"] is None
    assert row["checked_for"] == {"kind": "artist", "organization_id": None, "website": None}


def test_other_subject_needs_clear_evidence():
    org = {"kind": "organization", "organization_id": None, "website": "coco-net.org"}
    assert newsletter_social.other_subject(None, org) is None
    assert newsletter_social.other_subject(org, {**org, "website": None}) is None
    assert newsletter_social.other_subject(org, {**org, "website": "other.org"}) == "coco-net.org"
    same_record = {**org, "organization_id": 3}
    assert newsletter_social.other_subject(same_record, {**same_record, "website": "x.org"}) is None


def test_a_correction_made_during_the_search_is_kept(monkeypatch):
    from social_handles import HandleCache

    client = FakeClient()
    cache = HandleCache(client)
    hand = "https://www.instagram.com/byhand/"

    def search_while_set_runs(name, **kw):
        newsletter_social.set_handles(cache, "Org", ["instagram=@byhand", "facebook=none"])
        return {
            "instagram": "https://www.instagram.com/found/",
            "linkedin": "https://www.linkedin.com/company/found/",
            "facebook": "https://www.facebook.com/found/",
        }

    monkeypatch.setattr(newsletter_social, "find_profiles", search_while_set_runs)
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["instagram"] == hand
    assert row["facebook"] == ""
    assert row["linkedin"] == "https://www.linkedin.com/company/found/"
    assert row["searched_at"]
    assert row["checked_for"]["set_by_hand"] == ["facebook", "instagram"]


def test_tag_history_credits_the_profile_not_the_name(tmp_path, monkeypatch):
    from social_handles import HandleCache

    old = "https://www.instagram.com/wrongcoco/"
    new = "https://www.instagram.com/coco/"
    (tmp_path / "nov").mkdir()
    (tmp_path / "nov" / "manifest.json").write_text(
        json.dumps({"post_date": "2026-11-24T05:00:00.000Z", "tagged": {"instagram": {"coco": old}}})
    )
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    # The name's profile was corrected after November's draft.
    client = FakeClient([{"name_key": "coco", "name": "COCo", "instagram": new}])
    pending = newsletter_social.earlier_posted("2026-12-08T05:00:00.000Z")
    rows = {"coco": dict(client.social_handles.rows[0])}
    newsletter_social.apply_earlier_tags(rows, pending)
    assert not rows["coco"].get("instagram_tagged_at")
    newsletter_social.mark_earlier_posted(HandleCache(client), pending)
    assert not client.social_handles.rows[0].get("instagram_tagged_at")

    client.social_handles.rows[0]["instagram"] = old
    newsletter_social.mark_earlier_posted(HandleCache(client), pending)
    assert client.social_handles.rows[0]["instagram_tagged_at"] == "2026-11-24T05:00:00.000Z"


def test_counting_follows_the_database_after_a_restore(tmp_path, monkeypatch):
    from social_handles import HandleCache

    url = "https://www.instagram.com/coco/"
    for slug, date in (("oct", "2026-10-27T05:00:00.000Z"), ("nov", "2026-11-24T05:00:00.000Z")):
        (tmp_path / slug).mkdir()
        (tmp_path / slug / "manifest.json").write_text(
            json.dumps({"post_date": date, "tagged": {"instagram": {"coco": url}}})
        )
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    client = FakeClient([{"name_key": "coco", "name": "COCo", "instagram": url}])
    cache = HandleCache(client)

    def draft_december():
        newsletter_social.mark_earlier_posted(
            cache, newsletter_social.earlier_posted("2026-12-08T05:00:00.000Z")
        )

    draft_december()
    assert client.social_handles.rows[0]["instagram_tagged_at"] == "2026-11-24T05:00:00.000Z"
    draft_december()  # counting again changes nothing
    assert client.social_handles.rows[0]["instagram_tagged_at"] == "2026-11-24T05:00:00.000Z"
    # The manifests hold no "counted" flag that a restore could contradict.
    assert all("marked" not in json.loads(p.read_text()) for p in tmp_path.glob("*/manifest.json"))
    client.social_handles.rows[0]["instagram_tagged_at"] = None  # restored from a backup
    draft_december()
    assert client.social_handles.rows[0]["instagram_tagged_at"] == "2026-11-24T05:00:00.000Z"


def test_a_draft_that_recorded_names_is_counted_once_by_name(tmp_path, monkeypatch):
    from social_handles import HandleCache

    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "manifest.json").write_text(
        json.dumps({"post_date": "2026-11-24", "tagged": {"instagram": ["coco"]}})
    )
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    client = FakeClient([{"name_key": "coco", "name": "COCo", "instagram": "x"}])
    newsletter_social.mark_earlier_posted(
        HandleCache(client), newsletter_social.earlier_posted("2026-12-08")
    )
    assert client.social_handles.rows[0]["instagram_tagged_at"] == "2026-11-24"
    assert json.loads((tmp_path / "old" / "manifest.json").read_text())["marked"] is True
    assert newsletter_social.earlier_posted("2026-12-08") == []


def test_a_redraft_replaces_the_whole_set_or_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    folder = tmp_path / "issue"
    newsletter_social.write_drafts(folder, {"instagram.txt": "old", "review.md": "old"})

    # Interrupted while writing: the old set is untouched, the partial one ignored.
    partial = tmp_path / ".issue.new"
    partial.mkdir()
    (partial / "manifest.json").write_text(json.dumps({"post_date": "2026-12-08", "tagged": {}}))
    assert newsletter_social._manifests() == []
    # Interrupted between the two renames: the old set comes back.
    folder.rename(tmp_path / ".issue.old")
    newsletter_social.recover_drafts()
    assert (folder / "review.md").read_text() == "old" and not partial.exists()

    newsletter_social.write_drafts(folder, {"instagram.txt": "new", "manifest.json": "{}"})
    assert sorted(p.name for p in tmp_path.iterdir()) == [".lock", "issue"]
    assert sorted(p.name for p in folder.iterdir()) == ["instagram.txt", "manifest.json"]
    assert (folder / "instagram.txt").read_text() == "new"


def test_a_replaced_profile_does_not_inherit_the_old_tag_date(monkeypatch):
    from social_handles import HandleCache

    old = "https://www.instagram.com/old/"
    client = FakeClient(
        [{"name_key": "org", "name": "Org", "instagram": old, "linkedin": "https://www.linkedin.com/company/org/",
          "instagram_tagged_at": "2026-11-24", "linkedin_tagged_at": "2026-11-24", "searched_at": "2026-12-01"}]
    )
    cache = HandleCache(client)
    found = {"instagram": "https://www.instagram.com/new/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, NoOrgs(), refresh=True)
    assert row["instagram"] == found["instagram"] and row["instagram_tagged_at"] is None
    assert row["linkedin_tagged_at"] == "2026-11-24"  # unchanged profile, date kept

    newsletter_social.set_handles(cache, "Org", ["linkedin=https://www.linkedin.com/company/org/"])
    assert client.social_handles.rows[0]["linkedin_tagged_at"] == "2026-11-24"
    newsletter_social.set_handles(cache, "Org", ["linkedin=https://www.linkedin.com/company/other/"])
    assert client.social_handles.rows[0]["linkedin_tagged_at"] is None


def test_a_redraft_leaves_another_issues_swap_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    other = tmp_path / ".other.new"
    other.mkdir()
    newsletter_social.write_drafts(tmp_path / "issue", {"review.md": "x"})
    assert other.exists()


def _cap_charity_row():
    return {
        "name_key": "cap",
        "name": "CAP",
        "instagram": "https://www.instagram.com/capcharity/",
        "linkedin": "https://www.linkedin.com/company/capcharity/",
        "facebook": None,
        "searched_at": "2026-01-01",
        "checked_for": {"kind": "organization", "organization_id": None, "website": "cap-charity.org"},
    }


def test_a_set_after_a_conflict_is_used_and_survives_a_refresh(monkeypatch):
    """CAP the band after CAP the charity: --set fixes it, and --refresh doesn't undo it."""
    monkeypatch.setattr(
        newsletter_social, "find_profiles", lambda name, **kw: {p: None for p in newsletter_social.PLATFORMS}
    )
    cache = HandleCache(FakeClient([_cap_charity_row()]))
    band = Mention("CAP", "art", website="https://capband.com")
    assert newsletter_social.resolve(band, cache, NoOrgs(), refresh=False).get("conflict")

    newsletter_social.set_handles(cache, "CAP", ["instagram=@capband", "facebook=none"])
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=False)
    assert row["instagram"] == "https://www.instagram.com/capband/"
    assert row["linkedin"] is None  # the charity's, searched for it
    assert newsletter_social.review_line(row, "instagram").endswith("capband/")
    assert "not used" in newsletter_social.review_line(row, "linkedin")

    newsletter_social.resolve(band, cache, NoOrgs(), refresh=True)
    saved = cache.get("CAP")
    assert saved["instagram"] == "https://www.instagram.com/capband/"
    assert saved["facebook"] == ""
    assert saved["linkedin"] is None
    assert saved["checked_for"]["website"] == "capband.com"
    assert saved["checked_for"]["set_by_hand"] == ["facebook", "instagram"]


def test_setting_one_platform_keeps_the_others_tied_to_their_subject(monkeypatch):
    """Fixing the charity's Facebook doesn't hand its LinkedIn to the band."""
    cache = HandleCache(FakeClient([_cap_charity_row()]))
    newsletter_social.set_handles(cache, "CAP", ["facebook=https://www.facebook.com/capcharity"])
    band = Mention("CAP", "art", website="https://capband.com")
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=False)
    assert row.get("conflict")
    assert row["linkedin"] is None and row["instagram"] is None
    assert row["facebook"] == "https://www.facebook.com/capcharity/"
    charity = Mention("CAP", "jobs", website="https://cap-charity.org")
    assert newsletter_social.resolve(charity, cache, NoOrgs(), refresh=False)["linkedin"].endswith("capcharity/")


def test_a_profile_set_before_any_search_stays_set_by_hand(monkeypatch):
    """--set on a new name, then the charity is searched: the band still gets the hand-set profile."""
    monkeypatch.setattr(
        newsletter_social, "find_profiles", lambda name, **kw: {p: None for p in newsletter_social.PLATFORMS}
    )
    cache = HandleCache(FakeClient())
    newsletter_social.set_handles(cache, "CAP", ["instagram=@capcharity"])
    charity = Mention("CAP", "jobs", website="https://cap-charity.org")
    newsletter_social.resolve(charity, cache, NoOrgs(), refresh=False)
    assert cache.get("CAP")["checked_for"]["set_by_hand"] == ["instagram"]
    band = Mention("CAP", "art", website="https://capband.com")
    row = newsletter_social.resolve(band, cache, NoOrgs(), refresh=False)
    assert row["instagram"] == "https://www.instagram.com/capcharity/"


def test_a_post_link_must_have_a_plain_slug(monkeypatch):
    """A "." or ".." slug would make the drafts folder itself the one replaced."""
    monkeypatch.setattr(newsletter_social.requests, "get", lambda *a, **kw: pytest.fail("fetched"))
    for url in ("https://x.substack.com/p/.", "https://x.substack.com/p/..", "https://x.substack.com/p/.issue"):
        with pytest.raises(SystemExit):
            newsletter_social.fetch_post(url)


def test_a_shared_name_keeps_the_conflict(monkeypatch):
    """The band is a conflict, the charity's job is not: the band must stay untagged."""
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: pytest.fail("searched"))
    cache = HandleCache(FakeClient([_cap_charity_row()]))
    band = Mention("CAP", "art", website="https://capband.com")
    job = Mention("CAP", "jobs", website="https://cap-charity.org")
    for mentions in ([band, job], [job, band]):
        rows = newsletter_social.resolve_all(mentions, cache, NoOrgs(), set())
        assert rows["cap"].get("conflict") and rows["cap"]["instagram"] is None


def test_a_set_during_a_search_that_found_nothing_stays_set_by_hand(monkeypatch):
    cache = HandleCache(FakeClient())

    def search_while_set_runs(name, **kw):
        newsletter_social.set_handles(cache, "CAP", ["instagram=@capband"])
        return {p: None for p in newsletter_social.PLATFORMS}

    monkeypatch.setattr(newsletter_social, "find_profiles", search_while_set_runs)
    charity = Mention("CAP", "jobs", website="https://cap-charity.org")
    newsletter_social.resolve(charity, cache, NoOrgs(), refresh=False)
    saved = cache.get("CAP")
    assert saved["instagram"] == "https://www.instagram.com/capband/"
    assert saved["checked_for"]["set_by_hand"] == ["instagram"]


def test_a_refreshed_shared_name_searches_once_and_keeps_the_conflict(monkeypatch):
    searches = []
    band_found = {"instagram": "https://www.instagram.com/capband/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(
        newsletter_social, "find_profiles", lambda name, **kw: searches.append(name) or band_found
    )
    cache = HandleCache(FakeClient([_cap_charity_row()]))
    band = Mention("CAP", "art", website="https://capband.com")
    job = Mention("CAP", "jobs", website="https://cap-charity.org")
    rows = newsletter_social.resolve_all([band, job], cache, NoOrgs(), {"cap"})
    assert searches == ["CAP"]
    assert rows["cap"].get("conflict") and rows["cap"]["instagram"] is None
    assert cache.get("CAP")["instagram"] == band_found["instagram"]


def test_a_refreshed_shared_name_keeps_the_conflict_whichever_comes_first(monkeypatch):
    charity_found = {"instagram": "https://www.instagram.com/capcharity2/", "linkedin": None, "facebook": None}
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: charity_found)
    cache = HandleCache(FakeClient([_cap_charity_row()]))
    band = Mention("CAP", "art", website="https://capband.com")
    job = Mention("CAP", "jobs", website="https://cap-charity.org")
    rows = newsletter_social.resolve_all([job, band], cache, NoOrgs(), {"cap"})
    assert rows["cap"].get("conflict") and rows["cap"]["instagram"] is None


def test_a_swap_waits_for_another_run_holding_the_lock(tmp_path, monkeypatch):
    """Recovery and a draft swap never overlap: the second one waits for the first."""
    import threading
    import time

    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    events = []

    holding = threading.Event()

    def other_run():
        with newsletter_social.drafts_lock():
            events.append("other starts")
            holding.set()
            time.sleep(0.2)
            events.append("other ends")

    thread = threading.Thread(target=other_run)
    thread.start()
    holding.wait(5)
    newsletter_social.write_drafts(tmp_path / "issue", {"review.md": "x"})
    events.append("this wrote")
    thread.join()
    assert events == ["other starts", "other ends", "this wrote"]


def test_another_searchs_profile_is_not_marked_set_by_hand():
    """A write lost to another search, not to a --set, is not a hand-set profile."""
    hand = "https://www.instagram.com/byhand/"
    subject = {"kind": "organization", "organization_id": None, "website": None}
    cache = HandleCache(FakeClient([{
        "name_key": "cap", "name": "CAP", "instagram": hand,
        "checked_for": {**subject, "set_by_hand": ["instagram"]},
    }]))
    before = cache.get("CAP")
    # Another refresh replaces the hand-set profile and, when it finishes, clears the mark.
    cache.save("CAP", instagram="https://www.instagram.com/other/", checked_for=subject)
    _, kept = cache.save_search(
        "CAP", before, {"instagram": "https://www.instagram.com/mine/"}, searched_at="2026-12-29"
    )
    assert kept == []


def test_a_set_during_a_refresh_stays_set_by_hand(monkeypatch):
    """Instagram was set by hand; a refresh runs and a new --set lands during it."""
    cache = HandleCache(FakeClient([{
        "name_key": "cap", "name": "CAP", "instagram": "https://www.instagram.com/oldhand/",
        "searched_at": "2026-12-01",
        "checked_for": {"kind": "organization", "organization_id": None, "website": None,
                        "set_by_hand": ["instagram"]},
    }]))

    def search_while_set_runs(name, **kw):
        newsletter_social.set_handles(cache, "CAP", ["instagram=@newhand"])
        return {"instagram": "https://www.instagram.com/found/", "linkedin": None, "facebook": None}

    monkeypatch.setattr(newsletter_social, "find_profiles", search_while_set_runs)
    newsletter_social.resolve(Mention("CAP", "jobs"), cache, NoOrgs(), refresh=True)
    saved = cache.get("CAP")
    assert saved["instagram"] == "https://www.instagram.com/newhand/"
    assert "instagram" in saved["checked_for"].get("set_by_hand", [])


def test_a_legacy_draft_replaced_meanwhile_is_not_overwritten(tmp_path, monkeypatch):
    from social_handles import HandleCache

    (tmp_path / "old").mkdir()
    path = tmp_path / "old" / "manifest.json"
    path.write_text(json.dumps({"post_date": "2026-11-24", "tagged": {"instagram": ["coco"]}}))
    monkeypatch.setattr(newsletter_social, "OUT", tmp_path)
    client = FakeClient([{"name_key": "coco", "name": "COCo", "instagram": "x"}])
    pending = newsletter_social.earlier_posted("2026-12-08")
    # Another run redrafts that issue while this one searches.
    redraft = {"post_date": "2026-11-24", "tagged": {"instagram": {"coco": "https://www.instagram.com/coco/"}},
               "hashtags": ["#new"]}
    path.write_text(json.dumps(redraft))
    newsletter_social.mark_earlier_posted(HandleCache(client), pending)
    assert json.loads(path.read_text()) == redraft


def test_joined_letters_match_their_plain_spelling():
    from social_handles import mentions_place

    assert compact("Maison Plein Cœur") == compact("Maison Plein Coeur") == "maisonpleincoeur"
    assert mentions_place("Organisme de Sacré-Cœur", "Sacre-Coeur")
