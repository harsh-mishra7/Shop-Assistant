"""Uploaded PDFs and their passages, searchable by words and by meaning."""

import re
from typing import Any

from app.db.core import Conn, one, row, rows, run, tx

DOCUMENT_COLUMNS = "id, tenant_id, file_name, size_bytes, page_count, uploaded_at"


def count_documents(tenant_id: int, conn: Conn | None = None) -> int:
    found = one("SELECT count(*) AS n FROM documents WHERE tenant_id = %s", (tenant_id,), conn)
    return found["n"]


def list_documents(tenant_id: int) -> list[dict[str, Any]]:
    return rows(
        f"SELECT {DOCUMENT_COLUMNS} FROM documents WHERE tenant_id = %s ORDER BY uploaded_at",
        (tenant_id,),
    )


def vector_text(vector: list[float] | None) -> str | None:
    """A vector in the text form Postgres reads: [0.1,0.2,...]."""
    if vector is None:
        return None
    return "[" + ",".join(repr(float(number)) for number in vector) + "]"


def add_document(
    tenant_id: int,
    *,
    file_name: str,
    content: bytes,
    page_count: int,
    passages: list[tuple[int, int, str, int]],
    embeddings: list[list[float]] | None,
    max_documents: int,
) -> dict[str, Any] | None:
    """Saves the file and its passages together. `embeddings` holds one vector per passage,
    or is None when they could not be made; the passages are then saved without.
    Returns None if the store already holds the maximum number of documents."""
    with tx() as conn:
        # Lock the tenant row so two uploads at once cannot both slip under the limit.
        run("SELECT id FROM tenants WHERE id = %s FOR UPDATE", (tenant_id,), conn)
        if count_documents(tenant_id, conn) >= max_documents:
            return None

        document = one(
            f"""INSERT INTO documents (tenant_id, file_name, size_bytes, page_count, content)
                VALUES (%s, %s, %s, %s, %s) RETURNING {DOCUMENT_COLUMNS}""",
            (tenant_id, file_name, len(content), page_count, content),
            conn,
        )

        vectors = embeddings if embeddings is not None else [None] * len(passages)
        passage_rows = [
            (tenant_id, document["id"], page, position, text, overlap, vector_text(vector))
            for (page, position, text, overlap), vector in zip(passages, vectors, strict=True)
        ]
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO document_passages
                          (tenant_id, document_id, page, position, text, overlap_words, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s, %s::vector)""",
                passage_rows,
            )
        return document


def get_document_file(tenant_id: int, document_id: int) -> dict[str, Any] | None:
    return row(
        "SELECT file_name, content FROM documents WHERE tenant_id = %s AND id = %s",
        (tenant_id, document_id),
    )


def delete_document(tenant_id: int, document_id: int) -> bool:
    # Passages go with it in the same statement (ON DELETE CASCADE).
    return (
        run("DELETE FROM documents WHERE tenant_id = %s AND id = %s", (tenant_id, document_id)) == 1
    )


def document_pages(tenant_id: int, document_id: int) -> dict[int, str]:
    """The text of each page, rebuilt from its passages. The words a passage repeats from
    the one before it are left out, so the page reads as it does in the PDF."""
    found = rows(
        """SELECT page, text, overlap_words FROM document_passages
            WHERE tenant_id = %s AND document_id = %s ORDER BY page, position""",
        (tenant_id, document_id),
    )
    pages: dict[int, list[str]] = {}
    for passage in found:
        words = passage["text"].split()[passage["overlap_words"] :]
        pages.setdefault(passage["page"], []).extend(words)
    return {page: " ".join(words) for page, words in pages.items()}


# ---- search (app/documents/search.py merges the two)


def search_by_words(tenant_id: int, query: str, limit: int) -> list[dict[str, Any]]:
    """Full-text search over this tenant's passages. Any query word may match; better matches rank higher."""
    words = re.findall(r"[A-Za-z0-9]+", query)[:20]
    if not words:
        return []
    return rows(
        """SELECT p.id, p.text, p.page, d.file_name,
                  ts_rank_cd(p.search, q.query) AS rank
             FROM document_passages p
             JOIN documents d ON d.id = p.document_id AND d.tenant_id = p.tenant_id,
                  to_tsquery('english', %s) AS q(query)
            WHERE p.tenant_id = %s AND p.search @@ q.query
            ORDER BY rank DESC, p.id LIMIT %s""",
        (" | ".join(words), tenant_id, limit),
    )


def search_by_meaning(tenant_id: int, vector: list[float], limit: int) -> list[dict[str, Any]]:
    """This tenant's passages nearest to the query vector, with their cosine similarity.

    A store holds a few hundred passages at most, so every one of them is compared. That is
    exact, and it keeps the tenant filter ahead of the comparison; an approximate index
    would search across all stores first and filter afterwards.
    """
    return rows(
        """SELECT p.id, p.text, p.page, d.file_name,
                  1 - (p.embedding <=> q.vector) AS similarity
             FROM document_passages p
             JOIN documents d ON d.id = p.document_id AND d.tenant_id = p.tenant_id,
                  (SELECT %s::vector AS vector) AS q
            WHERE p.tenant_id = %s AND p.embedding IS NOT NULL
            ORDER BY p.embedding <=> q.vector, p.id LIMIT %s""",
        (vector_text(vector), tenant_id, limit),
    )


# ---- filling in embeddings that could not be made at upload


def passages_without_embedding(limit: int) -> list[dict[str, Any]]:
    """Across every store: used only by scripts/embed_passages.py, never by a request."""
    return rows(
        "SELECT id, tenant_id, text FROM document_passages WHERE embedding IS NULL ORDER BY id LIMIT %s",
        (limit,),
    )


def set_passage_embedding(tenant_id: int, passage_id: int, vector: list[float]) -> None:
    run(
        "UPDATE document_passages SET embedding = %s::vector WHERE tenant_id = %s AND id = %s",
        (vector_text(vector), tenant_id, passage_id),
    )
