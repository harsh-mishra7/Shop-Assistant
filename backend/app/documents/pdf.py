"""Reading text out of an uploaded PDF and cutting it into passages. No model is involved."""

import io
import re

from pypdf import PdfReader

from app.errors import ApiError

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 50
MAX_DOCUMENTS = 10
PASSAGE_WORDS = 300


def extract_pages(content: bytes) -> list[str]:
    """Returns the text of each page. Raises ApiError with the reason if the file is not acceptable."""
    if len(content) > MAX_BYTES:
        raise ApiError(422, "too_large", "The file is larger than 5 MB.")
    if not content.startswith(b"%PDF-"):  # the real type, from the first bytes, not from the name
        raise ApiError(422, "not_pdf", "Only PDF files can be uploaded.")
    try:
        reader = PdfReader(io.BytesIO(content))
        if reader.is_encrypted:
            raise ApiError(422, "not_pdf", "This PDF is password-protected and cannot be read.")
        if len(reader.pages) > MAX_PAGES:
            raise ApiError(422, "too_many_pages", "The PDF has more than 50 pages.")
        pages = [
            re.sub(r"[ \t\r\f\v]+", " ", page.extract_text() or "").replace("\x00", "").strip()
            for page in reader.pages
        ]
    except ApiError:
        raise
    except Exception:
        raise ApiError(422, "not_pdf", "This file could not be read as a PDF.")
    if not pages:
        raise ApiError(422, "not_pdf", "This PDF has no pages.")
    if sum(len(re.sub(r"\s", "", page)) for page in pages) < max(100, 20 * len(pages)):
        raise ApiError(
            422,
            "scanned_pdf",
            "This PDF contains no readable text. It looks like a scan made of "
            "images. Please upload a PDF with real text.",
        )
    return pages


def split_passages(pages: list[str]) -> list[tuple[int, int, str]]:
    """(page number, position on the page, text), about 300 words each. A passage never crosses a page."""
    passages = []
    for number, text in enumerate(pages, start=1):
        words = text.split()
        chunks = [words[i : i + PASSAGE_WORDS] for i in range(0, len(words), PASSAGE_WORDS)]
        if len(chunks) > 1 and len(chunks[-1]) < 60:  # do not leave a tiny tail by itself
            chunks[-2].extend(chunks.pop())
        passages += [(number, position, " ".join(chunk)) for position, chunk in enumerate(chunks)]
    return passages
