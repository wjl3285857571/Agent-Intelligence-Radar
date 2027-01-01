"""Reddit 帖子详情 / 评论：JSON 路线（代理位）+ 游客态浏览器桥。

两条能力，各两条通道（registry 顺序即优先级）：

* ``fetch_reddit_post`` —— ``reddit_post_json`` → ``reddit_post_browser``
* ``fetch_reddit_comments`` —— ``reddit_comments_json`` → ``reddit_comments_browser``

**为什么 JSON 通道要代理**：2026-12-06 实测本机直连
``https://www.reddit.com/.../<id>.json`` 是 HTTP 403（服务器 IP 被 Reddit 拦，
返回的是 HTML 拦截页，不是 listing JSON），``search.json`` 同样 403。所以
JSON 通道只有在配了 ``AIR_REDDIT_PROXY`` 时才有意义；没配时它报
``NEED_CONFIG``（缺配置，不是缺登录），由链式路由落到浏览器通道。

``AIR_REDDIT_PROXY`` 两种写法（都在 README「Reddit」一节有说明）：

* 以 ``/`` 结尾的 http(s) 前缀 —— 当 reader/relay 用，请求发到
  ``<前缀>/https://www.reddit.com<path>.json``（与 ``AIR_V2EX_PROXY`` 同语义；
  2026-12-06 实测 ``r.jina.ai`` 自己也被 Reddit 403，这条路只在自建 relay 上才有意义）；
* 其它（``127.0.0.1:7890`` / ``http://127.0.0.1:7890``）—— 当 HTTP 正向代理用，
  请求仍直指 reddit，经代理转发（**Reddit 拦的是来源 IP，所以这是唯一现实的选择**）。

**浏览器通道**读的是游客态页面渲染结果（``shreddit-post`` /
``shreddit-comment`` 的 light DOM）。游客看到的楼层数可能少于
``comment_count``（实测 100/195），这种情况如实给 ``login_limited=true`` 和
两个数，不把「需要登录才展开」说成「没有回复」。

全程不读 cookie、不代登、不解验证码；请求次数只走 ``http_json`` 的
``note_http_request`` 记账（JSON 路线），浏览器路线一次导航一次记账。
"""

import json
import os
import re
import threading
import time
import urllib.request
from urllib.parse import urlparse

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError, RateLimiter, http_json, normalize_datetime
from ..errors import ErrorClass
from ..fetch.browser import _command

PROXY_ENV = "AIR_REDDIT_PROXY"
USER_AGENT = "AIR/1.0 (offline read-only fetch)"
POST_CHANNEL_JSON = "reddit_post_json"
POST_CHANNEL_BROWSER = "reddit_post_browser"
COMMENTS_CHANNEL_JSON = "reddit_comments_json"
COMMENTS_CHANNEL_BROWSER = "reddit_comments_browser"

_HOSTS = {"www.reddit.com", "reddit.com", "old.reddit.com"}
_COMMENT_PATH = re.compile(r"^/r/([^/]+)/comments/([A-Za-z0-9]+)")
_IMAGE_URL = re.compile(r"\.(?:jpe?g|png|gif|webp)(?:\?|$)", re.IGNORECASE)

_limiter_lock = threading.Lock()
_limiter = None


class RedditError(PlatformError):
    """Reddit 通道的失败：AIR 错误类 + reason。"""

    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN.value):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    """与 v2ex 同款：clock/sleep 走本模块的注入点，便于离线用例打桩。"""

    def __init__(self, min_interval_ms=3000):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 3000))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def _match(value):
    """Reddit 帖子 URL → (subreddit, post_id)，其它输入返回 None。"""
    try:
        parsed = urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOSTS:
        return None
    match = _COMMENT_PATH.match(parsed.path or "")
    return (match.group(1), match.group(2)) if match else None


def post_id(value):
    """``.../r/<sub>/comments/<id>/...`` → id，其它输入返回 None。"""
    match = _match(value)
    return match[1] if match else None


def kind_for_input(value):
    """Reddit 帖子 URL → ``"post"``，其它返回 None。"""
    return "post" if post_id(value) else None


def json_url(value, params=None):
    """帖子 URL → 官方 listing JSON 地址（``<path>.json``）。"""
    match = _match(value)
    if match is None:
        raise RedditError("not a Reddit post URL", ErrorClass.INPUT_ERROR)
    subreddit, pid = match
    params = params or {}
    limit = int(params.get("max_comments", 200))
    sort = str(params.get("sort") or "top")
    return (f"https://www.reddit.com/r/{subreddit}/comments/{pid}.json"
            f"?limit={limit}&sort={sort}&raw_json=1")


