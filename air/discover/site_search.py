"""Keyword discovery for Douyin/Xiaohongshu through the shared browser bridge.

No request signing, no login actions, no cookie access: the configured bridge
command receives the search URL as its final argument and prints one JSON line.
"""

import os
import urllib.parse
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..browser.throttle import platform_of_url, slot
from ..common import PlatformError, normalize_datetime, require_query_and_limit, watch_tail
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..fetch.browser import _command
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain
from .x_timeline import _limiter

DOUYIN_SEARCH_BASE = "https://www.douyin.com/search/"
XHS_SEARCH_BASE = "https://www.xiaohongshu.com/search_result"


class SiteSearchError(PlatformError):
    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _search_url(platform, query):
    if platform == "douyin":
        return DOUYIN_SEARCH_BASE + urllib.parse.quote(query, safe="")
    if platform == "xiaohongshu":
        return XHS_SEARCH_BASE + "?" + urllib.parse.urlencode({"keyword": query})
    if platform == "weibo":
        from .weibo import _search_url as _weibo_search_url
        return _weibo_search_url(query)
    raise SiteSearchError(ErrorClass.INPUT_ERROR, "unsupported_platform")


def _browser_search(url, params, channel_id, extra_env=None):
    command = _command(params)
    limiter = _limiter(channel_id, params)
    env = {**os.environ, **extra_env} if extra_env else None
    with slot(platform_of_url(url)), limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: SiteSearchError(error_class, reason),
            env=env,
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class", ErrorClass.UPSTREAM_BROKEN.value)
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise SiteSearchError(category, "browser_driver_error")
    if result.login_required:
        raise SiteSearchError(ErrorClass.NEED_CREDENTIAL, "login_required")
    if payload.get("blocked"):
        raise SiteSearchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if not result.complete or result.truncated:
        raise SiteSearchError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    rows = payload.get("results")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise SiteSearchError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_results")
    if not rows:
        raise SiteSearchError(ErrorClass.EMPTY_RESULT, "no_results")
    return rows


def _candidate(row, platform, source_channel, query, metrics_of=None):
    if source_channel == "keenable_search":
        from .keenable import keenable_row_to_candidate
        return keenable_row_to_candidate(row, platform, query)
    url = str(row.get("url") or "")
    published_at = row.get("published_at")
    metrics = metrics_of(row) if metrics_of else None
    return Candidate(
        platform=platform, title=str(row.get("title") or ""), url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=str(row.get("author") or ""),
        # published_at 一律 UTC ISO：微博游客桥给的就是 UTC ISO（JS 的
        # toISOString），抖音/小红书桥不提供时间 → None。桥若给出无时区的本地
        # 字符串，按 UTC 解释（各桥的 JS 侧只用 UTC 生成该字段）。
        published_at=normalize_datetime(published_at, "auto"),
        metrics=metrics, fetchability=platform_fetchability(platform),
        source_channel=source_channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def discover_site_search(action, platform, channel_id, query, limit=5, *, health=None,
                         watch=False, source_id=None, watermark_store=None, callables=None,
                         metrics_of=None):
    require_query_and_limit(query, limit, required="query must be non-empty",
                            strip=True, limit_first=True)
    url = _search_url(platform, query)
    mapping = dict(callables) if callables is not None else {
        channel_id: lambda params: _browser_search(url, params, channel_id),
    }
    from .keenable import CHANNEL_ID as KEENABLE_CHANNEL_ID, keenable_enabled, search_keenable
    if keenable_enabled() and KEENABLE_CHANNEL_ID not in mapping:
        mapping[KEENABLE_CHANNEL_ID] = lambda params: search_keenable(
            platform, query, params, limit=limit
        )
    channel_ids = None if keenable_enabled() else list(mapping.keys())
    outcome = run_chain(action, mapping, health=health, channel_ids=channel_ids)
    candidates = [_candidate(row, platform, outcome.used_channel, query, metrics_of)
                  for row in outcome.value]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel


def discover_douyin(query, limit=5, **kwargs):
    from .douyin_session import douyin_callables
    return discover_site_search("search_douyin", "douyin", "douyin_browser", query, limit,
                                callables=douyin_callables(query), **kwargs)


def discover_weibo(query, limit=5, **kwargs):
    from .weibo import weibo_callables, weibo_metrics
    return discover_site_search("search_weibo", "weibo", "weibo_guest", query, limit,
                                callables=weibo_callables(query),
                                metrics_of=weibo_metrics, **kwargs)


def discover_xhs(query, limit=5, **kwargs):
    return discover_site_search("search_xhs", "xiaohongshu", "xhs_browser", query, limit, **kwargs)