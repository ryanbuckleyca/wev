from unittest.mock import MagicMock, patch

import pytest

from utils.location_parser import (
    _clean_location_for_geocoding,
    _extract_explicit_location,
    determine_work_type,
    is_hybrid_location,
    is_remote_location,
    parse_address_with_geocodio,
    work_type_from_text,
)


def test_looks_like_us_location_detects_common_us_strings():
    from utils.location_parser import looks_like_us_location

    assert looks_like_us_location("Boston, Massachusetts, United States") is True
    assert looks_like_us_location("Horry County, South Carolina, United States") is True
    assert looks_like_us_location("Denver, CO, USA") is True
    assert looks_like_us_location("Seattle, WA") is True
    assert looks_like_us_location("Seattle, WA.") is True
    assert looks_like_us_location("Seattle, Washington") is True
    assert looks_like_us_location("Boston, U.S.") is True
    assert looks_like_us_location("Boston, U.S. remote") is True
    assert looks_like_us_location("Boston, U.S.A.") is True
    assert looks_like_us_location("Toronto, ON") is False
    assert looks_like_us_location("Ontario, Canada") is False
    assert looks_like_us_location("Remote — Canada") is False
    assert looks_like_us_location("Remote in Canada or USA | New Jersey or Illinois-based candidates strongly preferred") is False
    assert looks_like_us_location("Remote | Western USA or Western Canada strongly preferred") is False
    assert looks_like_us_location(None) is False


def test_looks_like_us_location_avoids_ambiguous_tokens():
    """Bare / Canada-colliding tokens must not drop Canada-eligible listings."""
    from utils.location_parser import looks_like_us_location

    # Bare "US" omitted (English false positives); dotted form is explicit.
    assert looks_like_us_location("US") is False
    assert looks_like_us_location("U.S.") is True
    assert looks_like_us_location("Nationwide, US") is True
    assert looks_like_us_location("Remote, work with us") is False
    # CA is a Canadian country/province code — excluded from US state codes.
    assert looks_like_us_location("Toronto, CA") is False
    assert looks_like_us_location("Los Angeles, CA") is False
    # Bare state names without "City, State" context are too ambiguous.
    assert looks_like_us_location("Washington") is False
    assert looks_like_us_location("Georgia") is False
    assert looks_like_us_location("New York") is False


def test_is_intentional_us_geocode_query_guards_non_string():
    from utils.location_parser import _is_intentional_us_geocode_query

    assert _is_intentional_us_geocode_query(None) is False
    assert _is_intentional_us_geocode_query("") is False
    assert _is_intentional_us_geocode_query(123) is False  # type: ignore[arg-type]
    assert _is_intentional_us_geocode_query("Peoria, USA") is True


def test_parse_address_skips_us_without_canada_bias():
    """US strings must not be geocoded as Canadian lookalikes."""
    from utils.location_parser import parse_address_with_geocodio

    with patch("utils.location_parser._geocode_with_geocodio") as mock_geo:
        result = parse_address_with_geocodio("Boston, Massachusetts, United States")
        mock_geo.assert_not_called()
        assert result["municipality"] is None
        assert result["province"] is None


def test_parse_address_still_geocodes_intentional_usa_alias():
    """Org HQ aliases ending in USA keep allow_us geocoding."""
    from utils.location_parser import parse_address_with_geocodio

    fake = {
        "municipality": "Peoria",
        "province": None,
        "lat": 40.7,
        "lng": -89.6,
        "geocode_accuracy_type": "place",
    }
    with patch("utils.location_parser._geocode_with_geocodio", return_value=fake) as mock_geo:
        result = parse_address_with_geocodio("Peoria")
        mock_geo.assert_called_once()
        assert mock_geo.call_args.kwargs.get("allow_us") is True
        assert result["municipality"] == "Peoria"



def test_is_remote_location():
    assert is_remote_location("Remote") is True
    assert is_remote_location("Télétravail") is True
    assert is_remote_location("Toronto, ON") is False
    assert is_remote_location(None) is False
    assert is_remote_location("   ") is False
    assert is_remote_location("Remote-only") is True
    assert is_remote_location("Work from home") is True