def _proxy_for(params):
    return str(params.get("proxy") or os.environ.get(params.get("proxy_env") or PROXY_ENV) or "").strip()


def _require_proxy(params):
    proxy = _proxy_for(params)
    if not proxy:
        raise RedditError(
            "reddit_proxy_not_configured: 直连 reddit.com/*.json 实测 HTTP 403，"
            f"请设置 {PROXY_ENV}（正向代理如 http://127.0.0.1:7890；reader 前缀 "
            "r.jina.ai 实测同样被 Reddit 403，别指望它），或用浏览器桥通道",
            ErrorClass.NEED_CONFIG)
    return proxy


def _get_json(url, proxy, timeout):
    """按代理写法发一次请求并解析 JSON（HTTP/结构错误都变成领域错误）。"""
    request = urllib.request.Request(url, headers={
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
    })
    if proxy.endswith("/"):
        # reader / relay 前缀：整条 URL 拼在后面。
        request = urllib.request.Request(
            proxy.rstrip("/") + "/" + url,
            headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    else:
        host = proxy.split("://", 1)[-1]
        request.set_proxy(host, "http")
    text = http_json(
        request, timeout, error_factory=RedditError,
        http_error=lambda code: ("reddit_blocked: HTTP 403（Reddit 匿名 .json 已关停或代理未生效）",
                                 ErrorClass.PLATFORM_BLOCKED.value) if code == 403 else None,
        http_message="reddit request failed with HTTP {code}",
        generic_message="reddit request failed: {exc}",
        decode="text")
    return _extract_json(text)


def _extract_json(text):
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        pass
    lowered = text.lower()
    if "<html" in lowered or "whoa there" in lowered or "blocked" in lowered:
        raise RedditError("reddit_blocked: 返回的是拦截页而不是 JSON",
                          ErrorClass.PLATFORM_BLOCKED)
    raise RedditError("reddit JSON payload is not valid JSON")


def _listing(payload, index):
    if not isinstance(payload, list) or len(payload) <= index:
        raise RedditError("reddit listing payload has an unexpected shape")
    data = (payload[index] or {}).get("data") if isinstance(payload[index], dict) else None
    if not isinstance(data, dict):
        raise RedditError("reddit listing payload has no data object")
    children = data.get("children")
    if not isinstance(children, list):
        raise RedditError("reddit listing payload has no children list")
    return children


def _row(*, comment_id, author, score, permalink, created_at, content, parent_id, depth, deleted):
    return {
        "comment_id": comment_id,
        "author": author,
        "score": score,
        "depth": depth,
        "parent_id": parent_id,
        "permalink": permalink,
        "created_at": created_at,
        "content": content,
        "deleted": deleted,
        "sub_comments": [],
    }


def _int_or_none(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def parse_post(payload):
    """listing JSON → 帖子正文 + 元数据。"""
    children = _listing(payload, 0)
    post = next((child.get("data") for child in children
                 if isinstance(child, dict) and child.get("kind") == "t3"), None)
    if not isinstance(post, dict):
        raise RedditError("reddit listing carries no post (t3) item")
    selftext = str(post.get("selftext") or "").strip()
    link = str(post.get("url_overridden_by_dest") or post.get("url") or "").strip()
    if selftext:
        text, source = selftext, "selftext"
    elif link:
        text, source = link, "link_url"
    else:
        raise RedditError("reddit post has neither self text nor a link", ErrorClass.EMPTY_RESULT)
    images = [link] if link and _IMAGE_URL.search(link) else []
    return {
        "id": str(post.get("id") or ""),
        "title": str(post.get("title") or "").strip(),
        "text": text,
        "text_source": source,
        "images": images,
        "author": str(post.get("author") or ""),
        "subreddit": str(post.get("subreddit_name_prefixed") or ""),
        "score": _int_or_none(post.get("score")),
        "upvote_ratio": post.get("upvote_ratio") if isinstance(post.get("upvote_ratio"), float) else None,
        "comment_count": _int_or_none(post.get("num_comments")),
        "created_at": normalize_datetime(post.get("created_utc"), "auto"),
        "permalink": str(post.get("permalink") or ""),
        "post_type": "self" if post.get("is_self") else "link",
        "login_limited": False,
        "complete": True,
        "meta": {"route": "json", "text_len": len(text)},
    }


def _walk_json(children, rows, more, depth=0, max_comments=200):
    for child in children:
        if len(rows) >= max_comments:
            return
        if not isinstance(child, dict):
            continue
        kind = child.get("kind")
        raw = child.get("data")
        data = raw if isinstance(raw, dict) else {}
        if kind == "t1":
            content = str(data.get("body") or "").strip()
            rows.append(_row(
                comment_id=str(data.get("id") or ""),
                author=str(data.get("author") or ""),
                score=_int_or_none(data.get("score")),
                permalink=str(data.get("permalink") or ""),
                created_at=normalize_datetime(data.get("created_utc"), "auto"),
                content=content,
                parent_id=str(data.get("parent_id") or "").replace("t1_", ""),
                depth=depth,
                deleted=content in {"", "[deleted]", "[removed]"},
            ))
            replies = data.get("replies")
            if isinstance(replies, dict):
                nested = ((replies.get("data") or {}).get("children") or [])
                _walk_json(nested, rows, more, depth + 1, max_comments)
        elif kind == "more":
            # 「还有 N 条没展开」：不是「没有回复」，单独计数。
            more.append(len(data.get("children") or []))


def assemble(rows):
    """扁平评论（带 parent_id）→ 根评论 + 二级（及更深）回复树。"""
    by_id = {}
    for row in rows:
        row.setdefault("sub_comments", [])
        if row.get("comment_id"):
            by_id[row["comment_id"]] = row
    roots = []
    for row in rows:
        parent = by_id.get(row.get("parent_id") or "")
        if parent is not None and parent is not row:
            parent["sub_comments"].append(row)
        else:
            roots.append(row)
    return roots


def _comments_result(rows, more, comment_count, meta):
    roots = assemble(rows)
    visible = len(rows)
    sub_total = visible - len(roots)
    limited = bool(comment_count is not None and comment_count > visible)
    if not rows:
        raise RedditError("no_comments", ErrorClass.EMPTY_RESULT)
    meta = dict(meta or {})
    meta["root_comments"] = len(roots)
    return {
        "comment_count": comment_count,
        "comments": roots,
        "visible_comment_count": visible,
        "sub_comment_count": sub_total,
        "sub_comments_available": sub_total > 0,
        # 上游自己说「还有没展开的」（more 项）或游客看到的比总数少：都如实标出来。
        "more_available": bool(more) or limited,
        "login_limited": limited,
        "complete": True,
        "meta": meta,
    }


def _json_comments(payload, params):
    """一次 listing 响应 → (扁平评论, more 计数, 帖子评论总数)。"""
    rows, more = [], []
    _walk_json(_listing(payload, 1), rows, more,
               max_comments=int(params.get("max_comments", 200)))
    children = _listing(payload, 0)
    post = next((child.get("data") for child in children
                 if isinstance(child, dict) and child.get("kind") == "t3"), {}) or {}
    return rows, more, _int_or_none(post.get("num_comments"))


def fetch_reddit_post_json(url, params=None):
    """JSON 路线（通道 ``reddit_post_json``）：需 ``AIR_REDDIT_PROXY``。"""
    params = dict(params or {})
    proxy = _require_proxy(params)
    limiter = _limiter_for(params)
    limiter.reserve()
    payload = _get_json(json_url(url, params), proxy, float(params.get("timeout_s", 30)))
    result = parse_post(payload)
    result["url"] = url
    result["final_url"] = url
    return result


def fetch_reddit_comments_json(url, params=None):
    """JSON 路线（通道 ``reddit_comments_json``）：一次请求同时给帖子与评论树。"""
    params = dict(params or {})
    proxy = _require_proxy(params)
    limiter = _limiter_for(params)
    limiter.reserve()
    payload = _get_json(json_url(url, params), proxy, float(params.get("timeout_s", 30)))
    post = parse_post(payload)
    result = _comments_result(*_json_comments(payload, params),
                              meta={"route": "json", "root_comments": 0})
    result["url"] = url
    result["final_url"] = url
    result["id"] = post["id"]
    result["title"] = post["title"]
    return result


def _error_class_from(payload):
    declared = payload.get("error_class")
    if not declared:
        return ErrorClass.UPSTREAM_BROKEN
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def _run(url, params, mode, channel_id):
    """跑一次游客态桥；机械失败与声明失败都在这里变成领域错误。"""
    text = (url or "").strip()
    if not post_id(text):
        raise RedditError(f"unsupported_url:{channel_id}", ErrorClass.INPUT_ERROR)
    params = dict(params or {})
    params.setdefault("command_env", "AIR_BROWSER_CMD_REDDIT")
    # Match the registry contract: a platform-specific bridge variable wins,
    # while the shared AIR_BROWSER_CMD remains the documented fallback.
    params.setdefault("fallback_command_env", "AIR_BROWSER_CMD")
    try:
        command = _command(params)
    except Exception as exc:  # BrowserFetchError：没配桥是 NEED_CONFIG，不是上游坏
        raise RedditError(str(exc), getattr(exc, "error_class", ErrorClass.NEED_CONFIG.value)) from None
    env = {**os.environ, "AIR_REDDIT_MODE": mode}
    with slot("reddit"):
        result = run_bridge(
            command, text, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: RedditError(reason, error_class),
            env=env,
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise RedditError(payload.get("reason") or "browser_driver_error",
                          _error_class_from(payload))
    if result.login_required:
        raise RedditError(f"login_required:{channel_id}", ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise RedditError("platform_challenge", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise RedditError("truncated_text", ErrorClass.UPSTREAM_BROKEN)
    if not isinstance(payload.get("post"), dict):
        raise RedditError("invalid_browser_results", ErrorClass.UPSTREAM_BROKEN)
    return payload, result.elapsed_ms, command[0]


def _browser_post(payload):
    post = payload.get("post") or {}
    body = str(post.get("body") or "").strip()
    media = [str(item) for item in (post.get("media") or []) if isinstance(item, str)]
    permalink = str(post.get("permalink") or "")
    if body:
        text, source = body, "dom_selftext"
    elif media:
        text, source = media[0], "media_url"
    elif permalink:
        text, source = "https://www.reddit.com" + permalink, "link_url"
    else:
        raise RedditError("empty_post_text", ErrorClass.EMPTY_RESULT)
    return {
        "id": str(post.get("id") or ""),
        "title": str(post.get("title") or "").strip(),
        "text": text,
        "text_source": source,
        "images": media,
        "author": str(post.get("author") or ""),
        "subreddit": str(post.get("subreddit") or ""),
        "score": _int_or_none(post.get("score")),
        "upvote_ratio": post.get("upvote_ratio") if isinstance(post.get("upvote_ratio"), float) else None,
        "comment_count": _int_or_none(post.get("comment_count")),
        "created_at": normalize_datetime(post.get("created_at"), "auto"),
        "permalink": permalink,
        "post_type": str(post.get("post_type") or ""),
    }


def fetch_reddit_post(url, params=None):
    """浏览器路线（通道 ``reddit_post_browser``）：游客态读详情页。"""
    payload, elapsed_ms, driver = _run(url, params, "post", POST_CHANNEL_BROWSER)
    result = _browser_post(payload)
    raw_state = payload.get("state")
    state = raw_state if isinstance(raw_state, dict) else {}
    result.update({
        "url": url,
        "final_url": state.get("final_url") or url,
        "login_limited": False,
        "complete": True,
        "meta": {"route": "browser", "driver": driver, "elapsed_ms": elapsed_ms,
                 "text_len": len(result["text"]), "body_len": state.get("body_len", 0)},
    })
    return result


def fetch_reddit_comments(url, params=None):
    """浏览器路线（通道 ``reddit_comments_browser``）：游客态读楼层与楼中楼。"""
    payload, elapsed_ms, driver = _run(url, params, "comments", COMMENTS_CHANNEL_BROWSER)
    post = _browser_post(payload)
    rows = []
    for item in payload.get("comments") or []:
        if not isinstance(item, dict):
            continue
        rows.append(_row(
            comment_id=str(item.get("id") or ""),
            author=str(item.get("author") or ""),
            score=_int_or_none(item.get("score")),
            permalink=str(item.get("permalink") or ""),
            created_at=normalize_datetime(item.get("created_at"), "auto"),
            content=str(item.get("content") or "").strip(),
            parent_id=str(item.get("parent_id") or ""),
            depth=_int_or_none(item.get("depth")),
            deleted=bool(item.get("deleted")),
        ))
    result = _comments_result(rows, [], post["comment_count"], {
        "route": "browser", "driver": driver, "elapsed_ms": elapsed_ms,
        "root_comments": 0, "captured": len(rows),
    })
    raw_state = payload.get("state")
    state = raw_state if isinstance(raw_state, dict) else {}
    result.update({
        "url": url,
        "final_url": state.get("final_url") or url,
        "id": post["id"],
        "title": post["title"],
    })
    result["meta"]["root_comments"] = len(result["comments"])
    return result
