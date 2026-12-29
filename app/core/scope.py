"""
scope.py - Keeps each brand user's AI data apart (standard library only).

The profile the website sends holds data private to one brand user (match
scores, brief). Chunks are therefore stored under "<brand id>:<athlete id>",
so one brand can never read or overwrite what another brand stored.
"""

import re
import uuid
from typing import Optional

# ":" is not allowed, so a caller can't pass another brand's storage key as an id.
_ATHLETE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}")


def parse_brand_id(raw: Optional[str]) -> Optional[str]:
    """Returns the brand id in one fixed form, None when absent. ValueError if invalid."""
    value = (raw or "").strip()
    return str(uuid.UUID(value)) if value else None


def is_valid_athlete_id(athlete_id: str) -> bool:
    return bool(_ATHLETE_ID.fullmatch(athlete_id or ""))


def storage_key(brand_id: Optional[str], athlete_id: str) -> str:
    """The id used in the database and caches. Responses always use athlete_id."""
    if not is_valid_athlete_id(athlete_id):
        raise ValueError("Invalid athlete id")
    return f"{brand_id}:{athlete_id}" if brand_id else athlete_id
