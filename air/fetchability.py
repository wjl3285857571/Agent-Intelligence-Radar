"""Registry-driven fetchability signal for discovery candidates.

The registry's ``platform_fetch`` section records, per platform, whether a
usable fetch channel exists for that platform's items (measured, with the
evidence string kept next to the flag).  Every candidate carries the signal in
``Candidate.fetchability``:

* ``ok``          — a usable fetch channel is registered and was observed working;
* ``unfetchable`` — the platform has no channel that can produce body text
  (for example a JavaScript-rendered detail page that yields 0 characters
  over plain HTTP);
* ``unknown``     — the platform is not listed in the registry section, so no
  claim is made either way.  Unknown platforms are never demoted.

``select_candidates`` uses the signal to order unfetchable candidates behind
fetchable ones inside the same relevance tier (same title keyword-hit count).
"""

import os
from pathlib import Path

from .registry import load_registry

FETCHABLE = "ok"
UNFETCHABLE = "unfetchable"
UNKNOWN = "unknown"

_REGISTRY_PATH = Path(__file__).with_name("registry.yaml")


def _registry_signature():
    """Identity of the registry file currently in force (path + mtime)."""
    path = os.environ.get("AIR_REGISTRY_PATH") or str(_REGISTRY_PATH)
    try:
        stamp = Path(path).expanduser().stat().st_mtime_ns
    except OSError:
        stamp = 0
    return path, stamp


_registry_cache = {}


def _registry():
    """Load the registry, reusing the parsed result while the file is unchanged."""
    signature = _registry_signature()
    cached = _registry_cache.get("entry")
    if cached and cached[0] == signature:
        return cached[1]
    registry = load_registry(signature[0])
    _registry_cache["entry"] = (signature, registry)
    return registry


def platform_fetchability(platform, registry=None):
    """Return the registry-declared fetchability of one platform."""
    registry = registry if registry is not None else _registry()
    entry = (registry.get("platform_fetch") or {}).get(platform)
    if not isinstance(entry, dict):
        return UNKNOWN
    value = entry.get("fetchable")
    if value is True:
        return FETCHABLE
    if value is False:
        return UNFETCHABLE
    return UNKNOWN


def annotate(candidates, registry=None):
    """Write the registry-derived fetchability onto each candidate.

    The registry is the single source of truth; the value a discovery module
    wrote into the candidate is only a starting guess.
    """
    for candidate in candidates:
        candidate.fetchability = platform_fetchability(
            getattr(candidate, "platform", ""), registry)
    return candidates


def is_demoted(fetchability):
    """True when a candidate with this fetchability sorts behind fetchable ones."""
    return fetchability == UNFETCHABLE
