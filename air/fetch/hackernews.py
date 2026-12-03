"""Hacker News 公开 API：Firebase item 读取 + Algolia 搜索的共享底层。

两个端点都匿名可用、不需要 key、不读 cookie：

* ``https://hacker-news.firebaseio.com/v0/item/<id>.json`` —— 帖子与评论正文；
* ``https://hn.algolia.com/api/v1/search`` —— 关键词搜索（discover 用）。

正文口径：帖子标题 + 原文链接 + 自述正文 + 前若干条顶层评论（HTML 转纯文本）。
纯链接帖没有自述正文时，评论就是正文来源；一条评论都取不到时报
``EMPTY_RESULT``，绝不用空字符串冒充「抓到了」。
"""

import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, htmltext, http_json, normalize_datetime

FIREBASE_BASE = "https://hacker-news.firebaseio.com/v0"
ALGOLIA_SEARCH = "https://hn.algolia.com/api/v1/search"

CHANNEL_ITEM = "hn_firebase_item"
CHANNEL_SEARCH = "hn_algolia"

_ITEM_ID = re.compile(r"^\d+$")


class HackerNewsError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


_limiter_lock = __import__("threading").Lock()
_limiter = None


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 200))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = RateLimiter(minimum)
        return _limiter


def _json(url, timeout, *, min_interval_ms=200):
    """一次匿名 GET；HTTP 404 按「这条内容不存在」处理，429 由 http_json 归类。"""
    _limiter_for({"min_interval_ms": min_interval_ms}).reserve()
    request = urllib.request.Request(url, headers={"User-Agent": "AIR/1.0 (public API)"})
    return http_json(
        request, max(1, int(float(timeout))), error_factory=HackerNewsError,
        http_error=lambda code: ("Hacker News resource not found (HTTP 404)", "EMPTY_RESULT")
        if code == 404 else None,
        http_message="Hacker News request failed with HTTP {code}",
        generic_message="Hacker News request failed: {exc}",
    )


def kind_for_hackernews(url):
    """``news.ycombinator.com/item?id=<id>`` → ``"story"``；其它返回 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in {
            "news.ycombinator.com", "hn.algolia.com"}:
        return None
    item_id = urllib.parse.parse_qs(parsed.query).get("id", [""])[0]
    return "story" if _ITEM_ID.match(item_id) else None


def item_url(item_id):
    return f"https://news.ycombinator.com/item?id={item_id}"


def fetch_hackernews_item(url, params=None):
    """读一条 HN 帖子（含顶层评论），返回 AIR 统一 fetch 字典。"""
    params = dict(params or {})
    if kind_for_hackernews(url) is None:
        raise HackerNewsError(f"not a Hacker News item URL: {url}", "INPUT_ERROR")
    item_id = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["id"][0]
    base = params.get("api_base", FIREBASE_BASE).rstrip("/")
    timeout = float(params.get("timeout_s", 20))
    maximum = int(params.get("max_comments", 5))

    item = _json(f"{base}/item/{item_id}.json", timeout,
                 min_interval_ms=int(params.get("min_interval_ms", 200)))
    if not isinstance(item, dict) or not item.get("id"):
        raise HackerNewsError(f"Hacker News item {item_id} was empty", "EMPTY_RESULT")

    parts = []
    title = str(item.get("title") or "")
    if title:
        parts.append(title)
    original = str(item.get("url") or "")
    if original:
        parts.append(f"原文：{original}")
    own_text = htmltext(str(item.get("text") or ""))
    if own_text:
        parts.append(own_text)

    comments = 0
    for kid in (item.get("kids") or [])[:maximum]:
        comment = _json(f"{base}/item/{kid}.json", timeout,
                        min_interval_ms=int(params.get("min_interval_ms", 200)))
        if not isinstance(comment, dict) or comment.get("type") != "comment":
            continue
        text = htmltext(str(comment.get("text") or ""))
        if not text:
            continue
        parts.append(f"[{comment.get('by') or '匿名'}] {text}")
        comments += 1

    text = "\n\n".join(parts).strip()
    if not text:
        raise HackerNewsError(f"Hacker News item {item_id} carried no text", "EMPTY_RESULT")
    return {
        "kind": str(item.get("type") or "story"),
        "title": title,
        "url": item_url(item_id),
        "author": str(item.get("by") or ""),
        "published_at": normalize_datetime(item.get("time"), "epoch"),
        "text": text,
        "score": item.get("score"),
        "descendants": item.get("descendants"),
        "comments_used": comments,
        "text_source": "item+comments",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
