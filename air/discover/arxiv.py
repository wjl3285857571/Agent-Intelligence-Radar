"""arXiv 发现：官方 Atom 搜索接口（匿名，无 key）。"""

from datetime import datetime, timezone

from ..common import normalize_datetime, require_query_and_limit
from ..fetch.arxiv import CHANNEL_SEARCH, ArxivError, entries_for
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


def _candidate(paper, query):
    url = paper["abs_url"]
    return Candidate(
        platform="arxiv", title=paper["title"], url=url,
        canonical_url=canonicalize_url(url), author=", ".join(paper["authors"]),
        published_at=normalize_datetime(paper["published"], "iso"),
        metrics=None, fetchability=platform_fetchability("arxiv"),
        source_channel=CHANNEL_SEARCH,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    return entries_for({**params, "max_results": int(params.get("page_size", 10))},
                       search_query=f'all:"{query}"')


def search_arxiv(query, limit=5, *, health=None):
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_arxiv", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    candidates = [_candidate(paper, query) for paper in outcome.value
                  if paper["title"] and paper["abs_url"]]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise ArxivError(f"No valid arXiv papers for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel
