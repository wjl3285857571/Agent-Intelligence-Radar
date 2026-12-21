"""Reddit Arctic Shift 历史归档通道（关键词搜索 + 评论树拉取）。

定位：**历史/归档检索通道（非实时）**，全程免登录、免代理，直接访问公开的
Arctic Shift 归档 API（``https://arctic-shift.photon-reddit.com``）。

与官方实时接口的边界（实测 2026-12-08 / 2026-12-16）：
* 关键词搜索（``/api/posts/search``）上游要求至少带 ``subreddit`` 或 ``author``，
  支持查询里写 ``r/<sub> <关键词>``、``subreddit:<sub> <关键词>``、``after:YYYY-MM-DD``、
  ``before:YYYY-MM-DD``，或由 ``AIR_REDDIT_SUBREDDIT`` 提供默认版块；
* 超活跃版块（如 ``r/LocalLLaMA``）或跨度过宽的标题检索易触发上游 **HTTP 422**
  （``Timeout. Maybe slow down a bit``），通道自动附默认时间窗（默认近 7 天），
  触发 422 时报 ``TIMEOUT`` 并给出明确降级提示（缩小时间窗 / 换小版块 / 回退浏览器桥）；
* 评论拉取（``/api/comments/tree?link_id=<post_id>``）按帖子 ID 拉归档评论树，
  结果标注 ``archive_only=True``、``freshness="archive"``，不冒充实时全量评论。
"""

import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

from ..common import PlatformError, RateLimiter, normalize_datetime, note_http_request
from ..errors import ErrorClass
from ..fetch.reddit import RedditError, _match

ARCTIC_SHIFT_BASE = "https://arctic-shift.photon-reddit.com"
CHANNEL_SEARCH = "reddit_arctic_shift"
CHANNEL_POST = "reddit_post_arctic_shift"
CHANNEL_COMMENTS = "reddit_comments_arctic_shift"
USER_AGENT = "AIR/1.0 (Arctic Shift archive read-only)"
DEFAULT_AFTER_DAYS = 7
SUBREDDIT_ENV = "AIR_REDDIT_SUBREDDIT"

_SUBREDDIT_TOKEN = re.compile(r"^(?:r/|subreddit:)([A-Za-z0-9_]{2,32})$", re.IGNORECASE)
_AFTER_TOKEN = re.compile(r"^after:([^\s]+)$", re.IGNORECASE)
_BEFORE_TOKEN = re.compile(r"^before:([^\s]+)$", re.IGNORECASE)
_RAW_POST_ID = re.compile(r"^(?:t3_)?([A-Za-z0-9]{4,12})$")

_limiter_lock = threading.Lock()
_limiter = None


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    def __init__(self, min_interval_ms=1500):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int((params or {}).get("min_interval_ms", 1500))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def parse_arctic_query(query, default_subreddit=None):
    """从查询串拆出 ``(subreddit, title, after, before)``。

    支持：
    * ``r/LLMDevs agent`` → ``("LLMDevs", "agent", None, None)``
    * ``subreddit:LocalLLaMA after:2026-12-10 quantization``
    * ``r/LLMDevs`` → ``("LLMDevs", "", None, None)``（拉版块近期归档帖）
    """
    subreddit = None
    after = None
    before = None
    terms = []
    for token in str(query or "").split():
        m_sub = _SUBREDDIT_TOKEN.match(token)
        if m_sub and subreddit is None:
            subreddit = m_sub.group(1)
            continue
        m_after = _AFTER_TOKEN.match(token)
        if m_after and after is None:
            after = m_after.group(1)
            continue
        m_before = _BEFORE_TOKEN.match(token)
        if m_before and before is None:
            before = m_before.group(1)
            continue
        terms.append(token)
    if not subreddit:
        fallback = (default_subreddit or os.environ.get(SUBREDDIT_ENV) or "").strip()
        if fallback.lower().startswith("r/"):
            fallback = fallback[2:]
        subreddit = fallback or None
    return subreddit, " ".join(terms).strip(), after, before


