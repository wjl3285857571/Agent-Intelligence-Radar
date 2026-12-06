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
NODE_API = "https://www.v2ex.com/api/nodes/show.json?name={name}"
NODE_TOPICS_API = "https://www.v2ex.com/api/topics/show.json?node_name={name}"
USER_AGENT = "AIR/1.0 (offline read-only fetch)"

_TOPIC_PATH = re.compile(r"^/t/(\d+)")
_NODE_PATH = re.compile(r"^/go/([A-Za-z0-9_-]+)/?$")
# 裸节点名（``python`` / ``qna`` / ``apple``）。只在既不是 hot 也不是 URL 时
# 才当作节点，所以 ``hot`` 仍然走热榜。
_NODE_NAME = re.compile(r"^[A-Za-z0-9_-]+$")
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
    """Return "hot" / "topic" / "node" for V2EX read-only inputs, else None."""
    text = (value or "").strip()
    if not text:
        return None
    if text.lower() in {"hot", "hot.json"}:
        return "hot"
    kind = url_kind(text, _HOSTS, _kind_for_path)
    if kind:
        return kind
    # 裸节点名：没有 scheme、没有斜杠，且不是 hot（上面已拦掉）。
    if "/" not in text and ":" not in text and _NODE_NAME.match(text):
        return "node"
    return None


def _kind_for_path(path):
    if path.rstrip("/").endswith("topics/hot.json"):
        return "hot"
    if _TOPIC_PATH.match(path):
        return "topic"
    if _NODE_PATH.match(path):
        return "node"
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


def _node_name(value):
    """``https://www.v2ex.com/go/python`` 或裸 ``python`` → ``python``。"""
    text = (value or "").strip()
    match = _NODE_PATH.match(urlparse(text).path or "")
    if match:
        return match.group(1)
    if _NODE_NAME.match(text) and text.lower() not in {"hot", "hot.json"}:
        return text
    raise ValueError(f"not a V2EX node input: {value}")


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


def parse_node(node_name, node_data, topics_data):
    """节点信息 + 节点下主题列表 → ``{kind: "node", node: {...}, topics: [...]}``."""
    if not isinstance(node_data, dict) or not node_data.get("name"):
        raise V2exError("node payload has no name")
    if not isinstance(topics_data, list):
        raise V2exError("node topics payload is not a list")
    if not topics_data:
        raise V2exError(f"node {node_name} returned no topics", "EMPTY_RESULT")
    topics = []
    for row in topics_data:
        title = row.get("title")
        url = row.get("url")
        if not title or not url:
            raise V2exError("node topic missing title/url")
        member = row.get("member") or {}
        node = row.get("node") or {}
        topics.append({
            "title": title,
            "url": url,
            "node": node.get("name") or node_name,
            "replies": row.get("replies", 0),
            "author": member.get("username") or "",
            "created_at": _iso(row.get("created")),
        })
    return {
        "kind": "node",
        "node": {
            "name": node_data.get("name"),
            "title": node_data.get("title") or "",
            "url": node_data.get("url") or f"https://www.v2ex.com/go/{node_name}",
            "header": node_data.get("header") or "",
            "topics_count": node_data.get("topics"),
            "avatar": node_data.get("avatar_normal") or node_data.get("avatar_large") or "",
        },
        "topics_url": NODE_TOPICS_API.format(name=node_name),
        "topics": topics,
    }


def _fetch(value, params, get):
    """Shared fetch body: ``get(url)`` is the transport (direct or proxied).

    ``value`` is ``"hot"`` (the daily hot list), a topic URL of the form
    ``https://www.v2ex.com/t/<id>``, or a node (``https://www.v2ex.com/go/<name>``
    or a bare node name).  Topic and node fetches use two API calls, both under
    the shared rate limiter.
    """
    params = params or {}
    kind = kind_for_input(value)
    if kind is None:
        raise ValueError(f"not a V2EX hot/topic/node input: {value}")
    timeout = params.get("timeout_s", 30)
    limiter = _limiter_for(params)
    limiter.reserve()
    if kind == "hot":
        hot_url = HOT_URL if value.lower() in {"hot", "hot.json"} else value
        return parse_hot(get(hot_url))
    if kind == "node":
        name = _node_name(value)
        node_data = get(NODE_API.format(name=name))
        limiter.reserve()
        topics_data = get(NODE_TOPICS_API.format(name=name))
        return parse_node(name, node_data, topics_data)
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


def fetch_v2ex_node(value, params=None):
    """节点浏览：直连官方公开 API 读节点信息 + 节点下主题（``v2ex_direct``）。

    输入是 ``https://www.v2ex.com/go/<name>`` 或裸节点名（``python``）。
    两条请求（``nodes/show.json`` + ``topics/show.json?node_name=``）都在
    共享限流器下；空主题列表 → ``EMPTY_RESULT``，挑战页/坏 JSON →
    ``UPSTREAM_BROKEN``，由注册表链落回 ``v2ex_proxy``。
    """
    params = params or {}
    if kind_for_input(value) != "node":
        raise ValueError(f"not a V2EX node input: {value}")
    timeout = params.get("timeout_s", 30)
    return _fetch(value, params, lambda url: _direct_get(url, timeout))


def fetch_v2ex_node_via_proxy(value, params=None):
    """节点浏览兜底：经 reader 代理读同两条官方 API（``v2ex_proxy``）。"""
    params = params or {}
    if kind_for_input(value) != "node":
        raise ValueError(f"not a V2EX node input: {value}")
    proxy = _proxy_for(params)
    timeout = params.get("timeout_s", 30)
    return _fetch(value, params, lambda url: _extract_json(_proxy_get(url, proxy, timeout)))
