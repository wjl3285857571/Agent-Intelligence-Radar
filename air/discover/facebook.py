"""Facebook 公开目录搜索：游客态读 ``/public/<关键词>`` 的公开用户/主页列表。

2026-12-04 实测（游客态）：``https://www.facebook.com/public/python-developer``
返回「叫 Python Developer 的用户」列表，链接指向公开个人主页 / 公共主页；
``/search/top?q=`` 对游客返回 Not Found，所以本通道只做公开目录这一层，
搜的是**人和主页**，不是帖子。能力边界写进 ``docs/channel-status.md``。
"""

from datetime import datetime, timezone

from ..common import require_query_and_limit
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain
from ..fetch.facebook import CHANNEL_SEARCH, FacebookError, _run, search_url


def _search(params, query):
    payload = _run(search_url(query), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise FacebookError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise FacebookError("Facebook 公开目录没有返回任何用户/主页", ErrorClass.EMPTY_RESULT)
    return rows


def search_facebook(query, limit=5, *, health=None):
    """公开目录搜索 → 候选列表（不登录、不读 cookie）。"""
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_facebook", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    candidates = []
    for row in outcome.value:
        url = str(row.get("url") or "").strip()
        candidates.append(Candidate(
            platform="facebook", title=str(row.get("title") or "").strip(), url=url,
            canonical_url=canonicalize_url(url) if url else "",
            author=str(row.get("author") or "").strip(), published_at=None,
            metrics=None, fetchability=platform_fetchability("facebook"),
            source_channel=outcome.used_channel, discovered_at=now, query=query,
        ))
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise FacebookError(f"No valid Facebook results for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
