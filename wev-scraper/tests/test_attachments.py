"""Tests for job-posting attachments: reading PDFs and keeping copies."""

import re
from unittest.mock import MagicMock

import pytest

import utils.attachments as attachments
from scrapers.macommunaute import MaCommunauteScraper
from utils.attachments import attachment_kind, keep_attachment, pdf_text, storage_key

_PDF = b"%PDF-1.4 fake"
_DETAILS_ONLY = (
    "DP_Adjoint _Administratif Domaine: Administration et gestion 32-40 heures / "
    "semaine Jour, Temps plein Emploi Permanent En présentiel"
)
_DESCRIPTION = "Vous soutiendrez la direction dans la gestion administrative. " * 5


class _Page:
    def __init__(self, text):
        self.extract_text = lambda: text


class _Reader:
    def __init__(self, pages):
        self.pages = [_Page(p) for p in pages]


def test_attachment_kind_reads_the_extension():
    assert attachment_kind("https://macommunaute.ca/wp-content/uploads/DP_Adjoint.PDF") == "pdf"
    assert attachment_kind("https://x.ca/a/affiche.jpg?ver=2") == "image"
    assert attachment_kind("https://x.ca/poste.docx") == "document"
    assert attachment_kind("https://x.ca/emplois/poste-123") is None


def test_pdf_text_reads_text_and_rejects_non_pdfs(monkeypatch):
    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", lambda _f: _Reader(["Tâches", "", "Exigences"]))
    assert pdf_text(_PDF) == "Tâches\nExigences"
    assert pdf_text(b"<html>") is None
    assert pdf_text(b"") is None


def test_pdf_text_is_none_for_a_scanned_pdf(monkeypatch):
    import pypdf

    monkeypatch.setattr(pypdf, "PdfReader", lambda _f: _Reader(["", ""]))
    assert pdf_text(_PDF) is None


def test_storage_key_is_one_folder_per_posting():
    key = storage_key(
        "Ma Communauté (emplois)",
        "https://macommunaute.ca/emplois/adjoint-1324209",
        "https://macommunaute.ca/wp-content/uploads/DP%20Adjoint%20(1).pdf",
    )
    source, posting, name = key.split("/")
    assert source == "ma-communaut-emplois"
    assert len(posting) == 12
    assert re.fullmatch(r"[0-9a-f]{8}_DP_Adjoint_1_\.pdf", name)
    other = storage_key("Ma Communauté (emplois)", "https://macommunaute.ca/emplois/x-1", "https://x/a.pdf")
    assert other.split("/")[1] != posting


