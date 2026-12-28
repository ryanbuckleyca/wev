import json

import pytest

import newsletter_social
from newsletter_social import LIMITS, Mention, build_post, choose_tags, parse_post
from social_handles import compact, pick_profile, profile_url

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
    marked = []

    class Cache:
        def mark_tagged(self, names, platform):
            marked.extend(names)

    for _ in range(2):
        pending = newsletter_social.earlier_posted("2026-12-08")
        newsletter_social.mark_earlier_posted(Cache(), pending)
    assert marked == ["old"]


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
    class Cache:
        row = None

        def get(self, name):
            return self.row

        def save(self, name, **fields):
            self.row = {**(self.row or {}), **fields}
            return self.row

    class Orgs:
        def find_by_name(self, name):
            return []

    found = {
        "instagram": "https://www.instagram.com/someoneelse/",
        "linkedin": "https://www.linkedin.com/company/coco/",
        "facebook": None,
    }
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    cache = Cache()
    newsletter_social.set_handles(cache, "COCo", ["instagram=none"])
    row = newsletter_social.resolve(Mention("COCo", "jobs"), cache, Orgs(), refresh=False)
    assert row["instagram"] == ""
    assert row["linkedin"] == found["linkedin"]
    row = newsletter_social.resolve(Mention("COCo", "jobs"), cache, Orgs(), refresh=True)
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
    class Cache:
        row = None

        def get(self, name):
            return self.row

        def save(self, name, **fields):
            self.row = {**(self.row or {}), **fields}
            return self.row

    class Orgs:
        def find_by_name(self, name):
            return []

    hand = "https://www.instagram.com/byhand/"
    found = {
        "instagram": "https://www.instagram.com/other/",
        "linkedin": "https://www.linkedin.com/company/found/",
        "facebook": None,
    }
    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: found)
    cache = Cache()
    newsletter_social.set_handles(cache, "Org", ["instagram=@byhand"])
    assert "searched_at" not in cache.row
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, Orgs(), refresh=False)
    assert row["instagram"] == hand
    assert row["linkedin"] == found["linkedin"]
    assert row["searched_at"]


def test_refresh_keeps_the_organization_link_when_the_name_is_ambiguous(monkeypatch):
    class Cache:
        row = {"organization_id": 7, "searched_at": "2026-12-01T00:00:00+00:00"}

        def get(self, name):
            return self.row

        def save(self, name, **fields):
            self.row = {**self.row, **fields}
            return self.row

    class Orgs:
        def find_by_name(self, name):
            return [{"id": 7, "location": "Montréal"}, {"id": 8, "location": "Québec"}]

    monkeypatch.setattr(newsletter_social, "find_profiles", lambda name, **kw: {})
    cache = Cache()
    row = newsletter_social.resolve(Mention("Org", "jobs"), cache, Orgs(), refresh=True)
    assert row["organization_id"] == 7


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