def _get_json(url, timeout=15):
    request = urllib.request.Request(
        url,
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"},
    )
    note_http_request(request.full_url)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        body = ""
        try:
            body = exc.read().decode("utf-8", errors="replace")
        except Exception:
            pass
        error_msg = ""
        try:
            parsed = json.loads(body) if body else {}
            if isinstance(parsed, dict):
                error_msg = str(parsed.get("error") or "")
        except json.JSONDecodeError:
            error_msg = body[:200]
        if exc.code == 422:
            raise RedditError(
                f"arctic_shift_timeout (HTTP 422): 归档检索超时"
                f"{f'（{error_msg}）' if error_msg else ''}。"
                "Arctic Shift 为历史归档检索、非实时，超活跃版块（如 r/LocalLLaMA）"
                "标题搜索易超时；请缩小时间窗（如加 after:YYYY-MM-DD）、换小版块，"
                "或回退浏览器桥通道（reddit_search）。",
                ErrorClass.TIMEOUT,
            ) from exc
        if exc.code == 429:
            raise RedditError(
                f"arctic_shift_rate_limited (HTTP 429): {error_msg or 'rate limited'}",
                ErrorClass.RATE_LIMITED,
            ) from exc
        raise RedditError(
            f"arctic_shift_http_{exc.code}: {error_msg or exc.reason}",
            ErrorClass.UPSTREAM_BROKEN,
        ) from exc
    except TimeoutError as exc:
        raise RedditError(
            f"arctic_shift_timeout: 请求超过 {timeout}s（历史归档检索、非实时）；"
            "请缩小时间窗或回退浏览器桥通道。",
            ErrorClass.TIMEOUT,
        ) from exc
    except Exception as exc:
        if "timed out" in str(exc).lower():
            raise RedditError(
                f"arctic_shift_timeout: 请求超过 {timeout}s（历史归档检索、非实时）；"
                "请缩小时间窗或回退浏览器桥通道。",
                ErrorClass.TIMEOUT,
            ) from exc
        raise RedditError(f"arctic_shift_request_failed: {exc}", ErrorClass.UPSTREAM_BROKEN) from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise RedditError(f"arctic_shift_invalid_json: {exc}", ErrorClass.UPSTREAM_BROKEN) from exc
    if not isinstance(payload, dict):
        raise RedditError("arctic_shift_invalid_payload", ErrorClass.UPSTREAM_BROKEN)
    if payload.get("error"):
        err = str(payload["error"])
        if "timeout" in err.lower():
            raise RedditError(
                f"arctic_shift_timeout: {err}（历史归档检索、非实时，请缩小时间窗或回退浏览器桥）",
                ErrorClass.TIMEOUT,
            )
        raise RedditError(f"arctic_shift_error: {err}", ErrorClass.UPSTREAM_BROKEN)
    return payload


def _epoch_iso(value):
    if value is None:
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OSError, OverflowError):
        return normalize_datetime(value, "auto")


def search_reddit_arctic_shift(query, params=None):
    """通过 Arctic Shift 归档 API 按版块搜索历史帖子，返回契约行列表。"""
    params = dict(params or {})
    subreddit, title, after, before = parse_arctic_query(
        query, default_subreddit=params.get("default_subreddit")
    )
    if not subreddit:
        raise RedditError(
            "arctic_shift_requires_subreddit: Arctic Shift 历史归档检索需指定版块"
            "（例如 'r/LLMDevs agent'），或设置 AIR_REDDIT_SUBREDDIT；"
            "未指定版块时将回退浏览器桥通道。",
            ErrorClass.INPUT_ERROR,
        )

    base = str(params.get("base_url") or ARCTIC_SHIFT_BASE).rstrip("/")
    limit = max(1, min(int(params.get("limit", 25)), 100))
    timeout = float(params.get("timeout_s", 15))
    query_params = {
        "subreddit": subreddit,
        "limit": str(limit),
        "sort": "desc",
    }
    if title:
        query_params["title"] = title
        if not after and not before:
            days = int(params.get("default_after_days", DEFAULT_AFTER_DAYS))
            if days > 0:
                after = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%d")
    if after:
        query_params["after"] = str(after)
    if before:
        query_params["before"] = str(before)

    url = f"{base}/api/posts/search?{urllib.parse.urlencode(query_params)}"
    limiter = _limiter_for(params)
    limiter.reserve()
    payload = _get_json(url, timeout=timeout)

    items = payload.get("data")
    if not isinstance(items, list):
        raise RedditError("arctic_shift_invalid_data", ErrorClass.UPSTREAM_BROKEN)
    rows = []
    for post in items:
        if not isinstance(post, dict):
            continue
        pid = str(post.get("id") or "").strip()
        permalink = str(post.get("permalink") or "").strip()
        sub = str(post.get("subreddit") or subreddit).strip()
        if permalink:
            post_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink
        elif pid:
            post_url = f"https://www.reddit.com/r/{sub}/comments/{pid}/"
        else:
            continue
        post_title = str(post.get("title") or "").strip()
        if not post_title:
            continue
        metrics = {}
        if isinstance(post.get("score"), (int, float)) and not isinstance(post.get("score"), bool):
            metrics["score"] = int(post["score"])
        if isinstance(post.get("num_comments"), (int, float)) and not isinstance(post.get("num_comments"), bool):
            metrics["comments"] = int(post["num_comments"])
        rows.append({
            "title": post_title,
            "url": post_url,
            "author": str(post.get("author") or "").strip(),
            "published_at": _epoch_iso(post.get("created_utc") or post.get("created")),
            "metrics": metrics or None,
            "subreddit": sub,
            "archive_only": True,
            "freshness": "archive",
        })
    if not rows:
        raise RedditError("no_results (Arctic Shift 历史归档检索无匹配)", ErrorClass.EMPTY_RESULT)
    return rows