def test_keep_attachment_saves_locally_without_r2(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(attachments, "_r2_client", lambda: None)
    kept = keep_attachment(_PDF, "board/abc/file.pdf", "application/pdf")
    assert kept == {"local": str(tmp_path / "board/abc/file.pdf")}
    assert (tmp_path / "board/abc/file.pdf").read_bytes() == _PDF


def test_keep_attachment_uploads_to_r2_when_configured(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    client = MagicMock()
    monkeypatch.setattr(attachments, "_r2_client", lambda: client)
    kept = keep_attachment(_PDF, "board/abc/file.pdf", "application/pdf")
    assert kept["r2"] == "wev-job-images/job-attachments/board/abc/file.pdf"
    client.put_object.assert_called_once()
    assert client.put_object.call_args.kwargs["Key"] == "job-attachments/board/abc/file.pdf"


def test_keep_attachment_never_raises_when_r2_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    client = MagicMock()
    client.put_object.side_effect = RuntimeError("denied")
    monkeypatch.setattr(attachments, "_r2_client", lambda: client)
    kept = keep_attachment(_PDF, "board/abc/file.pdf", "application/pdf")
    assert "r2" not in kept and "local" in kept


# ── Ma Communauté ────────────────────────────────────────────────────────────


class _Loc:
    def __init__(self, items=None, text=None, attr=None):
        self._items = items or []
        self._text = text
        self._attr = attr or {}
        self.first = self

    def count(self):
        return 1 if (self._text is not None or self._items) else 0

    def inner_text(self):
        return self._text

    def all(self):
        return self._items

    def get_attribute(self, name):
        return self._attr.get(name)


class _Content(_Loc):
    def __init__(self, text, hrefs=(), srcs=()):
        super().__init__(text=text)
        self._links = [_Loc(attr={"href": h}) for h in hrefs]
        self._images = [_Loc(attr={"src": s}) for s in srcs]

    def locator(self, sel):
        return _Loc(items=self._links if sel == "a[href]" else self._images)


class _Response:
    def __init__(self, body, ctype="application/pdf", status=200):
        self.ok = status < 400
        self.status = status
        self.headers = {"content-type": ctype}
        self._body = body
        self.disposed = False

    def dispose(self):
        self.disposed = True

    def body(self):
        return self._body


class _JobPage:
    url = "https://macommunaute.ca/emplois/adjoint-1324209"

    def __init__(self, content, responses):
        self._content = content
        self.request = MagicMock()
        self.request.get.side_effect = lambda url, **_: responses[url]

    def locator(self, sel):
        return self._content if sel == ".post-content" else _Loc()


@pytest.fixture
def scraper(tmp_path, monkeypatch):
    monkeypatch.setenv("ATTACHMENTS_DIR", str(tmp_path))
    monkeypatch.setattr(attachments, "_r2_client", lambda: None)
    return MaCommunauteScraper({"id": "s", "name": "Ma Communauté", "url": "https://macommunaute.ca/emplois/"})


def test_macommunaute_reads_attached_pdf_into_description(scraper, monkeypatch):
    monkeypatch.setattr("scrapers.macommunaute.pdf_text", lambda _d: _DESCRIPTION)
    pdf = "https://macommunaute.ca/wp-content/uploads/DP_Adjoint.pdf"
    page = _JobPage(_Content(_DETAILS_ONLY, hrefs=["/wp-content/uploads/DP_Adjoint.pdf"]), {pdf: _Response(_PDF)})

    text = scraper.extract_description(page, {"listing_url": page.url})

    assert text == f"{_DESCRIPTION}\n\n{_DETAILS_ONLY}"
    [entry] = scraper._attachments
    assert entry["url"] == pdf and entry["status"] == "read" and "local" in entry


def test_macommunaute_keeps_image_only_when_page_is_thin(scraper):
    img = "https://macommunaute.ca/wp-content/uploads/affiche.jpg"
    responses = {img: _Response(b"\xff\xd8jpeg", ctype="image/jpeg")}

    thin = _JobPage(_Content(_DETAILS_ONLY, srcs=[img]), responses)
    assert scraper.extract_description(thin, {}) == _DETAILS_ONLY
    assert [a["status"] for a in scraper._attachments] == ["kept"]

    full = _JobPage(_Content(_DESCRIPTION, srcs=[img]), responses)
    scraper.extract_description(full, {})
    assert scraper._attachments == []


def test_macommunaute_does_not_fetch_other_hosts(scraper):
    page = _JobPage(_Content(_DETAILS_ONLY, hrefs=["https://employer.example.org/poste.pdf"]), {})
    scraper.extract_description(page, {})
    assert scraper._attachments == [
        {"url": "https://employer.example.org/poste.pdf", "kind": "pdf", "status": "not_fetched_other_host"}
    ]
    page.request.get.assert_not_called()


def test_macommunaute_puts_attachments_in_job_extra(scraper, monkeypatch):
    captured = {}
    monkeypatch.setattr("scrapers.base.normalize_job_data", lambda raw: captured.setdefault("raw", raw))
    scraper._attachments = [{"url": "u", "status": "kept"}]
    scraper.create_job_dict(job_title="T", description="d")
    assert captured["raw"]["extra"] == {"attachments": [{"url": "u", "status": "kept"}]}
    assert scraper._attachments == []


def test_r2_client_needs_all_three_keys(monkeypatch):
    for k in ("R2_ACCOUNT_ID", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"):
        monkeypatch.delenv(k, raising=False)
    assert attachments._r2_client() is None


# ── CodeRabbit round 1 ───────────────────────────────────────────────────────


def test_pdf_text_survives_parser_limit_errors(monkeypatch):
    import pypdf
    from pypdf.errors import LimitReachedError

    def boom(_f):
        raise LimitReachedError("decompression limit")

    monkeypatch.setattr(pypdf, "PdfReader", boom)
    assert pdf_text(_PDF) is None


def test_storage_key_keeps_two_files_with_the_same_name():
    a = storage_key("B", "https://x/emplois/1", "https://macommunaute.ca/2026/01/poste.pdf")
    b = storage_key("B", "https://x/emplois/1", "https://macommunaute.ca/2026/02/poste.pdf")
    assert a != b and a.endswith("_poste.pdf") and b.endswith("_poste.pdf")
    assert a == storage_key("B", "https://x/emplois/1", "https://macommunaute.ca/2026/01/poste.pdf")


def test_macommunaute_pdf_text_is_not_cut_with_the_details_block(scraper, monkeypatch):
    from utils.job_quality import review_hold_reason

    pdf_body = "Vous soutiendrez la direction et coordonnerez les dossiers administratifs. " * 2
    assert 140 < len(pdf_body) < 400
    monkeypatch.setattr("scrapers.macommunaute.pdf_text", lambda _d: pdf_body.strip())
    pdf = "https://macommunaute.ca/wp-content/uploads/DP_Adjoint.pdf"
    page = _JobPage(_Content(_DETAILS_ONLY, hrefs=[pdf]), {pdf: _Response(_PDF)})

    text = scraper.extract_description(page, {"listing_url": page.url})
    assert review_hold_reason({"description": text}) is None


def test_macommunaute_disposes_every_attachment_response(scraper):
    ok = "https://macommunaute.ca/wp-content/uploads/a.pdf"
    missing = "https://macommunaute.ca/wp-content/uploads/b.pdf"
    responses = {ok: _Response(b"not a pdf", ctype="application/octet-stream"),
                 missing: _Response(b"", status=404)}
    page = _JobPage(_Content(_DETAILS_ONLY, hrefs=[ok, missing]), responses)
    scraper.extract_description(page, {})
    assert [a["status"] for a in scraper._attachments] == ["kept", "http_404"]
    assert all(r.disposed for r in responses.values())