def test_normalize_messy_location_and_aliases():
    from utils.location_parser import (
        apply_location_alias,
        is_country_only_location,
        is_province_only_location,
        normalize_messy_location,
    )

    assert normalize_messy_location("CalgaryCalgary") == "Calgary"
    assert normalize_messy_location("EloraEloraElora") == "Elora"
    assert normalize_messy_location("EtobicokeEtobicokeEtobicokeEtobicoke") == "Etobicoke"
    assert normalize_messy_location("Canada +") == "Canada"
    assert normalize_messy_location("Ontario, Canada +") == "Ontario, Canada"
    assert "Sainte-" in normalize_messy_location("Ste-Adèle")
    assert normalize_messy_location("Whitchurch–Stouffville") == "Whitchurch-Stouffville"

    assert apply_location_alias("Jane & Eglinton West") == "Toronto, ON"
    assert apply_location_alias("Ste-Adèle") == "Sainte-Adèle, QC"
    assert apply_location_alias("Valleyfield") == "Salaberry-de-Valleyfield, QC"
    assert apply_location_alias("Saanich, BC").startswith("Saanich,")
    assert apply_location_alias("Saanich BC").startswith("Saanich,")
    assert apply_location_alias("Ladner").startswith("Ladner,")
    assert apply_location_alias("Ladner BC").startswith("Ladner,")
    assert apply_location_alias("Montréal and surrounding area") == "Montreal, QC"
    assert apply_location_alias(
        "National Capital Region, occasional travel required within Ontario"
    ) == "Ottawa, ON"
    # Exact US-HQ aliases must not prefix-match a different same-named city.
    assert apply_location_alias("Peoria") == "Peoria, IL, USA"
    assert apply_location_alias("Peoria, AZ") is None
    assert apply_location_alias("Denver, NC") is None

    assert is_province_only_location("Ontario, Canada +") is True
    assert is_province_only_location("Ontario, Canada, CA") is True
    assert is_province_only_location("Must be based in Ontario.") is True
    assert is_province_only_location("across Newfoundland and Labrador") is True
    assert is_country_only_location("Canada +") is True


def test_ambiguous_st_catharines_uses_posting_and_employer():
    from utils.location_parser import ambiguous_city_for

    reviewers = ambiguous_city_for(
        "Sainte-Catherine, QC",
        "City of St. Catharines Call for Reviewers: St. Catharines Cultural Investment Program. "
        "Be an engaged member of the arts community in Ontario.",
    )
    assert reviewers["municipality"] == "St. Catharines"
    assert reviewers["province"] == "ON"

    pac = ambiguous_city_for(
        "Sainte-Catherine, QC",
        "FirstOntario Performing Arts Centre",
    )
    assert pac["province"] == "ON"

    quebec = ambiguous_city_for(
        "Sainte-Catherine, QC",
        "Clean Harbors Environmental Services, located in Ste. Catherine, QC",
    )
    assert quebec["municipality"] == "Sainte-Catherine"
    assert quebec["province"] == "QC"

    assert ambiguous_city_for("Toronto, ON", "offices in St. Catharines") is None


@pytest.mark.parametrize(
    "location, context, expected",
    [
        ("Kitchener, Waterloo", "", ("Waterloo", "ON")),
        ("Waterloo", "", ("Waterloo", "ON")),
        ("Waterloo, QC", "Kitchener-Waterloo Symphony", ("Waterloo", "ON")),
        ("Waterloo, QC", "", ("Waterloo", "QC")),
        ("Waterloo", "Festival near Granby", ("Waterloo", "QC")),
        ("York", "", ("Toronto", "ON")),
        ("York, PE", "Theatre Technician", ("Toronto", "ON")),
        ("120 Industry St, York", "FoodShare Toronto", ("Toronto", "ON")),
        ("1290 Weston Rd, York, ON M6M 4R3, Canada", "", ("Toronto", "ON")),
        ("York", "Charlottetown, PEI", ("York", "PE")),
        ("Hamilton", "", ("Hamilton", "ON")),
        ("Hamilton Township, ON", "Theatre Aquarius", ("Hamilton", "ON")),
        ("100 King St W, Hamilton, ON L8P 1A2", "", ("Hamilton", "ON")),
        ("Hamilton Township", "Farm near Cobourg, Northumberland County", ("Hamilton Township", "ON")),
        ("Hamilton, ON", "Contact Jane Harwood; offices in Baltimore, MD", ("Hamilton", "ON")),
    ],
)
def test_ambiguous_waterloo_york_and_hamilton(location, context, expected):
    from utils.location_parser import ambiguous_city_for

    choice = ambiguous_city_for(location, context)
    assert (choice["municipality"], choice["province"]) == expected


@pytest.mark.parametrize(
    "location", ["New York", "York Region", "North York, ON", "Waterloo Region", "Hamilton, PE"]
)
def test_ambiguous_groups_ignore_other_places(location):
    from utils.location_parser import ambiguous_city_for

    assert ambiguous_city_for(location, "") is None


def test_ambiguous_choice_keeps_street_in_geocode_query():
    from utils.location_parser import parse_address_with_geocodio

    with patch("utils.location_parser._geocode_with_geocodio", return_value=None) as geocode:
        result = parse_address_with_geocodio("120 Industry St, York")
    geocode.assert_called_once_with("120 Industry St, York, ON", allow_us=False, keep_street=True)
    assert (result["municipality"], result["province"]) == ("Toronto", "ON")

    with patch("utils.location_parser._geocode_with_geocodio", return_value=None) as geocode:
        parse_address_with_geocodio("York, PE")
    geocode.assert_called_once_with("Toronto, ON", allow_us=False, keep_street=True)


def test_ambiguous_choice_sends_street_to_geocodio_client():
    from utils import location_parser
    from utils.location_parser import parse_address_with_geocodio

    client = MagicMock()
    client.geocode.return_value = {"results": []}
    location_parser._geocode_cache.clear()
    with patch("utils.location_parser._get_geocodio_client", return_value=client):
        parse_address_with_geocodio("120 Industry St, York")
    client.geocode.assert_called_once_with("120 Industry St, York, ON, Canada")


