"""
profile.py - Database access layer for profile_chunks with 5-min TTL Vector Cache
==================================================================================
All raw SQL queries for the profile_chunks table live here.
Maintains an in-memory 5-minute TTL vector cache for sub-millisecond similarity search.
"""

import logging
import threading
import time
from collections import OrderedDict
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

import numpy as np
from psycopg2.extras import execute_batch

from app.core.database import get_db_connection

log = logging.getLogger("healthlete.repository")


# =====================================================================
# 5-MINUTE IN-MEMORY TTL VECTOR CACHE
# =====================================================================

class AthleteChunks(NamedTuple):
    """One athlete's chunks; row i of `embeddings` belongs to `chunks[i]`."""

    chunks: List[Dict]
    embeddings: np.ndarray


class AthleteVectorTTLCache:
    """Thread-safe in-memory cache with a TTL and LRU eviction, for fast dot products."""

    def __init__(self, ttl: float = 300.0, maxsize: int = 1000):
        self.ttl = ttl
        self.maxsize = maxsize
        self._cache: "OrderedDict[str, Tuple[float, AthleteChunks]]" = OrderedDict()
        self._lock = threading.Lock()
        self._generation = 0

    @property
    def generation(self) -> int:
        """Changes on every invalidation; read it before loading, pass it to set()."""
        return self._generation

    def get(self, athlete_id: str) -> Optional[AthleteChunks]:
        with self._lock:
            entry = self._cache.get(athlete_id)
            if entry is None:
                return None
            stored_at, data = entry
            if time.time() - stored_at > self.ttl:
                del self._cache[athlete_id]
                return None
            self._cache.move_to_end(athlete_id)
            return data

    def set(self, athlete_id: str, data: AthleteChunks, generation: Optional[int] = None) -> None:
        with self._lock:
            # The profile changed while it was being loaded: don't keep the old copy.
            if generation is not None and generation != self._generation:
                return
            self._cache.pop(athlete_id, None)
            if len(self._cache) >= self.maxsize:
                self._cache.popitem(last=False)
            self._cache[athlete_id] = (time.time(), data)

    def invalidate(self, athlete_id: str) -> None:
        with self._lock:
            self._generation += 1
            self._cache.pop(athlete_id, None)

    def clear(self) -> None:
        with self._lock:
            self._generation += 1
            self._cache.clear()


_athlete_vector_cache = AthleteVectorTTLCache(ttl=300.0, maxsize=1000)


def get_profile_name(athlete_id: str) -> Optional[str]:
    """Reads the athlete name from the stored chunks (id = athlete id)."""
    # Check cache first
    cached = _athlete_vector_cache.get(athlete_id)
    if cached:
        return cached.chunks[0]["profile_name"]

    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT profile_name FROM profile_chunks WHERE id = %s "
                "ORDER BY chunk_index ASC LIMIT 1",
                (athlete_id,),
            )
            row = cur.fetchone()
        return row[0] if row else None


def get_existing_chunk_hashes(athlete_id: str) -> Dict[int, str]:
    """Returns a dict of {chunk_index: chunk_hash} for an athlete."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT chunk_index, chunk_hash FROM profile_chunks WHERE id = %s",
                (athlete_id,),
            )
            return {row[0]: row[1] for row in cur.fetchall()}


UPSERT_QUERY = """
    INSERT INTO profile_chunks 
       (id, profile_name, chunk_text, chunk_hash, embedding, chunk_index) 
       VALUES (%s, %s, %s, %s, %s, %s)
       ON CONFLICT (id, chunk_index) 
       DO UPDATE SET 
         profile_name = EXCLUDED.profile_name,
         chunk_text = EXCLUDED.chunk_text,
         chunk_hash = EXCLUDED.chunk_hash,
         embedding = EXCLUDED.embedding,
         updated_at = CURRENT_TIMESTAMP
