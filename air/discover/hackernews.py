"""Hacker News 发现：Algolia 公开搜索（匿名，无 key）。"""

import urllib.parse
from datetime import datetime, timezone

from ..common import normalize_datetime, require_query_and_limit
from ..fetch.hackernews import (ALGOLIA_SEARCH, CHANNEL_SEARCH, HackerNewsError,
                                _json, item_url)
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


def _candidate(hit, query):
    item_id = str(hit.get("objectID") or "")
    url = item_url(item_id)
    return Candidate(
        platform="hackernews", title=str(hit.get("title") or ""), url=url,
        canonical_url=canonicalize_url(url), author=str(hit.get("author") or ""),
        published_at=normalize_datetime(hit.get("created_at_i"), "epoch"),
        metrics={"points": hit.get("points"), "comments": hit.get("num_comments")},
        fetchability=platform_fetchability("hackernews"),
        source_channel=CHANNEL_SEARCH,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query, window=None):
    base = params.get("api_base", ALGOLIA_SEARCH).rstrip("/")
    fields = {
        "query": query, "tags": "story",
        "hitsPerPage": int(params.get("page_size", 10)),
    }
    if window:
        start = int(datetime.fromisoformat(window["start_utc"]).timestamp())
        end = int(datetime.fromisoformat(window["end_utc"]).timestamp())
        fields["numericFilters"] = f"created_at_i>={start},created_at_i<={end}"
    query_string = urllib.parse.urlencode(fields)
    payload = _json(f"{base}?{query_string}", float(params.get("timeout_s", 20)),
                    min_interval_ms=int(params.get("min_interval_ms", 200)))
    hits = payload.get("hits") if isinstance(payload, dict) else None
    if not isinstance(hits, list):
        raise HackerNewsError("Algolia search response has no hits list", "UPSTREAM_BROKEN")
    return hits


def search_hackernews(query, limit=5, *, health=None, window=None):
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_hackernews", {
        CHANNEL_SEARCH: lambda params: _search(params, query, window),
    }, health=health)
    candidates = [_candidate(hit, query) for hit in outcome.value if hit.get("objectID")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise HackerNewsError(f"No valid Hacker News stories for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel
