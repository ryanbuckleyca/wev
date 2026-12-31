import pytest

from scrapers.macommunaute import MaCommunauteScraper, _card_date
from utils.date_utils import _parse_localized_date


def make_source(url="https://macommunaute.ca/emplois/"):
    return {"id": "macommunaute", "url": url, "name": "Ma Communauté"}

def test_extract_job_title(page):
    scraper = MaCommunauteScraper(make_source())
    page.set_content("""
        <html>
            <body>
                <h1 class="entry-title">Poste de coordonnateur</h1>
            </body>
        </html>
    """)
    title = scraper.extract_job_title(page, {})
    assert title == "Poste de coordonnateur"

def test_extract_description_strips_header(page):
    scraper = MaCommunauteScraper(make_source())
    page.set_content("""
        <html>
            <body>
                <div class="post-content">
                    Accueil » Emplois » OFFRE D'EMPLOI
                    Ceci est le contenu de l'offre.
                </div>
            </body>
        </html>
    """)
    desc = scraper.extract_description(page, {})
    assert desc == "Ceci est le contenu de l'offre."

def test_extract_employment_type_from_url(page):
    scraper = MaCommunauteScraper(make_source("https://macommunaute.ca/benevolat/"))
    etype = scraper.extract_employment_type(page, {})
    assert etype == "volunteer"

def test_extract_employment_type_from_content(page):
    scraper = MaCommunauteScraper(make_source())
    page.set_content("""
        <html>
            <body>
                <div class="entry-content">
                    Ce poste est à temps plein.
                </div>
            </body>
        </html>
    """)
    etype = scraper.extract_employment_type(page, {})
    assert etype == "full-time"

def test_get_listing_data(page):
    scraper = MaCommunauteScraper(make_source())
    # Mocking a locator item is harder with page.set_content + locator
    # We test get_listing_data by passing it a locator for an <a> tag
    page.set_content("""
        <div class="card-posts">
            <a class="card-post" href="/job-1/">
                <span class="date">12 mars 2026 • <i>Montréal</i></span>
                <h3>Titre du poste</h3>
                <span class="auteur">Organisation ABC</span>
            </a>
        </div>
    """)
    item = page.locator("a.card-post").first
    data = scraper.get_listing_data(item)
    
    assert data["date_posted"] == "12 mars 2026"
    assert data["location"] == "Montréal"
    assert data["job_title"] == "Titre du poste"
    assert data["organization"] == "Organisation ABC"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("23 Décembre 2026 Acheter un agenda", "2026-12-23"),
        ("Acheter un agenda 23 Décembre 2026", "2026-12-23"),
        ("23\u00a0Décembre\n2026 Acheter un agenda", "2026-12-23"),
        ("1er janvier 2027 Nouveau", "2027-01-01"),
        ("15 févr. 2026 Nouveau", "2026-02-15"),
        ("3 août 2026", "2026-08-03"),
        ("9 sept. 2026", "2026-09-09"),
        ("December 23, 2026 Buy a planner", "2026-12-23"),
        ("Dec. 23rd, 2026 Buy a planner", "2026-12-23"),
        ("23 December 2026 Buy a planner", "2026-12-23"),
        ("2026-12-23 Buy a planner", "2026-12-23"),
    ],
)
def test_card_date_ignores_extra_words(text, expected):
    """Only the date is kept from a card's date line, in French or English."""
    parsed = _parse_localized_date(_card_date(text), lang="fr")
    assert parsed.date().isoformat() == expected


def test_card_date_keeps_text_without_a_date():
    """Text with no date stays as is, so the log can show it."""
    assert _card_date("Acheter un agenda") == "Acheter un agenda"


def test_get_listing_data_reads_date_with_extra_words(page):
    """The card seen on Dec 31, 2026 that ended the board early."""
    page.set_content("""
        <a class="card-post" href="/coordonnateur-trice-programmes-jeunesses-1348498">
            <span class="date">23 Décembre 2026 Acheter un agenda • <i>Montréal</i></span>
        </a>
    """)
    data = MaCommunauteScraper(make_source()).get_listing_data(page.locator("a.card-post").first)
    assert data["date_posted"] == "23 Décembre 2026"
    assert data["location"] == "Montréal"


@pytest.mark.parametrize(
    "date_text, stops",
    [("Acheter un agenda", False), ("23 décembre 2020", True)],
)
def test_only_a_readable_old_date_stops_the_board(page, date_text, stops):
    """An unreadable date skips one job; a genuinely old one ends the board."""
    scraper = MaCommunauteScraper(make_source())
    scraper.should_quit_list = False
    page.set_content("<h1>Poste</h1>")
    scraper.extract_job_fields(page, {"date_posted": date_text, "job_title": "Poste"})
    assert scraper.jobs == []
    assert scraper.should_quit_list is stops
