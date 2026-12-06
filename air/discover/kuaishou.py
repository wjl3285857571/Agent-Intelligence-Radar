"""Kuaishou discovery through the browser bridge (guest-first).

Two actions live here:

* ``search_kuaishou`` (kind: discover) — keyword search on
  ``/search/video?searchKey=<kw>``.  Measured 2026-12-06 with a guest (not
  logged in) browser: the page renders a login wall and the page issues **no**
  search payload, so this channel reports ``NEED_CREDENTIAL`` instead of an
  empty list.  It does not sign, re-issue or replay anything; if the operator's
  browser is logged in, the same bridge reads the page's own
  ``visionSearchPhoto`` response and returns real rows.
* ``search_kuaishou_hot`` (kind: discover) — the guest-reachable 精选/热榜 page
  (``/brilliant``).  The page issues ``brilliantTypeData`` itself and the
  bridge reads that response: 20 feeds per page load with caption / author /
  cover / like & view counts.  This one works without any account.

Neither channel reads cookies, performs a login, or solves a challenge.  A
login wall maps to ``NEED_CREDENTIAL``, a risk-control page to
``PLATFORM_BLOCKED``; a captured-but-empty payload maps to ``EMPTY_RESULT`` so
"blocked" and "nothing found" stay distinguishable.
"""

import os
import urllib.parse
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError, require_query_and_limit
from ..errors import ErrorClass
from ..fetch.browser import _command
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain

KUAISHOU_SEARCH_CHANNEL = "kuaishou_search"
KUAISHOU_HOT_CHANNEL = "kuaishou_hot"
KUAISHOU_SEARCH_BASE = "https://www.kuaishou.com/search/video"
KUAISHOU_HOT_URL = "https://www.kuaishou.com/brilliant"


class KuaishouError(PlatformError):
    """An error reported by or detected around the kuaishou bridge."""

    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _error_class(payload):
    declared = payload.get("error_class")
    if not declared:
        return ErrorClass.UPSTREAM_BROKEN
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def search_url(query):
    """Guest search URL for one keyword."""
    return KUAISHOU_SEARCH_BASE + "?" + urllib.parse.urlencode({"searchKey": str(query)})


def _run(url, params, mode, channel_id):
    """Run the bridge once in ``mode`` and return its payload.

    Raises the domain error for every mechanical / declared failure; returns
    the payload for the caller's per-action validation.
    """
    params = dict(params or {})
    params.setdefault("command_env", "AIR_BROWSER_CMD_KUAISHOU")
    command = _command(params)
    env = {**os.environ, "AIR_KUAISHOU_MODE": mode}
    with slot("kuaishou"):
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: KuaishouError(error_class, reason),
            env=env,
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise KuaishouError(_error_class(payload),
                            payload.get("reason") or "browser_driver_error")
    if result.login_required:
        raise KuaishouError(ErrorClass.NEED_CREDENTIAL, f"login_required:{channel_id}")
    if payload.get("blocked"):
        raise KuaishouError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if not result.complete or result.truncated:
        raise KuaishouError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    return payload


def _rows(payload):
    rows = payload.get("results")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise KuaishouError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_results")
    return rows


def _candidate(row, source_channel, query):
    url = str(row.get("url") or "")
    metrics = {key: row[key] for key in ("like_count", "view_count")
               if isinstance(row.get(key), (int, float)) and not isinstance(row.get(key), bool)}
    published = row.get("published_at")
    return Candidate(
        platform="kuaishou",
        title=str(row.get("title") or ""),
        url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=str(row.get("author") or ""),
        published_at=str(published) if isinstance(published, str) and published else None,
        metrics=metrics or None,
        fetchability=platform_fetchability("kuaishou"),
        source_channel=source_channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _discover(action, channel_id, mode, url, query, limit, health=None):
    outcome = run_chain(action, {channel_id: lambda params: _run(url, params, mode, channel_id)},
                        health=health)
    rows = _rows(outcome.value)
    candidates = [_candidate(row, outcome.used_channel, query) for row in rows if row.get("url")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise KuaishouError(ErrorClass.EMPTY_RESULT, f"no_results:{channel_id}")
    return kept[:limit], dropped, outcome.used_channel


def search_kuaishou(query, limit=5, *, health=None):
    """Keyword search.  A guest browser hits the login wall → NEED_CREDENTIAL."""
    require_query_and_limit(query, limit)
    return _discover("search_kuaishou", KUAISHOU_SEARCH_CHANNEL, "search",
                     search_url(query), query, limit, health=health)


def discover_kuaishou_hot(limit=5, *, health=None):
    """精选/热榜（游客可达）。"""
    if not isinstance(limit, int) or isinstance(limit, bool) or limit <= 0:
        raise KuaishouError(ErrorClass.INPUT_ERROR, "limit must be a positive integer")
    return _discover("search_kuaishou_hot", KUAISHOU_HOT_CHANNEL, "hot",
                     KUAISHOU_HOT_URL, "", limit, health=health)
