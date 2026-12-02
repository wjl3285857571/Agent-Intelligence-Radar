"""V2EX read-only fetch: official public API first, reader proxy as fallback.

Two transports, two registry channels (``v2ex_direct`` then ``v2ex_proxy``):

* ``v2ex_direct`` talks to ``https://www.v2ex.com/api/topics/...`` directly.
  2026-12-02 实测：匿名直连 hot.json 与 show.json 都是 HTTP 200 + 真实 JSON
  （把 2026-11-30 那次「直连撞 Cloudflare 盾」的结论推翻了，所以它升为主路）。
* ``v2ex_proxy`` keeps the reader-proxy route (default ``https://r.jina.ai/``)
  as the fallback for when a direct call is challenged or throttled.

Offline contract: responses that are Cloudflare challenge pages or invalid
JSON fail honestly (UPSTREAM_BROKEN) so the chain can fall back; an empty
topic list fails with EMPTY_RESULT.  Structured fields are taken only from the
V2EX JSON API payload — a proxy's markdown wrapper is never used to fabricate
data.
"""

import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timezone
from urllib.parse import urlparse


from ..common import PlatformError, RateLimiter, http_json, url_kind

PROXY_DEFAULT = "https://r.jina.ai/"
PROXY_ENV = "AIR_V2EX_PROXY"
HOT_URL = "https://www.v2ex.com/api/topics/hot.json"
TOPIC_API = "https://www.v2ex.com/api/topics/show.json?id={topic_id}"
REPLIES_API = "https://www.v2ex.com/api/replies/show.json?topic_id={topic_id}"
USER_AGENT = "AIR/1.0 (offline read-only fetch)"

_TOPIC_PATH = re.compile(r"^/t/(\d+)")
_HOSTS = {"www.v2ex.com", "v2ex.com"}
# Cloudflare challenge / bot-wall page markers (checked only when the body
# fails to parse as JSON, so legit topics about Cloudflare don't trip it).
_CHALLENGE_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "challenge-platform",
    "checking your browser",
)

_limiter_lock = threading.Lock()
_limiter = None


class V2exError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    """Module binding of the shared limiter: clock/sleep resolve through this
    module's ``_clock``/``_sleep`` so monkeypatched injection points keep
    working even for cached instances."""

    def __init__(self, min_interval_ms=3000):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 3000))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def kind_for_input(value):
    """Return "hot" / "topic" for V2EX read-only inputs, else None."""
    text = (value or "").strip()
    if not text:
        return None
    if text.lower() in {"hot", "hot.json"}:
        return "hot"
    return url_kind(text, _HOSTS, _kind_for_path)


def _kind_for_path(path):
    if path.rstrip("/").endswith("topics/hot.json"):
        return "hot"
    if _TOPIC_PATH.match(path):
        return "topic"
    return None


def _proxy_for(params):
    return (params.get("proxy") or os.environ.get(params.get("proxy_env") or PROXY_ENV)
            or PROXY_DEFAULT)


def _direct_get(url, timeout):
    """直连官方公开 API：返回解析后的 JSON（挑战页/坏 JSON → UPSTREAM_BROKEN）。"""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    text = http_json(request, timeout, error_factory=V2exError,
                     http_error=lambda code: (
                         f"v2ex direct request failed with HTTP {code}", "UPSTREAM_BROKEN"),
                     http_message="v2ex direct request failed with HTTP {code}",
                     generic_message="v2ex direct request failed: {exc}",
                     decode="text")
    return _extract_json(text)


def _proxy_get(url, proxy, timeout):
    request = urllib.request.Request(
        proxy.rstrip("/") + "/" + url, headers={"User-Agent": USER_AGENT})
    return http_json(request, timeout, error_factory=V2exError,
                     http_error=lambda code: ("v2ex resource not found via proxy (HTTP 404)",
                                              "EMPTY_RESULT") if code == 404 else None,
                     http_message="v2ex proxy request failed with HTTP {code}",
                     generic_message="v2ex proxy request failed: {exc}",
                     decode="text")