@pytest.mark.parametrize(
    "location, default_province, expected",
    [
        ("Waterloo", "QC", ("Waterloo", "QC")),
        ("Waterloo", None, ("Waterloo", "ON")),
        ("York", "PE", ("York", "PE")),
        ("Waterloo", "BC", ("Waterloo", "ON")),
    ],
)
def test_ambiguous_fallback_uses_source_default_province(location, default_province, expected):
    from utils.location_parser import parse_address_with_geocodio

    with patch("utils.location_parser._geocode_with_geocodio", return_value=None):
        result = parse_address_with_geocodio(location, default_province=default_province)
    assert (result["municipality"], result["province"]) == expected


def test_ambiguous_choice_survives_geocodio_error():
    from utils.location_parser import parse_address_with_geocodio

    with patch("utils.location_parser._geocode_with_geocodio", side_effect=RuntimeError("boom")):
        result = parse_address_with_geocodio("Hamilton, ON")
    assert (result["municipality"], result["province"]) == ("Hamilton", "ON")


def test_ambiguous_choice_overrides_same_province_geocode_far_from_city():
    from utils.location_parser import parse_address_with_geocodio

    township = {
        "municipality": "Hamilton Township",
        "province": "ON",
        "lat": 44.091139,
        "lng": -78.282622,
        "geocode_accuracy_type": "place",
    }
    with patch("utils.location_parser._geocode_with_geocodio", return_value=township):
        result = parse_address_with_geocodio("Hamilton, ON")
    assert (result["municipality"], result["province"]) == ("Hamilton", "ON")
    assert round(result["lat"], 2) == 43.26


@pytest.mark.parametrize(
    "location, expected",
    [
        ("Location: Calgary", "Calgary"),
        ("Location: Toronto", "Toronto"),
        ("*** Location: Calgary ***", "Calgary"),
        ("*** Lieu: Montréal ***", "Montréal"),
        ("Calgary, CA-AB, CA", "Calgary, AB"),
        ("Fort McMurray, CA-AB, CA", "Fort McMurray, AB"),
        ("Delta, CA-BC, CA", "Delta, BC"),
        ("****** ÎLE DE MONTRÉAL ******", "ÎLE DE MONTRÉAL"),
    ],
)
def test_normalize_messy_location_job_board_formats(location, expected):
    from utils.location_parser import normalize_messy_location

    assert normalize_messy_location(location) == expected


@pytest.mark.parametrize(
    "location, expected",
    [
        ("****** ÎLE DE MONTRÉAL ******", "Montreal, QC"),
        ("Regional Municipality of Peel, ON, Canada +", "Brampton, ON"),
        (
            "Toronto/GTA ON. Virtual and In-person. Candidates should live in the GTA.",
            "Toronto, ON",
        ),
        ("1950 Grand Trunk, Local 110 (au 2e étage)", "Montreal, QC"),
    ],
)
def test_location_aliases_for_misgeocoded_regions(location, expected):
    from utils.location_parser import apply_location_alias

    assert apply_location_alias(location) == expected


def test_parse_address_overrides_sainte_catherine_when_posting_is_ontario():
    from utils.location_parser import parse_address_with_geocodio

    wrong = {
        "municipality": "Sainte-Catherine",
        "province": "QC",
        "lat": 45.400217,
        "lng": -73.548143,
        "geocode_accuracy_type": "place",
    }
    with patch("utils.location_parser._geocode_with_geocodio", return_value=dict(wrong)):
        result = parse_address_with_geocodio(
            "Sainte-Catherine, QC",
            context="FirstOntario Performing Arts Centre",
        )
    assert result["municipality"] == "St. Catharines"
    assert result["province"] == "ON"
    assert result["lat"] != wrong["lat"]


def test_default_province_qualifies_bare_city():
    """A single-province source qualifies a bare city so geocoding stays in-region."""
    from utils.location_parser import parse_address_with_geocodio

    captured = {}

    def fake_geocode(query, allow_us=False, keep_street=False):
        captured["query"] = query
        return {
            "municipality": "Lasalle",
            "province": "QC",
            "lat": 45.434481,
            "lng": -73.604358,
            "geocode_accuracy_type": "place",
        }

    with patch("utils.location_parser._geocode_with_geocodio", side_effect=fake_geocode):
        result = parse_address_with_geocodio("LaSalle", default_province="QC")
    assert captured["query"] == "LaSalle, QC"
    assert result["province"] == "QC"


def test_default_province_respects_explicit_province():
    """When the location already names a province, the source default is ignored."""
    from utils.location_parser import parse_address_with_geocodio

    captured = {}

    def fake_geocode(query, allow_us=False, keep_street=False):
        captured["query"] = query
        return {"municipality": "Ottawa", "province": "ON", "lat": 45.0, "lng": -75.0, "geocode_accuracy_type": "place"}

    with patch("utils.location_parser._geocode_with_geocodio", side_effect=fake_geocode):
        result = parse_address_with_geocodio("Ottawa, ON", default_province="QC")
    assert captured["query"] == "Ottawa, ON"
    assert result["province"] == "ON"


