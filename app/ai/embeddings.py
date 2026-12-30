"""
embeddings.py - Vector embedding generation with an in-memory LRU cache
=======================================================================
"""

from collections import OrderedDict
from typing import List

from app.core.config import EMBEDDING_MODEL
from app.core.openai_client import get_async_openai_client, get_openai_client

MAX_CACHED_QUERIES = 1024

# Most recent questions last. Only used from the event loop, so no lock is needed.
_query_cache: "OrderedDict[str, List[float]]" = OrderedDict()


async def async_embed_query(text: str) -> List[float]:
    """Creates a vector embedding for a question without blocking the event loop (cached)."""
    normalized = (text or "").strip()
    cached = _query_cache.get(normalized)
    if cached is not None:
        _query_cache.move_to_end(normalized)
        return cached

    response = await get_async_openai_client().embeddings.create(
        input=normalized, model=EMBEDDING_MODEL
    )
    embedding = response.data[0].embedding
    _query_cache[normalized] = embedding
    if len(_query_cache) > MAX_CACHED_QUERIES:
        _query_cache.popitem(last=False)
    return embedding


def embed_batch(texts: List[str]) -> List[List[float]]:
    """Creates vector embeddings for a batch of texts."""
    response = get_openai_client().embeddings.create(input=texts, model=EMBEDDING_MODEL)
    return [item.embedding for item in response.data]