def _extract_json(text):
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        pass
    lowered = text.lower()
    for marker in _CHALLENGE_MARKERS:
        if marker in lowered:
            raise V2exError(
                "proxy returned a Cloudflare challenge page, not V2EX data",
                "UPSTREAM_BROKEN")
    # Reader proxies (r.jina.ai) wrap the payload in a markdown envelope;
    # the real V2EX JSON starts after "Markdown Content:".
    match = re.search(r"Markdown Content:\s*", text)
    if match:
        try:
            return json.loads(text[match.end():].strip())
        except json.JSONDecodeError as exc:
            raise V2exError(f"proxy payload after Markdown Content is not valid JSON: {exc}") from exc
    raise V2exError("proxy response is not valid JSON and carries no Markdown Content header")


def _iso(value):
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc).isoformat()
    except (TypeError, ValueError):
        return None


def _require_id(value):
    match = _TOPIC_PATH.match(urlparse(value).path or "")
    if not match:
        raise ValueError(f"not a V2EX topic URL: {value}")
    return match.group(1)


def parse_hot(data):
    if not isinstance(data, list):
        raise V2exError("hot payload is not a list")
    if not data:
        raise V2exError("hot list is empty", "EMPTY_RESULT")
    topics = []
    for row in data:
        title = row.get("title")
        url = row.get("url")
        if not title or not url:
            raise V2exError("hot topic missing title/url")
        member = row.get("member") or {}
        node = row.get("node") or {}
        topics.append({
            "title": title,
            "url": url,
            "node": node.get("name") or "",
            "replies": row.get("replies", 0),
            "author": member.get("username") or "",
            "created_at": _iso(row.get("created")),
        })
    return {"kind": "hot", "topics": topics}


def parse_topic(url, data, replies_data, max_replies):
    if not isinstance(data, list) or not data:
        raise V2exError("topic payload is empty", "EMPTY_RESULT")
    topic = data[0]
    title = topic.get("title")
    if not title:
        raise V2exError("topic payload has no title")
    if not isinstance(replies_data, list):
        raise V2exError("replies payload is not a list")
    replies = []
    for row in replies_data[:max_replies]:
        member = row.get("member") or {}
        replies.append({
            "author": member.get("username") or "",
            "content": (row.get("content") or "").strip(),
            "created_at": _iso(row.get("created")),
        })
    member = topic.get("member") or {}
    return {
        "kind": "topic",
        "url": url,
        "title": title,
        "author": member.get("username") or "",
        "created_at": _iso(topic.get("created")),
        "content": (topic.get("content") or "").strip(),
        "reply_count": topic.get("replies", len(replies)),
        "replies": replies,
    }


def _fetch(value, params, get):
    """Shared fetch body: ``get(url)`` is the transport (direct or proxied).

    ``value`` is either ``"hot"`` (the daily hot list) or a topic URL of the
    form ``https://www.v2ex.com/t/<id>``.  Topic fetches use two API calls
    (topic + replies), both under the shared rate limiter.
    """
    params = params or {}
    kind = kind_for_input(value)
    if kind is None:
        raise ValueError(f"not a V2EX hot/topic input: {value}")
    timeout = params.get("timeout_s", 30)
    limiter = _limiter_for(params)
    limiter.reserve()
    if kind == "hot":
        hot_url = HOT_URL if value.lower() in {"hot", "hot.json"} else value
        return parse_hot(get(hot_url))
    topic_id = _require_id(value)
    data = get(TOPIC_API.format(topic_id=topic_id))
    limiter.reserve()
    replies_data = get(REPLIES_API.format(topic_id=topic_id))
    return parse_topic(value, data, replies_data, int(params.get("max_replies", 20)))


def fetch_v2ex(value, params=None):
    """主路：直连 V2EX 官方公开 API（channel ``v2ex_direct``）。"""
    params = params or {}
    timeout = params.get("timeout_s", 30)
    return _fetch(value, params, lambda url: _direct_get(url, timeout))


def fetch_v2ex_via_proxy(value, params=None):
    """兜底：经 reader 代理读 V2EX API（channel ``v2ex_proxy``）。"""
    params = params or {}
    proxy = _proxy_for(params)
    timeout = params.get("timeout_s", 30)
    return _fetch(value, params, lambda url: _extract_json(_proxy_get(url, proxy, timeout)))