def test_extract_location_ignores_province_code_inside_a_word():
    """A 2-letter province code at the end of a longer word must not create a fake city.

    Regression: descriptions like "DESCRIPTION DE L'ORGANISATION …" or
    "… CARRIÈRE DANS …" produced "DESCRIPTI, ON" / "… DA, NS" because Pattern 0/0b
    matched "ON"/"NS" inside "organisatiON" / "daNS".
    """
    from utils.location_parser import _extract_explicit_location

    assert _extract_explicit_location("OPPORTUNITÉ DE CARRIÈRE DANS LE DOMAINE FUNÉRAIRE") is None
    assert _extract_explicit_location("Succès RH se positionne à l'avant-garde de la consultation") is None
    # Legit "City, Province" extraction still works, including inside parentheses.
    assert _extract_explicit_location("office in Toronto, ON") == "Toronto, ON"
    assert _extract_explicit_location("(Port Rowan, ON or elsewhere)") == "Port Rowan, ON"
    assert _extract_explicit_location("Hybrid – based in Halifax, Nova Scotia") == "Halifax, Nova Scotia"


def test_has_repeated_location_token():
    from utils.location_parser import has_repeated_location_token

    # Glued repeats are artifacts.
    assert has_repeated_location_token("EtobicokeEtobicokeEtobicokeEtobicoke") is True
    assert has_repeated_location_token("CalgaryCalgary") is True
    # Single names and space-separated forms are not treated as artifacts.
    assert has_repeated_location_token("Etobicoke") is False
    assert has_repeated_location_token("Toronto, ON") is False
    assert has_repeated_location_token("Etobicoke Etobicoke") is False
    assert has_repeated_location_token("Baden-Baden") is False
    assert has_repeated_location_token(None) is False
    assert has_repeated_location_token("") is False


def test_parse_province_only_canada_ca_and_saanich_alias():
    """Ontario,Canada,CA gets ON centroid; Saanich/Ladner must not become Buick."""
    from utils.location_parser import parse_address_with_geocodio

    on = parse_address_with_geocodio("Ontario, Canada, CA")
    assert on.get("province") == "ON"
    assert on.get("municipality") is None
    assert on.get("geocode_accuracy_type") == "state"
    assert on.get("lat") is not None

    # Geocodio historically returns Buick for bare Saanich/Ladner; aliases must
    # override the city name while keeping the anchored coords.
    fake = {
        "municipality": "Buick",
        "province": "BC",
        "lat": 48.456869,
        "lng": -123.471898,
        "geocode_accuracy_type": "place",
    }
    with patch("utils.location_parser._geocode_with_geocodio", return_value=dict(fake)):
        saanich = parse_address_with_geocodio("Saanich BC")
        ladner = parse_address_with_geocodio("Ladner BC")
    assert saanich.get("municipality") == "Saanich"
    assert saanich.get("province") == "BC"
    assert saanich.get("lat") == fake["lat"]
    assert ladner.get("municipality") == "Ladner"
    assert ladner.get("province") == "BC"


def test_is_remote_home_office_canada_wide():
    assert is_remote_location(
        "Home office (Canada-wide; priority given to candidates with a presence in British Columbia)"
    ) is True



def test_is_province_only_location():
    from utils.location_parser import is_province_only_location

    assert is_province_only_location("ON") is True
    assert is_province_only_location("Ontario") is True
    assert is_province_only_location("Ontario, Canada") is True
    assert is_province_only_location("NS, CA") is True
    assert is_province_only_location("Newfoundland and Labrador") is True
    assert is_province_only_location("Toronto, ON") is False
    assert is_province_only_location("Remote") is False
    # Quebec City is a real municipality name
    assert is_province_only_location("Quebec") is False
    assert is_province_only_location("Québec") is False


def test_geo_row_needs_city_geocode():
    from utils.location_parser import geo_row_needs_city_geocode

    # Remote-only: never needs city geocode
    assert (
        geo_row_needs_city_geocode(
            {"location": "Remote from anywhere in Canada", "municipality": None}
        )
        is False
    )
    # Province-only with province+coords filled: complete
    assert (
        geo_row_needs_city_geocode(
            {
                "location": "Ontario, Canada",
                "municipality": None,
                "province": "ON",
                "lat": 50.4,
                "lng": -86.0,
                "geocode_accuracy_type": "state",
            }
        )
        is False
    )
    # Province-only with province set but no coords: still complete (Geocodio skips these)
    assert (
        geo_row_needs_city_geocode(
            {
                "location": "ON",
                "municipality": None,
                "province": "ON",
                "lat": None,
                "lng": None,
                "geocode_accuracy_type": None,
            }
        )
        is False
    )
    # Province-only missing province code: needs fill
    assert (
        geo_row_needs_city_geocode(
            {
                "location": "Ontario",
                "municipality": None,
                "province": None,
                "lat": None,
                "lng": None,
                "geocode_accuracy_type": None,
            }
        )
        is True
    )
    # Normal city incomplete
    assert (
        geo_row_needs_city_geocode(
            {
                "location": "Toronto, ON",
                "municipality": "Toronto",
                "province": "ON",
                "lat": None,
                "lng": None,
                "geocode_accuracy_type": None,
            }
        )
        is True
    )

