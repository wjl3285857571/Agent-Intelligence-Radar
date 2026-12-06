"""Bilibili 两件套：评论（含二级回复）+ 创作者主页作品列表。

两条通道彼此独立，也独立于既有的 ``search_bilibili`` / ``fetch``（generic_http）：

* ``bilibili_comments`` —— **纯 HTTP**，B 站公开评论接口
  ``/x/v2/reply?type=1&oid=<aid>&pn=1``：``data.page.count`` 是平台自己的评论总数，
  ``data.replies[]`` 是根评论，每行的 ``replies[]`` 自带内联二级回复，行上的
  ``rcount`` 是该根下的回复总数。游客态只放出一小部分根评论（实测 5828 总数 /
  可见 3 条），所以同时给「总数」和「可见数」并标 ``login_limited``——
  「登录/翻页才展开」不等于「没有回复」。二级回复用 ``/x/v2/reply/reply``
  单独取（同样公开、游客可读）。
* ``bilibili_creator`` —— **浏览器桥**：打开 ``space.bilibili.com/<mid>/video``，
  只读回页面自己发出的 ``/x/space/wbi/arc/search`` 与 ``/x/space/wbi/acc/info``
  响应（不重放请求、不读 cookie、不代登、不签 wbi）。作品列表页在游客态会被
  风控拦下（实测 HTTP 412 / ``code -352 风控校验失败``），这时如实报
  ``PLATFORM_BLOCKED``，不拿空列表冒充「这个人没有作品」。

错误映射与其它游客通道一致：登录墙 ``NEED_CREDENTIAL``、风控页
``PLATFORM_BLOCKED``、接口返回空 ``EMPTY_RESULT``、其它 ``UPSTREAM_BROKEN``。
"""

import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, RateLimiter, http_json, normalize_datetime
from ..errors import ErrorClass
from .browser import _command

BILIBILI_COMMENTS_CHANNEL = "bilibili_comments"
BILIBILI_CREATOR_CHANNEL = "bilibili_creator"
API_BASE = "https://api.bilibili.com"
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36")
REFERER = "https://www.bilibili.com/"
_REPLY_PATH = "/x/v2/reply"
_SUB_REPLY_PATH = "/x/v2/reply/reply"
_VIEW_PATH = "/x/web-interface/view"
_BV = re.compile(r"(BV[0-9A-Za-z]{10})")
_AV = re.compile(r"^av(\d+)$", re.I)
_MID = re.compile(r"^\d{1,20}$")
_SPACE_PATH = re.compile(r"^/(\d{1,20})(?:/|$)")

# 游客态拿不到根评论页的接口返回码：-101 未登录 / -403 权限不足 → 登录墙；
# -352 风控校验失败 / -799 请求过于频繁 → 风控（PLATFORM_BLOCKED，不是「没有评论」）。
_LOGIN_CODES = {-101, -403}
_BLOCKED_CODES = {-352, -412, -799}

_limiter_lock = threading.Lock()
_limiter = None


class BilibiliError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    """模块绑定的限流器：clock/sleep 走本模块的注入点，monkeypatch 仍生效。"""

    def __init__(self, min_interval_ms=1000):
        super().__init__(min_interval_ms, clock=lambda: _clock(), sleep=lambda s: _sleep(s))


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 1000))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = _RateLimiter(minimum)
        return _limiter


def _now():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ------------------------------------------------------------------ 输入归一

def video_aid(value):
    """视频输入 → aid 字符串。

    接受 ``BV1xx411c7mD``、``av170001``、``https://www.bilibili.com/video/BV...``
    以及带 ``?p=`` 的播放页 URL。不是视频就抛 ``ValueError``（输入错误）。
    """
    text = (value or "").strip()
    if not text:
        raise ValueError("empty bilibili video input")
    av = _AV.match(text)
    if av:
        return av.group(1)
    bv = _BV.search(text)
    if bv:
        return bv.group(1)
    raise ValueError(f"not a bilibili video id or URL: {value}")


def creator_mid(value):
    """创作者输入 → mid 字符串。

    接受裸 mid、``https://space.bilibili.com/<mid>``（可带 ``/video`` 等子路径）
    和 ``https://m.bilibili.com/space/<mid>``。其它输入抛 ``ValueError``。
    """
    text = (value or "").strip()
    if _MID.match(text):
        return text
    parsed = urllib.parse.urlparse(text)
    host = (parsed.netloc or "").lower()
    if host.endswith("bilibili.com"):
        path = parsed.path or ""
        match = _SPACE_PATH.match(path)
        if match:
            return match.group(1)
        space = re.match(r"^/space/(\d{1,20})(?:/|$)", path)
        if space:
            return space.group(1)
    raise ValueError(f"not a bilibili creator mid or space URL: {value}")


