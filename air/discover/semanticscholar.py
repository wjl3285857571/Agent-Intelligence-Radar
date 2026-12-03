"""Semantic Scholar 发现：Graph API ``paper/search``（匿名即可，限流紧）。"""

from datetime import datetime, timezone

from ..common import normalize_datetime, require_query_and_limit
from ..fetch.semanticscholar import (CHANNEL_SEARCH, SemanticScholarError, paper_url,
                                     search_payload)
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


def _candidate(row, query):
    paper_id = str(row.get("paperId") or "")
    url = paper_url(paper_id)
    authors = [str(item.get("name") or "") for item in (row.get("authors") or [])
               if isinstance(item, dict)]
    return Candidate(
        platform="semanticscholar", title=str(row.get("title") or ""), url=url,
        canonical_url=canonicalize_url(url), author=", ".join(name for name in authors if name),
        published_at=normalize_datetime(row.get("publicationDate"), "iso"),
        metrics={"citations": row.get("citationCount")},
        fetchability=platform_fetchability("semanticscholar"),
        source_channel=CHANNEL_SEARCH,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    return search_payload(query, params)


def search_semantic_scholar(query, limit=5, *, health=None):
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_semantic_scholar", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    candidates = [_candidate(row, query) for row in outcome.value if row.get("paperId")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise SemanticScholarError(f"No valid Semantic Scholar papers for {query}",
                                   "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel
