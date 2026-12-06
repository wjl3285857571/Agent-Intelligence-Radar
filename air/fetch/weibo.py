"""Weibo status (detail) fetch: full long-form text the list JSON truncates.

The configured session bridge opens the *guest* m.weibo.cn detail page (no
account login, no cookie access, no signing, no UA change) and reads back the
two responses the page itself requests with CDP network interception:
``/statuses/show?id=<id>`` and, for long posts, ``/statuses/extend?id=<id>``.
The latter carries ``data.longTextContent`` — the full body that the search
list JSON only ships as ``isLongText`` + "…全文". Nothing is modified or
re-issued, and only the rendered ``.weibo-text`` DOM is used when interception
captures neither response.

``fetch_weibo_http`` is the last-resort channel: a plain HTTP read of the same
status page, which usually yields only the server-rendered shell. It exists so
a missing browser bridge degrades instead of losing the fetch entirely.

Error mapping matches the other guest channels: a login wall is
``NEED_CREDENTIAL``, a risk-control page ``PLATFORM_BLOCKED``, a detail page
whose responses never arrived ``UPSTREAM_BROKEN``, an empty post
``EMPTY_RESULT``.
"""

import re
import urllib.request
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, htmltext, normalize_datetime, note_http_request, url_kind
from ..errors import ErrorClass
from .browser import _command

WEIBO_DETAIL_CHANNEL = "weibo_detail"
WEIBO_HTTP_CHANNEL = "weibo_http"
WEIBO_COMMENTS_CHANNEL = "weibo_comments"
WEIBO_CREATOR_CHANNEL = "weibo_creator"
USER_AGENT = "Mozilla/5.0 AIR/1.0"
_HARD_FAILURES = (ErrorClass.NEED_CONFIG, ErrorClass.NEED_CREDENTIAL,
                  ErrorClass.PLATFORM_BLOCKED, ErrorClass.INPUT_ERROR)
_HARD_FAILURE_NAMES = {item.value for item in _HARD_FAILURES}
_HARD_FAILURE_NAMES.update({"NEED_CONFIG", "NEED_CREDENTIAL", "PLATFORM_BLOCKED", "INPUT_ERROR"})
_UID = re.compile(r"\d{4,20}")
_CREATOR_PATH = re.compile(r"^/(?:u|profile)/(\d+)/?$")
_HOSTS = {"m.weibo.cn"}
_DETAIL_PATH = re.compile(r"^/(?:status|detail)/(\d+)")


class WeiboError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_input(value):
    """Return "status" for m.weibo.cn status/detail URLs, else None.

    Only the mobile guest host is accepted: the desktop ``weibo.com`` status
    pages sit behind the SSO login wall (probed 2026-11-30), so an AIR guest
    channel cannot read them and pretending otherwise would just fail later.
    """
    return url_kind(value, _HOSTS, _kind_for_path)


def _kind_for_path(path):
    return "status" if _DETAIL_PATH.match(path) else None


_WEIBO_CHANNEL_ENV = {
    WEIBO_COMMENTS_CHANNEL: "AIR_BROWSER_CMD_WEIBO_COMMENTS",
    WEIBO_CREATOR_CHANNEL: "AIR_BROWSER_CMD_WEIBO_CREATOR",
}


