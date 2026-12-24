"""Embedding models. All providers are configured to the same dimension as the pgvector column."""

import hashlib
import math
import re

from langchain_core.embeddings import Embeddings

from app.core.config import EMBEDDING_DIM, Settings, get_settings
from app.llm.models import LLMConfigError

_TOKEN = re.compile(r"[a-z0-9]+")


class HashingEmbeddings(Embeddings):
    """Deterministic, offline bag-of-words embeddings (feature hashing, L2-normalised).

    Good enough for lexical retrieval in tests and key-less demos: texts sharing words are close.
    """

    def __init__(self, dim: int) -> None:
        self.dim = dim

    def _embed(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        for token in _TOKEN.findall(text.lower()):
            h = int.from_bytes(hashlib.blake2b(token.encode(), digest_size=8).digest(), "big")
            vec[h % self.dim] += 1.0 if (h >> 63) == 0 else -1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        return [v / norm for v in vec]

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [self._embed(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._embed(text)


def get_embeddings(settings: Settings | None = None) -> Embeddings:
    s = settings or get_settings()
    if s.embedding_provider == "fake":
        return HashingEmbeddings(EMBEDDING_DIM)
    if s.embedding_provider == "google":
        if not s.google_api_key:
            raise LLMConfigError(
                "GOOGLE_API_KEY is needed for embeddings (or set EMBEDDING_PROVIDER=openai|fake)"
            )
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return GoogleGenerativeAIEmbeddings(
            model=s.google_embedding_model,
            google_api_key=s.google_api_key,
            output_dimensionality=EMBEDDING_DIM,
        )
    if s.embedding_provider == "openai":
        if not s.openai_api_key:
            raise LLMConfigError("OPENAI_API_KEY is needed for EMBEDDING_PROVIDER=openai")
        from langchain_openai import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model=s.openai_embedding_model, api_key=s.openai_api_key, dimensions=EMBEDDING_DIM
        )
    raise LLMConfigError(f"Unknown EMBEDDING_PROVIDER {s.embedding_provider!r}")