def _parse_tree_nodes(nodes, *, depth=0):
    """递归解析 Arctic Shift ``/api/comments/tree`` 的 ``t1`` 评论节点。"""
    parsed = []
    if not isinstance(nodes, list):
        return parsed
    for node in nodes:
        if not isinstance(node, dict):
            continue
        data = node.get("data") if node.get("kind") == "t1" and isinstance(node.get("data"), dict) else node
        body = str(data.get("body") or "").strip()
        if not body or body in {"[deleted]", "[removed]"}:
            continue
        replies_raw = data.get("replies")
        child_nodes = []
        if isinstance(replies_raw, dict):
            child_nodes = (replies_raw.get("data") or {}).get("children") or []
        elif isinstance(replies_raw, list):
            child_nodes = replies_raw
        children = _parse_tree_nodes(child_nodes, depth=depth + 1)
        score = data.get("score")
        parsed.append({
            "id": str(data.get("id") or ""),
            "author": str(data.get("author") or ""),
            "body": body,
            "score": int(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
            "published_at": _epoch_iso(data.get("created_utc") or data.get("created")),
            "depth": depth,
            "replies": children,
        })
    return parsed


def _count_comments(items):
    total = 0
    for item in items:
        total += 1 + _count_comments(item.get("replies") or [])
    return total


def _render_comments_text(items, *, indent=0):
    lines = []
    prefix = "  " * indent
    for item in items:
        author = item.get("author") or "anonymous"
        score = item.get("score")
        score_part = f" (score={score})" if score is not None else ""
        lines.append(f"{prefix}- {author}{score_part}: {item['body']}")
        if item.get("replies"):
            lines.extend(_render_comments_text(item["replies"], indent=indent + 1))
    return lines


def _parse_post_ref(value):
    """解析 Reddit 帖子 URL 或裸帖子 ID（如 ``1abc2de`` / ``t3_1abc2de``）→ ``(subreddit, post_id)``。"""
    raw = str(value or "").strip()
    matched = _match(raw)
    if matched is not None:
        return matched
    m_id = _RAW_POST_ID.match(raw)
    if m_id:
        return None, m_id.group(1)
    return None


def fetch_reddit_post_arctic_shift(url, params=None):
    """通过 Arctic Shift ``/api/posts/ids`` 拉取指定 Reddit 帖子的历史归档正文。

    定位：**历史归档检索（非实时）**，新帖归档存在延迟。
    * 文字帖（有非空 ``selftext``）：返回完整正文，``text_source="arctic_shift_selftext"``；
    * 链接帖（``selftext`` 为空）：如实返回标题 + 外链，不装作有正文，``text_source="arctic_shift_link"``；
    * 帖子不存在或归档未收录：抛 ``EMPTY_RESULT``，不假成功。
    """
    parsed = _parse_post_ref(url)
    if parsed is None:
        raise RedditError("not a Reddit post URL or post ID", ErrorClass.INPUT_ERROR)
    subreddit_hint, pid = parsed
    params = dict(params or {})
    base = str(params.get("base_url") or ARCTIC_SHIFT_BASE).rstrip("/")
    timeout = float(params.get("timeout_s", 15))
    post_url = f"{base}/api/posts/ids?{urllib.parse.urlencode({'ids': pid})}"

    limiter = _limiter_for(params)
    limiter.reserve()
    payload = _get_json(post_url, timeout=timeout)

    items = payload.get("data")
    if not isinstance(items, list) or not items:
        raise RedditError(
            "post_not_found (Arctic Shift 历史归档未收录该帖)",
            ErrorClass.EMPTY_RESULT,
        )
    post = next((row for row in items if isinstance(row, dict)), None)
    if post is None:
        raise RedditError(
            "post_not_found (Arctic Shift 历史归档未收录该帖)",
            ErrorClass.EMPTY_RESULT,
        )

    title = str(post.get("title") or "").strip()
    raw_selftext = str(post.get("selftext") or "").strip()
    selftext = "" if raw_selftext in {"[deleted]", "[removed]"} else raw_selftext
    permalink = str(post.get("permalink") or "").strip()
    canonical_url = (
        f"https://www.reddit.com{permalink}"
        if permalink.startswith("/")
        else str(url).strip()
    )
    raw_link = str(post.get("url_overridden_by_dest") or post.get("url") or "").strip()
    external_url = ""
    if raw_link and raw_link.rstrip("/") != canonical_url.rstrip("/") and "/comments/" not in raw_link:
        external_url = raw_link

    if selftext:
        text = selftext
        text_source = "arctic_shift_selftext"
        post_type = "self"
    elif title or external_url:
        # 链接帖无正文：如实返回标题 + 外链，不装作有正文
        lines = []
        if title:
            lines.append(title)
        if external_url:
            lines.append(f"[外链] {external_url}")
        text = "\n\n".join(lines)
        text_source = "arctic_shift_link"
        post_type = "link"
    else:
        raise RedditError(
            "reddit_post_empty (Arctic Shift 归档帖子既无正文也无标题/外链)",
            ErrorClass.EMPTY_RESULT,
        )

    sub_raw = str(post.get("subreddit") or subreddit_hint or "").strip()
    sub_prefixed = (
        str(post.get("subreddit_name_prefixed") or "").strip()
        or (f"r/{sub_raw}" if sub_raw else "")
    )
    score = post.get("score")
    num_comments = post.get("num_comments")
    return {
        "platform": "reddit",
        "channel": CHANNEL_POST,
        "id": str(post.get("id") or pid),
        "url": canonical_url,
        "permalink": permalink,
        "title": title,
        "text": text,
        "text_source": text_source,
        "post_type": post_type,
        "external_url": external_url,
        "author": str(post.get("author") or ""),
        "subreddit": sub_prefixed,
        "score": int(score) if isinstance(score, (int, float)) and not isinstance(score, bool) else None,
        "comment_count": int(num_comments) if isinstance(num_comments, (int, float)) and not isinstance(num_comments, bool) else None,
        "created_at": _epoch_iso(post.get("created_utc") or post.get("created")),
        "archive_only": True,
        "freshness": "archive",
        "login_limited": False,
        "complete": True,
        "meta": {"route": "arctic_shift", "text_len": len(text)},
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def fetch_reddit_comments_arctic_shift(url, params=None):
    """通过 Arctic Shift 归档 API 拉取指定 Reddit 帖子的历史评论树。"""
    match = _match(url)
    if match is None:
        raise RedditError("not a Reddit post URL", ErrorClass.INPUT_ERROR)
    subreddit, pid = match
    params = dict(params or {})
    base = str(params.get("base_url") or ARCTIC_SHIFT_BASE).rstrip("/")
    limit = max(1, min(int(params.get("limit", 100)), 500))
    timeout = float(params.get("timeout_s", 15))
    tree_url = f"{base}/api/comments/tree?{urllib.parse.urlencode({'link_id': pid, 'limit': str(limit)})}"
    limiter = _limiter_for(params)
    limiter.reserve()
    payload = _get_json(tree_url, timeout=timeout)

    comments = _parse_tree_nodes(payload.get("data") or [])
    if not comments:
        raise RedditError("no_comments (Arctic Shift 历史归档无评论)", ErrorClass.EMPTY_RESULT)
    visible = _count_comments(comments)
    text = "\n".join(_render_comments_text(comments))
    return {
        "platform": "reddit",
        "channel": CHANNEL_COMMENTS,
        "url": url,
        "post_id": pid,
        "subreddit": subreddit,
        "archive_only": True,
        "freshness": "archive",
        "comment_count": visible,
        "visible_comment_count": visible,
        "login_limited": False,
        "comments": comments,
        "text": text,
        "text_source": "arctic_shift_archive",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
