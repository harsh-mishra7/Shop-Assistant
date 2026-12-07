"""Reading text out of an uploaded PDF and cutting it into passages. No model is involved."""

import io
import re

from pypdf import PdfReader

from app.errors import ApiError

MAX_BYTES = 5 * 1024 * 1024
MAX_PAGES = 50
MAX_DOCUMENTS = 10
PASSAGE_WORDS = 300
OVERLAP_WORDS = 50
SMALLEST_TAIL_WORDS = 60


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


def split_passages(pages: list[str]) -> list[tuple[int, int, str, int]]:
    """(page number, position on the page, text, overlap words) for every passage.

    A passage holds about 300 new words and never crosses a page. Every passage after the
    first on its page also starts with the last 50 words of the one before it, so a sentence
    cut at a boundary is whole in one of the two. The last number says how many words at the
    start are that repeat (0 for the first passage of a page).
    """
    passages = []
    for number, text in enumerate(pages, start=1):
        words = text.split()
        start = 0
        position = 0
        while start < len(words):
            end = start + PASSAGE_WORDS
            if len(words) - end < SMALLEST_TAIL_WORDS:  # do not leave a tiny tail by itself
                end = len(words)
            overlap = min(OVERLAP_WORDS, start)
            passages.append((number, position, " ".join(words[start - overlap : end]), overlap))
            start = end
            position += 1
    return passages
