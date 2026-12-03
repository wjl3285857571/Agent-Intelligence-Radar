"""Bluesky（AT Protocol）公开 AppView：搜索与单帖读取的共享底层。

卡里提示的 ``public.api.bsky.app`` 在本机实测 ``HTTP 403``（返回一张
bunny.net 的 403 拦截页，见 docs/channel-status.md），官方 AppView 的等价主机
``api.bsky.app`` 匿名读同一组 XRPC 接口正常（searchPosts / resolveHandle /
getPostThread 均 200）。所以通道的 api_base 用 ``api.bsky.app``，仍不登录、
不带任何 token。
"""

import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, http_json, normalize_datetime

API_BASE = "https://api.bsky.app"
CHANNEL_SEARCH = "bsky_search"
CHANNEL_POST = "bsky_post"


class BlueskyError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


_limiter_lock = __import__("threading").Lock()
_limiter = None


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 500))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = RateLimiter(minimum)
        return _limiter


def _http_error(code):
    if code == 400:
        return "Bluesky rejected the request (HTTP 400)", "INPUT_ERROR"
    if code == 404:
        return "Bluesky record not found (HTTP 404)", "EMPTY_RESULT"
    return None


def _xrpc(method, query, params):
    base = params.get("api_base", API_BASE).rstrip("/")
    url = f"{base}/xrpc/{method}?{urllib.parse.urlencode(query)}"
    _limiter_for(params).reserve()
    request = urllib.request.Request(url, headers={
        "Accept": "application/json", "User-Agent": "AIR/1.0 (public API)"})
    return http_json(
        request, max(1, int(float(params.get("timeout_s", 20)))),
        error_factory=BlueskyError, http_error=_http_error,
        http_message="Bluesky request failed with HTTP {code}",
        generic_message="Bluesky request failed: {exc}",
    )


def search_payload(query, params):
    payload = _xrpc("app.bsky.feed.searchPosts", {
        "q": query, "limit": int(params.get("page_size", 10)),
    }, params)
    posts = payload.get("posts") if isinstance(payload, dict) else None
    if not isinstance(posts, list):
        raise BlueskyError("Bluesky search response has no posts list", "UPSTREAM_BROKEN")
    return posts


def resolve_handle(handle, params):
    payload = _xrpc("com.atproto.identity.resolveHandle", {"handle": handle}, params)
    did = payload.get("did") if isinstance(payload, dict) else None
    if not did:
        raise BlueskyError(f"Bluesky could not resolve handle {handle}", "EMPTY_RESULT")
    return str(did)


def thread_payload(uri, params):
    payload = _xrpc("app.bsky.feed.getPostThread", {"uri": uri, "depth": 0}, params)
    thread = payload.get("thread") if isinstance(payload, dict) else None
    if not isinstance(thread, dict) or not isinstance(thread.get("post"), dict):
        raise BlueskyError(f"Bluesky thread {uri} carried no post", "EMPTY_RESULT")
    return thread["post"]


def post_url(handle, rkey):
    return f"https://bsky.app/profile/{handle}/post/{rkey}"


def parse_post_url(url):
    """``bsky.app/profile/<handle>/post/<rkey>`` → ``(handle, rkey)``；否则 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or host not in {"bsky.app", "www.bsky.app"}:
        return None
    parts = [part for part in (parsed.path or "").split("/") if part]
    if len(parts) == 4 and parts[0] == "profile" and parts[2] == "post":
        return parts[1], parts[3]
    return None


def kind_for_bluesky(url):
    return "post" if parse_post_url(url) else None


def uri_for(handle, rkey, params):
    did = handle if handle.startswith("did:") else resolve_handle(handle, params)
    return f"at://{did}/app.bsky.feed.post/{rkey}"


def fetch_bluesky_post(url, params=None):
    """读一条 Bluesky 帖子正文，返回 AIR 统一 fetch 字典。"""
    params = dict(params or {})
    parsed = parse_post_url(url)
    if parsed is None:
        raise BlueskyError(f"not a Bluesky post URL: {url}", "INPUT_ERROR")
    handle, rkey = parsed
    post = thread_payload(uri_for(handle, rkey, params), params)
    record = post.get("record") if isinstance(post.get("record"), dict) else {}
    text = str(record.get("text") or "").strip()
    if not text:
        raise BlueskyError(f"Bluesky post {rkey} carried no text", "EMPTY_RESULT")
    author = post.get("author") if isinstance(post.get("author"), dict) else {}
    return {
        "kind": "post",
        "title": text.splitlines()[0][:80],
        "url": post_url(str(author.get("handle") or handle), rkey),
        "author": str(author.get("handle") or handle),
        "published_at": normalize_datetime(record.get("createdAt"), "iso"),
        "text": text,
        "text_source": "record_text",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
