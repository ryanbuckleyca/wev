"""URL utilities for job listing deduplication and comparison."""

from urllib.parse import urlparse


def normalize_listing_url(url: str | None) -> str:
    """Return canonical form for DB/comparison (stripped, no trailing slash)."""
    url = (url or "").strip()
    return url.rstrip("/") if url else ""


def listings_base_for_log(url: str | None) -> str:
    """Listings page for the page header: origin + path, ending in ``...``.

    Query/fragment are dropped; a trailing slash on the path is dropped before
    appending ``...``.

    ``https://macommunaute.ca/emplois/?page=3`` → ``https://macommunaute.ca/emplois...``
    ``https://www.idealist.org/en/nonprofit-job`` → ``https://www.idealist.org/en/nonprofit-job...``
    """
    if not isinstance(url, str):
        return "unknown site"
    raw = url.strip()
    if not raw:
        return "unknown site"
    parsed = urlparse(raw)
    if parsed.scheme and parsed.netloc:
        path = (parsed.path or "").rstrip("/")
        return f"{parsed.scheme}://{parsed.netloc}{path}..."
    path = raw.split("?", 1)[0].rstrip("/")
    return f"{path}..." if path else "unknown site"


def short_listing_url_for_log(url: str | None) -> str:
    """Final path segment only — the unique job id part under the listings base.

    ``https://macommunaute.ca/emplois/foo-123/`` → ``/foo-123/``
    ``https://www.idealist.org/en/nonprofit-job/c27b5def-…-brampton``
      → ``/c27b5def-…-brampton``
    """
    if not isinstance(url, str):
        return "/"
    raw = url.strip()
    if not raw:
        return "/"
    try:
        parsed = urlparse(raw)
    except ValueError:
        # Malformed URLs (e.g. bad IPv6 brackets) must not abort log formatting
        # in _process_record before duplicate checks on later records.
        parsed = None
    if parsed is not None and parsed.scheme and parsed.netloc:
        path = parsed.path or "/"
    else:
        path = raw.split("?", 1)[0]
    path = path or "/"
    trailing_slash = path.endswith("/") and path != "/"
    parts = [part for part in path.split("/") if part]
    if not parts:
        return "/"
    last = parts[-1]
    return f"/{last}/" if trailing_slash else f"/{last}"


def add_url_dedup_variants(url: str | None, url_set: set[str]) -> None:
    """Add canonical form and trailing-slash variant to a set for deduplication.

    Normalizes to base form first (strips all trailing slashes), then adds both
    base and base+"/" so in-memory checks catch listings regardless of slash form
    (e.g. .../job, .../job/, or .../job///).
    """
    base = normalize_listing_url(url)
    if not base:
        return
    url_set.add(base)
    url_set.add(base + "/")


def get_listing_url_variant(url: str | None) -> str:
    """Return the trailing-slash variant of a URL (with slash if absent, without if present).

    Used for fallback DB lookup when exact match fails.
    """
    url = (url or "").strip()
    if not url:
        return ""
    return url.rstrip("/") if url.endswith("/") else url + "/"