def test_is_hybrid_location():
    assert is_hybrid_location("Hybrid") is True
    assert is_hybrid_location("Flexible") is True
    assert is_hybrid_location("Toronto, ON") is False
    assert is_hybrid_location(None) is False
    assert is_hybrid_location("Remote and office") is True

def test_determine_work_type():
    # Hybrid keywords
    assert determine_work_type("Hybrid") == "hybrid"

    # Remote + specific location (city mentioned)
    assert determine_work_type("Remote", municipality="Toronto", province="ON") == "hybrid"

    # Remote + province only
    assert determine_work_type("Remote in Ontario", province="ON") == "remote"

    # Remote + no specific location
    assert determine_work_type("Remote") == "remote"

    # Office
    assert determine_work_type("Toronto, ON", municipality="Toronto") == "office"
    assert determine_work_type(None) == "office"

def test_extract_explicit_location_rejects_province_as_city():
    """Province-only strings must not become 'ON, ON' / 'Nova Scotia, Nova Scotia'."""
    assert _extract_explicit_location("ON") is None
    assert _extract_explicit_location("NB") is None
    assert _extract_explicit_location("NS") is None
    assert _extract_explicit_location("Nova Scotia") is None
    assert _extract_explicit_location("Ontario") is None
    assert _extract_explicit_location("Manitoba") is None
    # Quebec City is a real municipality name
    assert _extract_explicit_location("Québec, QC") == "Québec, QC"
    assert _extract_explicit_location("Quebec, QC") == "Quebec, QC"


def test_is_province_like_municipality():
    from utils.location_parser import is_province_like_municipality

    assert is_province_like_municipality("ON") is True
    assert is_province_like_municipality("NB") is True
    assert is_province_like_municipality("Ontario") is True
    assert is_province_like_municipality("Nova Scotia") is True
    assert is_province_like_municipality("SK") is True
    assert is_province_like_municipality("Quebec") is False
    assert is_province_like_municipality("Québec") is False
    assert is_province_like_municipality("Montreal") is False
    assert is_province_like_municipality(None) is False


def test_canonicalize_city_province_query():
    from utils.location_parser import _canonicalize_city_province_query

    assert _canonicalize_city_province_query("Montreal, Quebec") == "Montreal, QC"
    assert _canonicalize_city_province_query("Toronto, Ontario") == "Toronto, ON"
    assert _canonicalize_city_province_query("Halifax, Nova Scotia") == "Halifax, NS"
    assert _canonicalize_city_province_query("ON, ON") == "ON"
    assert _canonicalize_city_province_query("Nova Scotia, Nova Scotia") == "NS"
    assert _canonicalize_city_province_query("Ontario") == "ON"


@patch('utils.location_parser._get_geocodio_client')
def test_geocode_uses_province_codes_not_full_names(mock_get_client):
    """Geocodio mis-resolves 'Montreal, Quebec' to Quebec City; we must send QC."""
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client
    mock_result = {
        "address_components": {"city": "Montreal", "state": "QC", "country": "Canada"},
        "location": {"lat": 45.5, "lng": -73.6},
        "accuracy_type": "place",
    }
    mock_client.geocode.return_value = {"results": [mock_result]}

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("Montreal, Quebec")
    assert result["municipality"] == "Montreal"
    assert result["province"] == "QC"
    mock_client.geocode.assert_called_with("Montreal, QC, Canada")


@patch('utils.location_parser._get_geocodio_client')
def test_geocode_strips_province_code_as_municipality(mock_get_client):
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client
    mock_result = {
        "address_components": {"city": "ON", "state": "ON", "country": "Canada"},
        "location": {"lat": 50.0, "lng": -86.0},
        "accuracy_type": "state",
    }
    mock_client.geocode.return_value = {"results": [mock_result]}

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("Toronto, ON")
    assert result["municipality"] is None
    assert result["province"] == "ON"


