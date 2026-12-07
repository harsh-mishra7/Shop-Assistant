"""Hybrid search over a store's passages: by words and by meaning, merged into one list.

  by words    Postgres full-text search. Exact on sizes, codes, numbers and names.
  by meaning  nearest embeddings. Finds "money back" when the document says "refund".

Each search returns its own ranked list. The two are merged by reciprocal rank fusion:
a passage scores 1 / (60 + its rank) in each list it appears in, and the scores are added.
Ranks are used, not the raw scores, because a text rank and a cosine similarity are not
on the same scale.
"""

from typing import Any

from app.db import documents as documents_db
from app.documents.embeddings import embed_query

CANDIDATES = 20  # taken from each search before merging
RANK_CONSTANT = 60  # the usual value for reciprocal rank fusion

# A search by meaning always has a nearest passage, even for a question the documents do
# not cover. Below this cosine similarity a passage is not treated as a match, so
# "nothing found" stays a possible answer.
#
# Measured with gemini-embedding-001 on the three evals documents and 18 questions: the
# best passage scored 0.61 to 0.73 for a question the documents answer, 0.50 to 0.59 for
# an off-topic one, and up to 0.62 for a shop question they do not answer (gift cards,
# paying in instalments). So this cutoff removes off-topic matches but not every near
# miss, and the model must still answer only from what the passages say.
MIN_SIMILARITY = 0.6


def search(tenant_id: int, query: str, limit: int = 5) -> list[dict[str, Any]]:
    """The best passages for this query, best first: {text, page, file_name}."""
    by_words = documents_db.search_by_words(tenant_id, query, CANDIDATES)

    by_meaning: list[dict[str, Any]] = []
    vector = embed_query(query) if query.strip() else None
    if vector is not None:  # None: the service is unavailable, the words alone decide
        nearest = documents_db.search_by_meaning(tenant_id, vector, CANDIDATES)
        by_meaning = [passage for passage in nearest if passage["similarity"] >= MIN_SIMILARITY]

    return merge(by_words, by_meaning)[:limit]


def merge(*ranked_lists: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reciprocal rank fusion. A passage high in both lists beats one high in only one."""
    scores: dict[int, float] = {}
    passages: dict[int, dict[str, Any]] = {}
    for ranked in ranked_lists:
        for rank, passage in enumerate(ranked, start=1):
            scores[passage["id"]] = scores.get(passage["id"], 0.0) + 1 / (RANK_CONSTANT + rank)
            passages[passage["id"]] = passage

    best_first = sorted(scores, key=lambda passage_id: (-scores[passage_id], passage_id))
    return [passages[passage_id] for passage_id in best_first]