def creator_url(value):
    return f"https://space.bilibili.com/{creator_mid(value)}/video"


# ------------------------------------------------------------------ 评论（HTTP）

def _http_error(code):
    # 412 是 B 站风控页（HTML），不是「接口改了」。
    if code == 412:
        return ("bilibili risk control page (HTTP 412)", ErrorClass.PLATFORM_BLOCKED)
    if code == 404:
        return ("bilibili api 404", ErrorClass.UPSTREAM_BROKEN)
    return None


def _get_json(path, query, params):
    """发一条 B 站公开 API 请求，返回 ``data``；返回码非 0 一律映射成错误。"""
    limiter = _limiter_for(params)
    limiter.reserve()
    url = API_BASE + path + "?" + urllib.parse.urlencode(query)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Referer": REFERER})
    payload = http_json(
        request, timeout=float(params.get("timeout_s", 20)),
        error_factory=lambda detail, error_class=ErrorClass.UPSTREAM_BROKEN:
            BilibiliError(detail, error_class),
        http_error=_http_error,
    )
    if not isinstance(payload, dict):
        raise BilibiliError("bilibili api returned a non-object payload")
    code = payload.get("code")
    if code in _LOGIN_CODES:
        raise BilibiliError(f"bilibili login wall (code {code})", ErrorClass.NEED_CREDENTIAL)
    if code in _BLOCKED_CODES:
        raise BilibiliError(f"bilibili risk control (code {code})", ErrorClass.PLATFORM_BLOCKED)
    if code != 0:
        raise BilibiliError(f"bilibili api code {code}: {payload.get('message')}")
    data = payload.get("data")
    return data if isinstance(data, dict) else {}


def _comment_row(row):
    member = row.get("member") if isinstance(row.get("member"), dict) else {}
    content = row.get("content") if isinstance(row.get("content"), dict) else {}
    return {
        "id": str(row.get("rpid_str") or row.get("rpid") or ""),
        "author": str(member.get("uname") or ""),
        "text": str(content.get("message") or "").strip(),
        "like_count": row.get("like") if isinstance(row.get("like"), int) else None,
        "created_at": normalize_datetime(row.get("ctime"), "epoch"),
        "reply_count": row.get("rcount") if isinstance(row.get("rcount"), int) else None,
        "sub_comments": [],
    }


def _sub_replies(aid, root_id, params, limit):
    """取一条根评论下的二级回复（``/x/v2/reply/reply``，游客可读）。"""
    data = _get_json(_SUB_REPLY_PATH,
                     {"type": 1, "oid": aid, "root": root_id, "pn": 1, "ps": limit},
                     params)
    rows = data.get("replies")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    page = data.get("page") if isinstance(data.get("page"), dict) else {}
    total = page.get("count") if isinstance(page.get("count"), int) else None
    return [_comment_row(row) for row in rows], total


