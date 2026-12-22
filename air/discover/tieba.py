"""百度贴吧发现：移动端游客搜索 JSON。

``search_tieba`` (kind: discover) 打的是贴吧移动端的公开搜索接口
``https://tieba.baidu.com/mo/q/search/thread?word=<关键词>&pn=<页>``。
2026-12-06 实测：游客态（无 cookie、无登录）HTTP 200 + 真实 JSON，
``data.post_list[]`` 每条带 ``tid / pid / title / content / post_num / user``。
这条接口不需要签名、不读 cookie，也不经过风控墙，所以它是主路。

同一天的实测边界（不要拿它当「搜索可用」的全部）：

* 空关键词 → ``no=210009 / param error``，属上游契约变化 → ``UPSTREAM_BROKEN``；
* 关键词搜不到 → ``no=0`` 且 ``post_list=[]`` → ``EMPTY_RESULT``（真·没有结果）；
* 触发风控 → HTTP 403 + HTML ``<title>百度安全验证</title>`` → ``PLATFORM_BLOCKED``。

帖子详情/评论不在这个接口里（``/p/<tid>`` 直连是 403 风控墙），走
:mod:`air.fetch.tieba` 的浏览器桥通道。
"""

import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, http_json, normalize_datetime, require_query_and_limit
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain

TIEBA_SEARCH_CHANNEL = "tieba_search"
TIEBA_SEARCH_API = "https://tieba.baidu.com/mo/q/search/thread"
TIEBA_POST_URL = "https://tieba.baidu.com/p/{tid}"
# 移动端 UA 是这条接口的实测口径：桌面 UA 打同一个路径会落到别的分支。
MOBILE_UA = ("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
             "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 "
             "Mobile/15E148 Safari/604.1")
# 风控墙的特征串（只在 body 不是合法 JSON 时才用，免得把正常帖子里提到
# 「安全验证」的正文误判成风控）。
_RISK_MARKERS = ("百度安全验证", "wappass.baidu.com", "验证码")

_limiter_lock = threading.Lock()
_limiter = None


class TiebaError(PlatformError):
    """贴吧通道的错误，带 AIR 的错误分类标签。"""

    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    """模块绑定的限流器：clock/sleep 走本模块的 ``_clock``/``_sleep``，
    这样测试里的注入点在缓存实例上照样生效（与 v2ex 同一写法）。"""

    def __init__(self, min_interval_ms=3000):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 3000))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def search_url(query, page=0):
    """一页搜索结果的 URL（``page`` 从 0 开始，对应接口的 ``pn``）。"""
    return TIEBA_SEARCH_API + "?" + urllib.parse.urlencode(
        {"word": str(query), "pn": int(page)})


def _http_error(code):
    if code == 403:
        # 贴吧风控墙：HTTP 403 + HTML「百度安全验证」。这是平台挡人，不是上游坏了。
        return ("tieba search blocked by risk control (HTTP 403, 百度安全验证)",
                ErrorClass.PLATFORM_BLOCKED.value)
    if code == 404:
        return ("tieba search endpoint not found (HTTP 404)", ErrorClass.UPSTREAM_BROKEN.value)
    return None


def _get_payload(url, timeout):
    """GET 一次搜索接口并解析 JSON（风控页 / 坏 JSON 都按分类失败）。"""
    request = urllib.request.Request(url, headers={
        "User-Agent": MOBILE_UA,
        "Accept": "application/json",
        "Referer": "https://tieba.baidu.com/",
    })
    text = http_json(
        request, timeout, error_factory=TiebaError,
        http_error=_http_error,
        http_message="tieba search failed with HTTP {code}",
        generic_message="tieba search failed: {exc}",
        decode="text",
    )
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError) as exc:
        lowered = str(text or "").lower()
        for marker in _RISK_MARKERS:
            if marker.lower() in lowered:
                raise TiebaError("tieba search returned a risk-control page, not JSON",
                                 ErrorClass.PLATFORM_BLOCKED) from exc
        raise TiebaError("tieba search response is not valid JSON") from exc


def parse_search(payload):
    """把搜索 JSON 解成候选行；空结果/契约变化分别抛对应错误类。"""
    if not isinstance(payload, dict):
        raise TiebaError("tieba search payload is not an object")
    no = payload.get("no")
    if no != 0:
        raise TiebaError(f"tieba search returned no={no} error={payload.get('error') or ''}".strip())
    data = payload.get("data")
    if not isinstance(data, dict):
        raise TiebaError("tieba search payload carries no data object")
    rows = data.get("post_list")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise TiebaError("tieba search post_list is not a list of objects")
    if not rows:
        raise TiebaError("tieba search returned no posts", ErrorClass.EMPTY_RESULT)
    return rows


def _metrics(row):
    metrics = {}
    for key, source in (("reply_count", "post_num"), ("like_count", "like_num"),
                        ("share_count", "share_num"), ("view_count", "play_count")):
        value = row.get(source)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            metrics[key] = int(value)
    return metrics or None


def _author(row):
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    return str(user.get("show_nickname") or user.get("user_name") or "")


def _candidate(row, query):
    tid = str(row.get("tid") or "")
    url = TIEBA_POST_URL.format(tid=tid) if tid else ""
    return Candidate(
        platform="tieba",
        title=str(row.get("title") or ""),
        url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=_author(row),
        published_at=normalize_datetime(row.get("create_time"), "epoch"),
        metrics=_metrics(row),
        fetchability=platform_fetchability("tieba"),
        source_channel=TIEBA_SEARCH_CHANNEL,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def search_tieba(query, limit=5, *, page=0, health=None):
    """关键词搜索贴吧帖子（游客 JSON，不需要登录）。"""
    require_query_and_limit(query, limit, strip=True)

    def _run(params):
        timeout = params.get("timeout_s", 30)
        _limiter_for(params).reserve()
        return parse_search(_get_payload(search_url(query, page), timeout))

    from .keenable import (CHANNEL_ID as KEENABLE_CHANNEL_ID, keenable_enabled,
                           keenable_row_to_candidate, search_keenable)
    callables = {TIEBA_SEARCH_CHANNEL: _run}
    channel_ids = [TIEBA_SEARCH_CHANNEL]
    if keenable_enabled():
        callables[KEENABLE_CHANNEL_ID] = lambda params: search_keenable("tieba", query, params, limit=limit)
        channel_ids = None
    outcome = run_chain("search_tieba", callables, health=health, channel_ids=channel_ids)
    if outcome.used_channel == KEENABLE_CHANNEL_ID:
        candidates = [keenable_row_to_candidate(row, "tieba", query)
                      for row in outcome.value if isinstance(row, dict)]
    else:
        candidates = [_candidate(row, query) for row in outcome.value if row.get("tid")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise TiebaError(f"No valid tieba posts for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