def test_extract_explicit_location():
    # City, Province
    assert _extract_explicit_location("Toronto, ON") == "Toronto, ON"
    assert _extract_explicit_location("Montreal, Quebec") == "Montreal, Quebec"

    # Prepositions
    assert _extract_explicit_location("based in Halifax, Nova Scotia") == "Halifax, Nova Scotia"
    assert _extract_explicit_location("situé à Lévis, QC") == "Lévis, QC"

    # Parentheses
    # Pattern 0 matches inside parentheses
    assert _extract_explicit_location("Working from (Port Rowan, ON)") == "Port Rowan, ON"

    # Pattern 0b matches before parentheses if province exists
    assert _extract_explicit_location("Montreal (5151 de l'Assomption Boulevard), QC") == "Montreal, QC"

    # Complex cases
    assert _extract_explicit_location("Hybrid – based in Halifax, Nova Scotia") == "Halifax, Nova Scotia"

    # Accents and hyphens
    assert _extract_explicit_location("Saint-Jean-sur-Richelieu, QC") == "Saint-Jean-sur-Richelieu, QC"
    assert _extract_explicit_location("Pointe-Claire, Québec") == "Pointe-Claire, Québec"

    # Prepositions (French)
    assert _extract_explicit_location("situé à Montréal, QC") == "Montréal, QC"
    assert _extract_explicit_location("basé à Québec, QC") == "Québec, QC"

    # False positives / vague
    assert _extract_explicit_location("anywhere in Canada") is None
    assert _extract_explicit_location("Remote") is None
    assert _extract_explicit_location("Peel Region, Ontario") == "Peel Region, Ontario"

def test_extract_explicit_location_parentheses():
    assert _extract_explicit_location("Montreal (5151 de l'Assomption Boulevard), QC") == "Montreal, QC"
    assert _extract_explicit_location("Toronto (Downtown), ON") == "Toronto, ON"
    assert _extract_explicit_location("Working from (Port Rowan, ON)") == "Port Rowan, ON"

def test_extract_explicit_location_no_province_suffix():
    # Test Pattern 2b: preposition + city + (if/or/...) and province exists elsewhere
    assert _extract_explicit_location("office in Ottawa if desired, Ontario") == "Ottawa, Ontario"
    assert _extract_explicit_location("based in Vancouver or anywhere in BC") == "Vancouver, BC"
    assert (
        _extract_explicit_location(
            "Role based in Hamilton supporting projects across Ontario."
        )
        == "Hamilton, Ontario"
    )


def test_extract_explicit_location_rejects_sentence_spanning_junk():
    assert (
        _extract_explicit_location(
            "This position is based in Canada. We work with partners across Ontario."
        )
        is None
    )
    assert (
        _extract_explicit_location(
            "We are based in Remote Canada; team members live in Nova Scotia and Ontario."
        )
        is None
    )
    # Valid city must still not adopt a province from a later sentence.
    assert (
        _extract_explicit_location(
            "This position is based in Calgary. We work with partners across Ontario."
        )
        is None
    )
    assert (
        _extract_explicit_location(
            "Role based in Hamilton supporting projects across Ontario."
        )
        == "Hamilton, Ontario"
    )
    assert (
        _extract_explicit_location(
            "Based in Hamilton supporting projects across Ontario."
        )
        == "Hamilton, Ontario"
    )


def test_extract_explicit_location_ignores_us_pe_license():
    assert _extract_explicit_location("P.Eng. license is required.US PE license may be required") is None
    assert _extract_explicit_location("US PE license may be required") is None


def test_is_valid_city_name():
    from utils.location_parser import _extract_explicit_location
    # This is internal, but we can test it via _extract_explicit_location if we find patterns
    assert _extract_explicit_location("Remote in Toronto, ON") == "Toronto, ON"
    # "remote" (lowercase) shouldn't be extracted as a city even if it's before a province
    assert _extract_explicit_location("remote, ON") is None

def test_clean_location_for_geocoding():
    assert _clean_location_for_geocoding("Toronto, ON, Canada") == "Toronto, ON"
    assert _clean_location_for_geocoding("Remote - Toronto") == "Toronto"
    assert _clean_location_for_geocoding("Hybrid in person at Toronto") == "Hybrid at Toronto"
    assert _clean_location_for_geocoding("Various locations in Ontario") == "in Ontario"
    assert _clean_location_for_geocoding("Work from home in Montreal") == "in Montreal"

def test_parse_address_with_geocodio_remote_only():
    # Should skip geocoding if remote-only and no explicit location
    with patch('utils.location_parser._get_geocodio_client') as mock_client:
        result = parse_address_with_geocodio("Remote")
        assert result["municipality"] is None
        mock_client.assert_not_called()

@patch('utils.location_parser._geocode_with_geocodio_uncached')
def test_parse_address_with_geocodio_caching(mock_geocode):
    mock_geocode.return_value = {"municipality": "Toronto", "province": "ON"}

    # First call
    parse_address_with_geocodio("Toronto, ON")
    # Second call (should be cached)
    parse_address_with_geocodio("Toronto, ON")

    assert mock_geocode.call_count == 1

@patch('utils.location_parser._get_geocodio_client')
def test_geocode_with_geocodio_uncached_success(mock_get_client):
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client

    # Mock response
    mock_result = {
        "address_components": {"city": "Toronto", "state": "ON", "country": "Canada"},
        "location": {"lat": 43.65, "lng": -79.38},
        "accuracy_type": "rooftop"
    }
    mock_client.geocode.return_value = {"results": [mock_result]}

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("Toronto, ON")

    assert result["municipality"] == "Toronto"
    assert result["province"] == "ON"
    assert result["lat"] == 43.65


