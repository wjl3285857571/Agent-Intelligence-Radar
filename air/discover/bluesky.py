"""Bluesky 发现：AppView ``searchPosts``（匿名，无 token）。"""

from datetime import datetime, timezone

from ..common import normalize_datetime, require_query_and_limit
from ..fetch.bluesky import CHANNEL_SEARCH, BlueskyError, post_url, search_payload
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


def _candidate(post, query):
    author = post.get("author") if isinstance(post.get("author"), dict) else {}
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    rkey = str(post.get("uri") or "").rsplit("/", 1)[-1]
    handle = str(author.get("handle") or "")
    url = post_url(handle, rkey)
    text = " ".join(str(record.get("text") or "").split())
    return Candidate(
        platform="bluesky", title=text[:120], url=url,
        canonical_url=canonicalize_url(url), author=handle,
        published_at=normalize_datetime(record.get("createdAt"), "iso"),
        metrics={"likes": post.get("likeCount"), "reposts": post.get("repostCount"),
                 "replies": post.get("replyCount")},
        fetchability=platform_fetchability("bluesky"),
        source_channel=CHANNEL_SEARCH,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    return search_payload(query, params)


def search_bluesky(query, limit=5, *, health=None):
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_bluesky", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    candidates = [_candidate(post, query) for post in outcome.value
                  if post.get("uri") and isinstance(post.get("author"), dict)
                  and post["author"].get("handle")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise BlueskyError(f"No valid Bluesky posts for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel
