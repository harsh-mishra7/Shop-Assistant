"""Uploaded PDFs and their searchable passages."""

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


def add_document(
    tenant_id: int,
    *,
    file_name: str,
    content: bytes,
    page_count: int,
    passages: list[tuple[int, int, str]],
    max_documents: int,
) -> dict[str, Any] | None:
    """Saves the file and its passages together.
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

        passage_rows = [
            (tenant_id, document["id"], page, position, text) for page, position, text in passages
        ]
        with conn.cursor() as cursor:
            cursor.executemany(
                """INSERT INTO document_passages (tenant_id, document_id, page, position, text)
                   VALUES (%s, %s, %s, %s, %s)""",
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
    """The text of each page, rebuilt from its passages."""
    found = rows(
        """SELECT page, string_agg(text, ' ' ORDER BY position) AS text FROM document_passages
                     WHERE tenant_id = %s AND document_id = %s GROUP BY page ORDER BY page""",
        (tenant_id, document_id),
    )
    return {entry["page"]: entry["text"] for entry in found}


def search_passages(tenant_id: int, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """Full-text search over this tenant's passages. Any query word may match; better matches rank higher."""
    words = re.findall(r"[A-Za-z0-9]+", query)[:20]
    if not words:
        return []
    return rows(
        """SELECT p.text, p.page, d.file_name,
                  ts_rank_cd(p.search, q.query) AS rank
             FROM document_passages p
             JOIN documents d ON d.id = p.document_id AND d.tenant_id = p.tenant_id,
                  to_tsquery('english', %s) AS q(query)
            WHERE p.tenant_id = %s AND p.search @@ q.query
            ORDER BY rank DESC, p.id LIMIT %s""",
        (" | ".join(words), tenant_id, limit),
    )
