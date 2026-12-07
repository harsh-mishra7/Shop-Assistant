"""Embeds the passages that have no embedding yet.

    python -m scripts.embed_passages

A passage has no embedding if its document was uploaded before search by meaning existed,
or while the embedding service was unavailable. Until this has run, such a passage is found
only by its words. Safe to run again: it only touches passages that are still missing one,
and stops with a message if the service is unavailable.
"""

from app.db import documents as documents_db
from app.db.core import close_pool
from app.documents.embeddings import BATCH_SIZE, EmbeddingUnavailable, get_embedder


def main() -> None:
    done = 0
    while True:
        passages = documents_db.passages_without_embedding(BATCH_SIZE)
        if not passages:
            break
        try:
            vectors = get_embedder().embed([passage["text"] for passage in passages], "document")
        except EmbeddingUnavailable as error:
            print(f"stopped after {done} passages: the embedding service is unavailable ({error})")
            return
        for passage, vector in zip(passages, vectors, strict=True):
            documents_db.set_passage_embedding(passage["tenant_id"], passage["id"], vector)
        done += len(passages)
    print(f"embedded {done} passages; none are missing an embedding now")


if __name__ == "__main__":
    try:
        main()
    finally:
        close_pool()
