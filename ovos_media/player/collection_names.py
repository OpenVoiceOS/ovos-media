"""The OCP-1 collection names that the collection query accepts."""
from typing import Optional

from ovos_media.catalog.keywords import (RECENTLY_PLAYED_KEYWORDS,
                                         MOST_PLAYED_KEYWORDS)

# OCP-1 §4.4.3 collections, with the synonyms the keyword matcher is trained
# on. "liked songs" belongs to 'ovos.common_play.likes' (§4.4.2), so it is
# not listed here.
COLLECTION_ALIASES = {
    "recently played": RECENTLY_PLAYED_KEYWORDS,
    "most played": MOST_PLAYED_KEYWORDS,
}


def _resolve_collection_name(name) -> Optional[str]:
    """The canonical collection for *name*, case-insensitive, or None.
    *name* is unvalidated payload and can be any type."""
    if not name or not isinstance(name, str):
        return None
    name = name.strip().lower()
    for canonical, aliases in COLLECTION_ALIASES.items():
        if name == canonical or name in (a.lower() for a in aliases):
            return canonical
    return None
