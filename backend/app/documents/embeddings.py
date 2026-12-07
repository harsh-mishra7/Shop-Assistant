"""Turning text into vectors, so passages can be found by meaning and not only by their words.

Passages are embedded once, when a document is uploaded. A customer's search is embedded
when it is made. Both go through the small interface below, so tests can put a fake in its place.

Search by meaning is an addition, never a requirement: every caller catches
EmbeddingUnavailable and carries on with the words alone.
"""

from typing import Literal, Protocol

from app.config import settings

DIMENSIONS = 768  # must match vector(768) in db/schema.sql
BATCH_SIZE = 50  # texts per request
CALL_TIMEOUT_SECONDS = 15

Kind = Literal["document", "query"]


class EmbeddingUnavailable(Exception):
    """The embedding service failed, or no API key is set."""


class Embedder(Protocol):
    def embed(self, texts: list[str], kind: Kind) -> list[list[float]]: ...


class GeminiEmbedder:
    def __init__(self, api_key: str, model: str):
        from google import genai
        from google.genai import types

        self._client = genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=CALL_TIMEOUT_SECONDS * 1000)
        )
        self._model = model

    def embed(self, texts: list[str], kind: Kind) -> list[list[float]]:
        """One vector per text, in the same order."""
        from google.genai import types

        # The model embeds a passage and a question differently, so that a question lands
        # near the passages that answer it.
        config = types.EmbedContentConfig(
            task_type="RETRIEVAL_DOCUMENT" if kind == "document" else "RETRIEVAL_QUERY",
            output_dimensionality=DIMENSIONS,
        )
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH_SIZE):
            batch = texts[start : start + BATCH_SIZE]
            try:
                response = self._client.models.embed_content(
                    model=self._model, contents=list(batch), config=config
                )
            except Exception as error:  # API errors, network trouble, timeouts
                raise EmbeddingUnavailable(repr(error)[:200]) from error
            found = [list(embedding.values or []) for embedding in response.embeddings or []]
            if len(found) != len(batch) or any(len(vector) != DIMENSIONS for vector in found):
                raise EmbeddingUnavailable("the embedding service returned an unexpected shape")
            vectors += found
        return vectors


_embedder: Embedder | None = None


def get_embedder() -> Embedder:
    global _embedder
    if _embedder is None:
        if not settings().gemini_api_key:
            raise EmbeddingUnavailable("GEMINI_API_KEY is not set")
        _embedder = GeminiEmbedder(settings().gemini_api_key, settings().gemini_embedding_model)
    return _embedder


def set_embedder(embedder: Embedder | None) -> None:
    """Tests use this."""
    global _embedder
    _embedder = embedder


def embed_passages(texts: list[str]) -> list[list[float]] | None:
    """Vectors for the passages of one document, or None if they cannot be made right now."""
    if not texts:
        return []
    try:
        return get_embedder().embed(texts, "document")
    except EmbeddingUnavailable:
        return None


def embed_query(query: str) -> list[float] | None:
    """The vector of one search, or None if it cannot be made right now."""
    try:
        return get_embedder().embed([query], "query")[0]
    except EmbeddingUnavailable:
        return None
