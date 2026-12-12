"""Files attached to job postings: read PDF text, and keep a copy of each file.

Some employers post the job description only as an attached PDF or image. The
scraper reads a PDF's text into the description; images are not read. Every
attachment fetched is kept, so a person reviewing a held or thin posting can
open the original:

* locally under ``ATTACHMENTS_DIR`` (default ``wev-scraper/data/attachments``),
* and in the Cloudflare R2 bucket ``wev-job-images`` when the R2 credentials
  (``R2_ACCOUNT_ID``, ``R2_ACCESS_KEY_ID``, ``R2_SECRET_ACCESS_KEY``) are set.

Keeping is best effort: a failed write is logged and never stops a scrape.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
from pathlib import Path
from urllib.parse import unquote, urlparse

from utils.log import scraper_log

MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
PDF_MAX_PAGES = 50
PDF_MAX_CHARS = 200_000
R2_BUCKET = "wev-job-images"
R2_PREFIX = "job-attachments"

_DEFAULT_DIR = Path(__file__).resolve().parent.parent / "data" / "attachments"
_ATTACHMENT_EXT_RE = re.compile(r"\.(pdf|png|jpe?g|gif|webp|docx?)$", re.IGNORECASE)
_PDF_CONTENT_TYPES = {"application/pdf"}
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._-]+")


def attachment_kind(url: str) -> str | None:
    """'pdf', 'image' or 'document' from the URL's file extension, else None."""
    path = unquote(urlparse(url or "").path)
    match = _ATTACHMENT_EXT_RE.search(path)
    if not match:
        return None
    ext = match.group(1).lower()
    if ext == "pdf":
        return "pdf"
    if ext.startswith("doc"):
        return "document"
    return "image"


def bounded_pdf_text(reader, max_pages: int = PDF_MAX_PAGES, max_chars: int = PDF_MAX_CHARS) -> str | None:
    """Text of a pypdf reader's first pages, capped; None when it has no text
    (for example a scanned PDF)."""
    parts = []
    total = 0
    truncated = False
    for page in reader.pages[:max_pages]:
        page_text = page.extract_text() or ""
        if not page_text:
            continue
        remaining = max_chars - total
        if len(page_text) > remaining:
            parts.append(page_text[:remaining])
            truncated = True
            break
        parts.append(page_text)
        total += len(page_text)
        if total >= max_chars:
            truncated = True
            break
    text = "\n".join(parts).strip()
    if not text:
        return None
    if truncated or len(reader.pages) > max_pages:
        text = f"{text}\n\n[truncated: description exceeded PDF extraction limits]"
    return text


def pdf_text(data: bytes) -> str | None:
    """Text of a PDF file, or None when it is not a readable PDF or has no text."""
    if not data or not data.lstrip().startswith(b"%PDF"):
        return None
    from pypdf import PdfReader

    try:
        return bounded_pdf_text(PdfReader(io.BytesIO(data)))
    except Exception as e:  # noqa: BLE001 - best effort; pypdf raises many kinds
        scraper_log(f"Attachment PDF could not be read: {type(e).__name__}: {e}")
        return None


def is_pdf_response(content_type: str | None, data: bytes) -> bool:
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    return ctype in _PDF_CONTENT_TYPES or data.lstrip().startswith(b"%PDF")


def storage_key(source_name: str, listing_url: str, file_url: str) -> str:
    """Where an attachment is kept: one folder per posting; the file's own
    name, prefixed with a hash of its URL so two files with the same name
    (e.g. /2026/01/poste.pdf and /2026/02/poste.pdf) are both kept."""
    source = _SAFE_NAME_RE.sub("-", (source_name or "source").lower()).strip("-") or "source"
    posting = hashlib.sha1((listing_url or "").encode()).hexdigest()[:12]
    name = os.path.basename(unquote(urlparse(file_url or "").path)) or "attachment"
    name = _SAFE_NAME_RE.sub("_", name).strip("_") or "attachment"
    file_id = hashlib.sha1((file_url or "").encode()).hexdigest()[:8]
    return f"{source}/{posting}/{file_id}_{name}"


def attachments_dir() -> Path:
    return Path(os.environ.get("ATTACHMENTS_DIR") or _DEFAULT_DIR)


def _r2_client():
    """An S3 client for R2, or None when R2 is not configured."""
    account = os.environ.get("R2_ACCOUNT_ID")
    key_id = os.environ.get("R2_ACCESS_KEY_ID")
    secret = os.environ.get("R2_SECRET_ACCESS_KEY")
    if not (account and key_id and secret):
        return None
    import boto3

    return boto3.client(
        "s3",
        endpoint_url=f"https://{account}.r2.cloudflarestorage.com",
        aws_access_key_id=key_id,
        aws_secret_access_key=secret,
        region_name="auto",
    )


def keep_attachment(data: bytes, key: str, content_type: str | None) -> dict:
    """Save a copy locally and in R2. Returns where it was kept."""
    kept: dict = {}
    try:
        path = attachments_dir() / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        kept["local"] = str(path)
    except OSError as e:
        scraper_log(f"Attachment not saved locally ({key}): {e}")
    try:
        client = _r2_client()
        if client is not None:
            r2_key = f"{R2_PREFIX}/{key}"
            client.put_object(
                Bucket=R2_BUCKET,
                Key=r2_key,
                Body=data,
                ContentType=content_type or "application/octet-stream",
            )
            kept["r2"] = f"{R2_BUCKET}/{r2_key}"
    except Exception as e:  # noqa: BLE001 - keeping a copy must never stop a scrape
        scraper_log(f"Attachment not saved to R2 ({key}): {type(e).__name__}: {e}")
    return kept