def fetch_bilibili_comments(value, params=None):
    """拉一条 B 站视频的评论（根评论 + 二级回复），独立 action。

    ``value`` 是 ``BV...`` / ``av...`` / 视频页 URL。返回 ``{"kind": "comments",
    "aid", "bvid", "comment_count", "visible_comment_count", "sub_comment_count",
    "login_limited", "more_available", "comments": [...]}``。

    ``comment_count`` 是平台自己的总数；游客只看到其中几条时如实给两个数并标
    ``login_limited``。二级回复只对前 ``max_expanded_roots``（默认 5）条根评论
    单独取一页（``sub_reply_page_size``，默认 20），不无节制翻页。
    """
    params = dict(params or {})
    aid = video_aid(value)
    bvid = ""
    if aid.upper().startswith("BV"):
        bvid = aid
        view = _get_json(_VIEW_PATH, {"bvid": aid}, params)
        aid = str(view.get("aid") or "")
        if not aid:
            raise BilibiliError("bilibili view api returned no aid")
    # sort=2（热度）是页面默认；个别视频热度序拿不到根评论时退回 sort=1（时间）。
    data = _get_json(_REPLY_PATH, {"type": 1, "oid": aid, "pn": 1,
                                   "ps": int(params.get("page_size", 20)), "sort": 2}, params)
    rows = data.get("replies")
    if not isinstance(rows, list) or not rows:
        data = _get_json(_REPLY_PATH, {"type": 1, "oid": aid, "pn": 1,
                                       "ps": int(params.get("page_size", 20)), "sort": 1}, params)
        rows = data.get("replies")
    rows = [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []
    if not rows:
        raise BilibiliError("no visible comments", ErrorClass.EMPTY_RESULT)
    page = data.get("page") if isinstance(data.get("page"), dict) else {}
    total = page.get("count") if isinstance(page.get("count"), int) else None

    comments = [_comment_row(row) for row in rows]
    expanded = 0
    max_roots = int(params.get("max_expanded_roots", 5))
    page_size = int(params.get("sub_reply_page_size", 20))
    for row, comment in zip(rows, comments):
        declared = comment["reply_count"] or 0
        if declared <= 0 or expanded >= max_roots:
            continue
        inline = row.get("replies")
        if isinstance(inline, list) and len(inline) >= declared:
            comment["sub_comments"] = [_comment_row(child) for child in inline
                                       if isinstance(child, dict)]
            continue
        subs, sub_total = _sub_replies(aid, comment["id"], params, page_size)
        comment["sub_comments"] = subs
        if sub_total is not None:
            comment["reply_count"] = sub_total
        expanded += 1

    visible = len(comments)
    sub_visible = sum(len(row["sub_comments"]) for row in comments)
    sub_declared = sum(row["reply_count"] or 0 for row in comments)
    limited = bool((total is not None and total > visible) or sub_declared > sub_visible)
    return {
        "kind": "comments",
        "url": value,
        "aid": aid,
        "bvid": bvid,
        "comment_count": total,
        "visible_comment_count": visible,
        "sub_comment_count": sub_visible,
        "sub_comment_total": sub_declared,
        "more_available": bool(total is not None and total > visible),
        # 游客态只放出一部分：标出来，不把「登录/翻页才展开」说成「没有回复」。
        "login_limited": limited,
        "comments": comments,
        "channel": BILIBILI_COMMENTS_CHANNEL,
        "complete": True,
        "fetched_at": _now(),
    }


# --------------------------------------------------------------- 创作者（桥）

def _bridge_fetch(url, params):
    from ..discover.x_timeline import _limiter as _bridge_limiter

    params = dict(params)
    params.setdefault("command_env", "AIR_BROWSER_CMD_BILIBILI_CREATOR")
    params.setdefault("fallback_command_env", "AIR_BROWSER_CMD")
    command = _command(params)
    limiter = _bridge_limiter(BILIBILI_CREATOR_CHANNEL, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: BilibiliError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise BilibiliError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise BilibiliError("login_wall", ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise BilibiliError("risk_control_page", ErrorClass.PLATFORM_BLOCKED)
    return payload


def fetch_bilibili_creator(value, params=None):
    """按 mid / 空间 URL 拉 UP 主的作品列表（独立 action）。

    返回 ``{"kind": "creator", "mid", "creator": {"name","fans","sign","face"},
    "videos": [{"bvid","title","created_at","play","comment","duration","url"}],
    "video_count", "total", "more_available"}``。需要
    ``AIR_BROWSER_CMD_BILIBILI_CREATOR``（或 ``AIR_BROWSER_CMD``）指向
    ``bilibili_creator.sh``。作品列表被风控拦下时报 ``PLATFORM_BLOCKED``。
    """
    params = dict(params or {})
    mid = creator_mid(value)
    url = f"https://space.bilibili.com/{mid}/video"
    payload = _bridge_fetch(url, params)
    videos = payload.get("videos")
    if not isinstance(videos, list) or not all(isinstance(row, dict) for row in videos):
        raise BilibiliError("invalid_browser_payload")
    if not videos:
        raise BilibiliError("creator_has_no_visible_videos", ErrorClass.EMPTY_RESULT)
    creator = payload.get("creator") if isinstance(payload.get("creator"), dict) else {}
    declared = payload.get("total")
    count = len(videos)
    return {
        "kind": "creator",
        "url": url,
        "final_url": payload.get("url") or url,
        "mid": mid,
        "creator": {
            "name": str(creator.get("name") or ""),
            "fans": creator.get("fans"),
            "sign": str(creator.get("sign") or ""),
            "face": str(creator.get("face") or ""),
        },
        "videos": [
            {
                "bvid": str(row.get("bvid") or ""),
                "title": str(row.get("title") or "").strip(),
                "created_at": normalize_datetime(row.get("created"), "epoch"),
                "play": row.get("play"),
                "comment": row.get("comment"),
                "duration": row.get("length") or None,
                "url": str(row.get("url") or ""),
            }
            for row in videos
        ],
        "video_count": count,
        "total": declared if isinstance(declared, int) else None,
        "more_available": bool(isinstance(declared, int) and declared > count),
        "channel": BILIBILI_CREATOR_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": _now(),
    }