@patch('utils.location_parser._get_geocodio_client')
def test_geocode_normalizes_full_province_name(mock_get_client):
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client

    mock_result = {
        "address_components": {
            "city": "Montreal",
            "state": "Quebec",
            "country": "Canada",
        },
        "location": {"lat": 45.5, "lng": -73.6},
        "accuracy_type": "place",
    }
    mock_client.geocode.return_value = {"results": [mock_result]}

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("Montreal, Quebec")
    assert result["municipality"] == "Montreal"
    assert result["province"] == "QC"


@patch('utils.location_parser._get_geocodio_client')
def test_geocode_reads_state_province_from_client_model(mock_get_client):
    """geocodio Python client uses AddressComponents.state_province, not state."""
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client

    ac = MagicMock()
    ac.city = "Boucherville"
    ac.town = None
    ac.village = None
    ac.state = None
    ac.province = None
    ac.state_province = "QC"
    ac.country = "CA"
    ac.country_code = None

    result_obj = MagicMock()
    result_obj.address_components = ac
    result_obj.location = MagicMock(lat=45.59, lng=-73.41)
    result_obj.accuracy_type = "place"

    response = MagicMock()
    response.results = [result_obj]
    mock_client.geocode.return_value = response

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("Boucherville")
    assert result["municipality"] == "Boucherville"
    assert result["province"] == "QC"


@patch('utils.location_parser._get_geocodio_client')
def test_geocode_with_geocodio_uncached_non_canadian(mock_get_client):
    mock_client = MagicMock()
    mock_get_client.return_value = mock_client

    mock_result = {
        "address_components": {"city": "New York", "state": "NY", "country": "US"},
        "location": {"lat": 40.71, "lng": -74.00},
        "accuracy_type": "rooftop"
    }
    mock_client.geocode.return_value = {"results": [mock_result]}

    from utils.location_parser import _geocode_with_geocodio_uncached
    result = _geocode_with_geocodio_uncached("New York, NY")
    assert result is None


# ── Work type from posting text (cases from reviewed postings) ──────────────

def test_work_type_from_text_reviewed_cases():
    # NABORS: hybrid support position, mostly in person
    assert work_type_from_text(
        "NOTE: ** This will be a hybrid support position, but work will mostly be in person"
    ) == "hybrid"
    # RCP: remote for meal planning, on-site Mondays
    assert work_type_from_text(
        "Remote for meal planning. Mondays: 8-10 hours on-site, covering lunch and dinner"
    ) == "hybrid"
    # IDS board: one meeting online, one onsite
    assert work_type_from_text(
        "One Finance Committee meeting per month, held online. One Board meeting "
        "per month, held onsite in North Vancouver."
    ) == "hybrid"
    # Distributed team in BC, with travel to remote locations
    assert work_type_from_text(
        "Work remotely from a home base in British Columbia as part of a distributed team. "
        "Extended travel, small-aircraft or boat travel, remote locations."
    ) == "remote"


def test_work_type_from_text_french():
    assert work_type_from_text("Mode de travail hybride, présence au bureau 3 jours") == "hybrid"
    assert work_type_from_text("Possibilité de télétravail après la probation") == "hybrid"
    assert work_type_from_text("Poste en télétravail, partout au Québec") == "remote"
    assert work_type_from_text("Aucun télétravail possible. En présentiel.") is None


def test_work_type_from_text_clear_remote():
    assert work_type_from_text("This position is fully remote within Canada.") == "remote"
    assert work_type_from_text("#LI-Remote - This is a remote position") == "remote"
    assert work_type_from_text("Fully remote, but must work on-site two days a month") == "hybrid"


def test_work_type_from_text_remote_as_option_is_hybrid():
    assert work_type_from_text("Flexible work arrangements including remote work options.") == "hybrid"
    assert work_type_from_text("Kinetic offers flexibility to work from home.") == "hybrid"
    assert work_type_from_text("Occasional remote work from home as needed.") == "hybrid"


def test_work_type_from_text_ignores_remote_places_and_tools():
    assert work_type_from_text("Serving remote communities across northern Manitoba.") is None
    assert work_type_from_text("Experience with remote sensing and GIS.") is None
    assert work_type_from_text("Fieldwork in remote locations by boat.") is None
    assert work_type_from_text("Hybrid vehicles in the fleet.") is None


def test_work_type_from_text_negations():
    assert work_type_from_text(
        "Waterloo, in-person (this role does not qualify for hybrid or remote work)"
    ) is None
    assert work_type_from_text("Remote work is not available for this role.") is None
    assert work_type_from_text("This role doesn't qualify for remote work.") is None


def test_work_type_from_text_empty():
    assert work_type_from_text("") is None
    assert work_type_from_text(None) is None
    assert work_type_from_text("Coordinate weekly youth programs in Montréal.") is None