def _bridge_fetch(url, params, channel=WEIBO_DETAIL_CHANNEL):
    from ..discover.x_timeline import _limiter

    if channel in _WEIBO_CHANNEL_ENV:
        # 新通道的默认环境变量名；详情通道保持原语义（registry 传什么用什么），
        # 不给它加默认值，免得改了既有通道的配置行为。
        params = dict(params)
        params.setdefault("command_env", _WEIBO_CHANNEL_ENV[channel])
        params.setdefault("fallback_command_env", "AIR_BROWSER_CMD")
    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: WeiboError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise WeiboError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise WeiboError("login_wall", ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise WeiboError("risk_control_page", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise WeiboError("truncated_text")
    return payload


def fetch_weibo_detail(value, params=None):
    """Fetch one weibo status page (guest mode) and return its full text.

    Returns ``{"kind": "status", "url", "final_url", "id", "title", "author",
    "text", "complete", "text_source", "published_at", "captured",
    "fetched_at"}``. ``text_source`` says whether the body came from the detail
    page's own show/extend responses (``detail_response``) or the rendered DOM
    fallback (``dom``); ``published_at`` is UTC ISO. Requires
    ``AIR_BROWSER_CMD`` to point at ``weibo_detail.sh``.
    """
    params = dict(params or {})
    if kind_for_input(value) != "status":
        raise ValueError(f"not a weibo status URL: {value}")
    payload = _bridge_fetch(value, params)
    text = str(payload.get("text") or "").strip()
    if not text:
        raise WeiboError("detail_page_has_no_text", ErrorClass.EMPTY_RESULT)
    title = str(payload.get("title") or "").strip() or text.splitlines()[0][:200]
    return {
        "kind": "status",
        "url": value,
        "final_url": payload.get("url") or value,
        "id": str(payload.get("id") or ""),
        "title": title,
        "author": str(payload.get("author") or ""),
        "text": text,
        "complete": True,
        # 正文来源如实标注：detail_response = 详情页自己请求的 show/extend 响应，
        # dom = 渲染后的 .weibo-text 兜底。两者都是详情页全文，来源不同而已。
        "text_source": str(payload.get("text_source") or "dom"),
        "published_at": normalize_datetime(payload.get("published_at"), "auto"),
        "captured": payload.get("captured"),
        "channel": WEIBO_DETAIL_CHANNEL,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def fetch_weibo_http(value, params=None):
    """Last-resort channel: plain HTTP read of the status page.

    The mobile page is a JS app, so this usually returns the shell only; it is
    registered *after* ``weibo_detail`` and exists so a machine without the
    browser bridge still degrades to whatever server-rendered text exists.

    As a guest the server normally answers with Sina's visitor-wall page
    (``Sina Visitor System``, or the ``visitor/visitor`` skeleton). Returning
    that shell as ``text`` would dress a login wall up as post content, so it
    is reported as ``NEED_CREDENTIAL`` instead.
    """
    params = dict(params or {})
    if kind_for_input(value) != "status":
        raise ValueError(f"not a weibo status URL: {value}")
    request = urllib.request.Request(value, headers={"User-Agent": USER_AGENT})
    try:
        note_http_request(request.full_url)
        with urllib.request.urlopen(request, timeout=params.get("timeout_s", 30)) as response:
            final_url = response.geturl()
            page = response.read().decode("utf-8", errors="replace")
    except Exception as exc:
        raise WeiboError(f"weibo request failed: {exc}") from exc
    if "Sina Visitor System" in page or "visitor/visitor" in page or "/visitor/" in final_url:
        raise WeiboError("login_wall: guest HTTP read hit the Sina visitor system "
                         "(use the browser channel weibo_detail)",
                         ErrorClass.NEED_CREDENTIAL)
    text = htmltext(page).strip()
    if not text:
        raise WeiboError("no_content", ErrorClass.EMPTY_RESULT)
    return {
        "kind": "status",
        "url": value,
        "final_url": value,
        "id": "",
        "title": text.splitlines()[0][:200],
        "author": "",
        "text": text,
        "complete": True,
        "text_source": "http_fallback",
        "published_at": None,
        "captured": None,
        "channel": WEIBO_HTTP_CHANNEL,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def creator_uid(value):
    """创作者主页输入 → 微博 uid。

    接受 ``https://m.weibo.cn/u/<uid>``、``https://m.weibo.cn/profile/<uid>``、
    ``https://weibo.com/u/<uid>``、``https://weibo.com/<uid>`` 和裸 uid。
    不是这几类就抛 ``ValueError``（输入错误，不是上游坏了）。
    """
    from urllib.parse import urlparse

    text = (value or "").strip()
    if _UID.fullmatch(text):
        return text
    parsed = urlparse(text)
    if parsed.netloc.endswith("weibo.cn") or parsed.netloc.endswith("weibo.com"):
        path = parsed.path or ""
        match = _CREATOR_PATH.match(path)
        if match:
            return match.group(1)
        # weibo.com/<uid> 这种短形式：只有一段纯数字路径才认。
        bare = re.fullmatch(r"/(\d{4,20})/?", path)
        if bare:
            return bare.group(1)
    raise ValueError(f"not a weibo creator id or profile URL: {value}")


def creator_url(value):
    """创作者输入 → 桥要导航的 m.weibo.cn 主页 URL。"""
    return f"https://m.weibo.cn/u/{creator_uid(value)}"


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _comment_row(row):
    return {
        "id": str(row.get("id") or ""),
        "author": str(row.get("author") or ""),
        "text": str(row.get("text") or "").strip(),
        "like_count": row.get("like_count"),
        "created_at": normalize_datetime(row.get("created_at"), "auto"),
        "reply_count": row.get("reply_count"),
        "sub_comments": [_comment_row(child) for child in (row.get("sub_comments") or [])
                         if isinstance(child, dict)],
    }


def fetch_weibo_comments(value, params=None):
    """拉一条微博的评论（含二级回复/楼中楼），与详情分开的独立 action。

    ``value`` 是 ``https://m.weibo.cn/status/<id>``（或 ``/detail/<id>``）。
    返回 ``{"kind": "comments", "url", "id", "comment_count",
    "visible_comment_count", "sub_comment_count", "more_available",
    "login_limited", "comments": [{"id","author","text","like_count",
    "created_at","reply_count","sub_comments":[...]}]}``。

    ``comment_count`` 是平台自己给的 ``total_number``；游客只看到其中一部分时
    如实给两个数并把 ``login_limited`` / ``more_available`` 标出来——「还有没
    展开的」不等于「没有回复」。需要 ``AIR_BROWSER_CMD_WEIBO_COMMENTS``（或
    ``AIR_BROWSER_CMD``）指向 ``weibo_comments.sh``。
    """
    params = dict(params or {})
    if kind_for_input(value) != "status":
        raise ValueError(f"not a weibo status URL: {value}")
    payload = _bridge_fetch(value, params, WEIBO_COMMENTS_CHANNEL)
    rows = payload.get("comments")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise WeiboError("invalid_browser_payload")
    if not rows:
        raise WeiboError("no_visible_comments", ErrorClass.EMPTY_RESULT)
    comments = [_comment_row(row) for row in rows]
    visible = len(comments)
    sub_total = sum(len(row["sub_comments"]) for row in comments)
    declared = payload.get("total_number")
    comment_count = declared if isinstance(declared, int) else None
    limited = bool(comment_count is not None and comment_count > visible)
    return {
        "kind": "comments",
        "url": value,
        "final_url": payload.get("url") or value,
        "id": str(payload.get("id") or ""),
        "comment_count": comment_count,
        "visible_comment_count": visible,
        "sub_comment_count": sub_total,
        "sub_comments_available": sub_total > 0,
        "more_available": limited,
        # 游客只拿到一部分：标出来，不把「登录/翻页才展开」说成「没有回复」。
        "login_limited": limited,
        "comments": comments,
        "channel": WEIBO_COMMENTS_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": _now(),
    }


def _creator_payload(payload):
    creator = payload.get("creator")
    posts = payload.get("posts")
    if not isinstance(creator, dict) or not isinstance(posts, list) \
            or not all(isinstance(row, dict) for row in posts):
        raise WeiboError("invalid_browser_payload")
    if not posts:
        raise WeiboError("creator_has_no_visible_posts", ErrorClass.EMPTY_RESULT)
    return creator, posts


def fetch_weibo_creator(value, params=None):
    """按创作者 id/主页 URL 拉其微博列表（独立 action）。

    ``value`` 可以是 ``https://m.weibo.cn/u/<uid>``、``weibo.com/u/<uid>``
    或裸 uid。返回 ``{"kind": "creator", "uid", "creator": {"name","followers",
    "following","verified","description","avatar"}, "posts": [{"id","text",
    "created_at","likes","comments","reposts","url"}], "post_count", "total"}``。
    需要 ``AIR_BROWSER_CMD_WEIBO_CREATOR``（或 ``AIR_BROWSER_CMD``）。
    """
    params = dict(params or {})
    uid = creator_uid(value)
    url = creator_url(value)
    payload = _bridge_fetch(url, params, WEIBO_CREATOR_CHANNEL)
    creator, posts = _creator_payload(payload)
    declared = payload.get("total")
    post_count = len(posts)
    return {
        "kind": "creator",
        "url": url,
        "final_url": payload.get("url") or url,
        "uid": uid,
        "creator": {
            "name": str(creator.get("name") or ""),
            "followers": creator.get("followers"),
            "following": creator.get("following"),
            "verified": str(creator.get("verified") or ""),
            "description": str(creator.get("description") or ""),
            "avatar": str(creator.get("avatar") or ""),
        },
        "posts": [
            {
                "id": str(row.get("id") or ""),
                "text": str(row.get("text") or "").strip(),
                "created_at": normalize_datetime(row.get("created_at"), "auto"),
                "likes": row.get("likes"),
                "comments": row.get("comments"),
                "reposts": row.get("reposts"),
                "url": str(row.get("url") or ""),
            }
            for row in posts
        ],
        "post_count": post_count,
        "total": declared if isinstance(declared, int) else None,
        "more_available": isinstance(declared, int) and declared > post_count,
        "channel": WEIBO_CREATOR_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": _now(),
    }