"""


def upsert_chunks(params_list: List[Tuple]) -> None:
    """Batch upserts a list of (id, profile_name, chunk_text, chunk_hash,
    embedding, chunk_index) tuples into profile_chunks."""
    if not params_list:
        return
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            execute_batch(cur, UPSERT_QUERY, params_list)
        conn.commit()

    athlete_id = str(params_list[0][0])
    _athlete_vector_cache.invalidate(athlete_id)


def delete_orphan_chunks(athlete_id: str, max_chunk_index: int) -> int:
    """Deletes chunks with index greater than max_chunk_index. Returns count."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "DELETE FROM profile_chunks WHERE id = %s AND chunk_index > %s",
                (athlete_id, max_chunk_index),
            )
            deleted = cur.rowcount
        conn.commit()
    _athlete_vector_cache.invalidate(athlete_id)
    return deleted


def delete_all_chunks(athlete_id: str) -> Dict[str, Any]:
    """Removes every chunk for this athlete id. Returns status dict."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT profile_name FROM profile_chunks WHERE id = %s LIMIT 1",
                (athlete_id,),
            )
            row = cur.fetchone()
            profile_name = row[0] if row else None

            cur.execute("DELETE FROM profile_chunks WHERE id = %s", (athlete_id,))
            deleted_chunks = cur.rowcount
        conn.commit()
    _athlete_vector_cache.invalidate(athlete_id)
    return {
        "deleted": deleted_chunks > 0,
        "profile_name": profile_name,
        "deleted_chunks": deleted_chunks,
    }


def get_athlete_chunks_with_embeddings(athlete_id: str) -> Optional[AthleteChunks]:
    """Fetches all chunks and embeddings for an athlete from PostgreSQL (None if there are none)."""
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT chunk_text, profile_name, chunk_index, embedding::text
                FROM profile_chunks
                WHERE id = %s
                ORDER BY chunk_index ASC
                """,
                (athlete_id,),
            )
            rows = cur.fetchall()

    if not rows:
        return None
    return AthleteChunks(
        chunks=[{"text": r[0], "profile_name": r[1], "index": int(r[2])} for r in rows],
        embeddings=np.array([r[3].strip("[]").split(",") for r in rows], dtype=np.float64),
    )


def search_similar_chunks(
    athlete_id: str, embedding: list, limit: int
) -> List[Dict]:
    """Returns the nearest chunks for this athlete by cosine distance.
    Leverages 5-minute in-memory TTL vector cache for sub-millisecond similarity search.
    """
    # 1. Check in-memory 5-minute TTL cache
    cached_chunks = _athlete_vector_cache.get(athlete_id)
    if cached_chunks is None:
        generation = _athlete_vector_cache.generation
        try:
            cached_chunks = get_athlete_chunks_with_embeddings(athlete_id)
            if cached_chunks:
                _athlete_vector_cache.set(athlete_id, cached_chunks, generation)
        except Exception as exc:
            log.warning("Failed to load athlete chunks into vector cache: %s", exc)

    # 2. Cosine distance in memory (OpenAI embeddings have length 1, so a dot product is enough)
    if cached_chunks:
        similarities = cached_chunks.embeddings @ np.asarray(embedding, dtype=np.float64)
        distances = np.maximum(0.0, 1.0 - similarities)
        nearest = np.argsort(distances, kind="stable")[:limit]
        return [{**cached_chunks.chunks[i], "distance": float(distances[i])} for i in nearest]

    # 3. Direct DB fallback if cache failed
    with get_db_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT chunk_text, profile_name, chunk_index,
                       (embedding <=> %s::vector) AS distance
                FROM profile_chunks
                WHERE id = %s
                ORDER BY distance ASC
                LIMIT %s
                """,
                (embedding, athlete_id, limit),
            )
            rows = cur.fetchall()

    return [
        {"text": r[0], "profile_name": r[1], "index": int(r[2]),
         "distance": float(r[3])}
        for r in rows
    ]