def test_backfill_work_type_changes_only_office_jobs():
    from scripts.backfill_work_type import planned_changes

    jobs = [
        {"id": "a", "work_type": "office", "is_sse": True, "description": "Hybrid, 2 days in office"},
        {"id": "b", "work_type": "office", "is_sse": False, "description": "On site in Laval"},
        {"id": "c", "work_type": "remote", "is_sse": True, "description": "Hybrid model"},
    ]
    [change] = planned_changes(jobs)
    assert (change["id"], change["work_type"], change["is_sse"]) == ("a", "hybrid", True)
    assert change["evidence"] == "Hybrid"


def test_work_type_from_text_review_round_one():
    """Cases from the REVIEW.md pass on this change."""
    for text in [
        "Coordinate the program from our office; travel to remote First Nations communities.",
        "Work from home is not permitted for this role.",
        "Remote work is not supported for this position.",
        "This role doesn’t qualify for remote work.",
        "Le télétravail n’est pas possible pour ce poste.",
        "Ce poste ne permet pas le télétravail.",
        "Remote work experience is an asset.",
        "Familiarity with tools that support remote work (Zoom, Slack).",
        "Some of the week will involve home visits to clients.",
    ]:
        assert work_type_from_text(text) is None, text
    assert work_type_from_text("This is a hybrid role. Fully remote work is not available.") == "hybrid"
    assert work_type_from_text(
        "Hybrid: 3 days per week in office. This is not a fully remote position."
    ) == "hybrid"
    assert work_type_from_text("We follow a hybrid model with 2 days in the office.") == "hybrid"
    assert work_type_from_text("Analyst (Remote)") == "remote"
    assert work_type_from_text("Program Coordinator - Remote") == "remote"


def test_backfill_work_type_writes_every_change_to_csv(tmp_path):
    import csv

    from scripts.backfill_work_type import planned_changes, write_csv

    changes = planned_changes([
        {"id": "a", "work_type": "office", "job_title": "Analyst",
         "description": "This is a remote position."},
    ])
    path = tmp_path / "changes.csv"
    write_csv(changes, path)
    [row] = list(csv.DictReader(path.open()))
    assert row == {"id": "a", "job_title": "Analyst", "organization": "", "old_work_type": "office",
                   "work_type": "remote", "evidence": "is a remote position"}


def test_work_type_from_text_coderabbit_round_one():
    """Cases from CodeRabbit's review of this change."""
    assert work_type_from_text("Experience working remotely is required.") is None
    assert work_type_from_text(
        "<p>This role does <strong>not</strong> qualify for <em>hybrid or remote work</em>.</p>"
    ) is None
    # Saved descriptions have their line breaks flattened.
    assert work_type_from_text("Remote work is not available Hybrid schedule: 2 days") == "hybrid"
    assert work_type_from_text("Remote work is not available\nHybrid schedule: 2 days") == "hybrid"
    assert work_type_from_text("This position is fully remote. No on-site work is required.") == "remote"
    assert work_type_from_text("Not eligible for hybrid or work from home.") is None


def test_backfill_work_type_records_only_applied_rows(tmp_path, monkeypatch):
    import csv
    from unittest.mock import MagicMock

    import scripts.backfill_work_type as bf

    jobs = [
        {"id": "a", "work_type": "office", "is_sse": False,
         "description": "This is a remote position."},
        {"id": "b", "work_type": "office", "is_sse": False,
         "description": "Hybrid, 2 days in office."},
    ]
    monkeypatch.setattr(bf, "fetch_all_rows", lambda *_a, **_k: jobs)
    db = MagicMock()
    chain = db.table.return_value.update.return_value.eq.return_value.eq.return_value
    chain.execute.side_effect = [MagicMock(data=[{"id": "a"}]), MagicMock(data=[])]
    monkeypatch.setattr(bf, "supabase", db)
    monkeypatch.setattr("sys.argv", ["x", "--write", "--csv", str(tmp_path / "c.csv")])

    bf.main()

    rows = list(csv.DictReader((tmp_path / "c_applied.csv").open()))
    assert [(r["id"], r["old_work_type"]) for r in rows] == [("a", "office")]


def test_backfill_work_type_keeps_applied_rows_when_an_update_fails(tmp_path, monkeypatch):
    import csv
    from unittest.mock import MagicMock

    import pytest

    import scripts.backfill_work_type as bf

    jobs = [
        {"id": "a", "work_type": "office", "is_sse": False,
         "description": "This is a remote position."},
        {"id": "b", "work_type": "office", "is_sse": False,
         "description": "Hybrid, 2 days in office."},
    ]
    monkeypatch.setattr(bf, "fetch_all_rows", lambda *_a, **_k: jobs)
    db = MagicMock()
    chain = db.table.return_value.update.return_value.eq.return_value.eq.return_value
    chain.execute.side_effect = [MagicMock(data=[{"id": "a"}]), RuntimeError("connection lost")]
    monkeypatch.setattr(bf, "supabase", db)
    monkeypatch.setattr("sys.argv", ["x", "--write", "--csv", str(tmp_path / "c.csv")])

    with pytest.raises(RuntimeError):
        bf.main()

    rows = list(csv.DictReader((tmp_path / "c_applied.csv").open()))
    assert [r["id"] for r in rows] == ["a"]
