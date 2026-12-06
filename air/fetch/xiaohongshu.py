"""Xiaohongshu (小红书) fetch: 评论（含二级），独立 action。

走**登录态浏览器桥**（小红书未登录拿不到搜索/详情/评论/主页）：``xhs_comments``
在浏览器自己的 xiaohongshu.com 笔记页里，读页面自发请求的
``/api/sns/web/v2/comment/page``（根评论）与 ``/api/sns/web/v2/comment/sub/page``
（二级/楼中楼）。桥只点页面自己的「展开N条回复」按钮，不重放请求、不签名、
不读 cookie、不代登。平台总数取自页面 ``__INITIAL_STATE__`` 里这条笔记的
``interactInfo.commentCount``；页面只加载了一部分时**同时给总数与可见数**，
不把「还有没展开的」说成「没有回复」。

身份口径：登录态通道。会话失效时桥报 ``NEED_CREDENTIAL``，本模块原样抛出，
不代登、不造 cookie。既有 ``search_xhs`` 通道不受影响（只做加法）。
"""

import re
from datetime import datetime, timezone
from urllib.parse import urlparse

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError, normalize_datetime
from ..errors import ErrorClass
from .browser import _command

XHS_COMMENTS_CHANNEL = "xhs_comments"
XHS_CREATOR_CHANNEL = "xhs_creator"

# 笔记 / 用户 ID 都是 24 位十六进制。
_NOTE_ID = re.compile(r"^[0-9a-f]{24}$")
_NOTE_PATH = re.compile(r"^/(?:explore|discovery/item)/([0-9a-f]{24})/?$")
_PROFILE_PATH = re.compile(r"^/user/profile/([0-9a-f]{24})/?$")
_XHS_HOSTS = frozenset({
    "xiaohongshu.com", "www.xiaohongshu.com", "m.xiaohongshu.com",
})


class XhsError(PlatformError):
    """An error reported by or detected around the xiaohongshu fetch channels."""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


def _now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _bridge_payload(url, params, channel, command_env):
    """跑一次桥并做统一的错误映射；返回 payload（dict）。"""
    params = dict(params)
    params.setdefault("command_env", command_env)
    command = _command(params)
    with slot("xiaohongshu"):
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 120)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: XhsError(error_class, reason),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise XhsError(_error_class_from(payload),
                       payload.get("reason") or "browser_driver_error")
    if result.login_required:
        raise XhsError(ErrorClass.NEED_CREDENTIAL, "login_required")
    if payload.get("blocked"):
        raise XhsError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    return payload


def _error_class_from(payload):
    raw = payload.get("error_class")
    if isinstance(raw, ErrorClass):
        return raw
    try:
        return ErrorClass(str(raw))
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


# ---------------------------------------------------------------- 输入归一

def note_ref(value):
    """笔记输入 → ``(note_id, url)``。

    接受裸 note_id（24 位十六进制）与 ``/explore/<id>`` / ``/discovery/item/<id>``
    链接。链接上的查询串**原样保留**：小红书的笔记页要靠 ``xsec_token`` 才能
    打开详情与评论，去掉它等于把页面变成空壳。其它输入抛 ``ValueError``。
    """
    text = (value or "").strip()
    if _NOTE_ID.match(text):
        return text, f"https://www.xiaohongshu.com/explore/{text}"
    parsed = urlparse(text)
    if (parsed.hostname or "").lower() in _XHS_HOSTS:
        match = _NOTE_PATH.match(parsed.path or "")
        if match:
            url = f"https://www.xiaohongshu.com/explore/{match.group(1)}"
            if parsed.query:
                url = f"{url}?{parsed.query}"
            return match.group(1), url
    raise ValueError(f"not a xiaohongshu note id or URL: {value}")


# ---------------------------------------------------------------- 评论

def _int_or_none(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().isdigit():
        return int(value.strip())
    return None


def _comment_row(row):
    user = row.get("user_info") if isinstance(row.get("user_info"), dict) else {}
    created = row.get("create_time")
    return {
        "id": str(row.get("id") or ""),
        "author": str(user.get("nickname") or ""),
        "author_id": str(user.get("user_id") or ""),
        "text": str(row.get("content") or "").strip(),
        "like_count": _int_or_none(row.get("like_count")),
        "ip_location": str(row.get("ip_location") or ""),
        "created_at": (normalize_datetime(created / 1000, "epoch")
                       if isinstance(created, int) and created else None),
        "reply_count": _int_or_none(row.get("sub_comment_count")),
        "sub_comments": [],
    }


def fetch_xhs_comments(value, params=None):
    """拉一条小红书笔记的评论（根评论 + 二级/楼中楼），独立 action。

    ``value`` 是笔记 URL（带 ``xsec_token`` 最好）或裸 note_id。返回
    ``{"kind": "comments", "note_id", "comment_count", "visible_comment_count",
    "sub_comment_count", "sub_comment_total", "more_available",
    "login_limited", "comments": [...]}``。

    ``comment_count`` 是页面自己给的 ``interactInfo.commentCount``；页面只加载了
    一部分时如实给两个数并标 ``login_limited``。需要
    ``AIR_BROWSER_CMD_XHS_COMMENTS``；会话失效抛 ``NEED_CREDENTIAL``。
    """
    params = dict(params or {})
    note_id, url = note_ref(value)
    payload = _bridge_payload(url, params, XHS_COMMENTS_CHANNEL,
                              "AIR_BROWSER_CMD_XHS_COMMENTS")
    rows = payload.get("comments")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise XhsError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_payload")
    if not rows:
        raise XhsError(ErrorClass.EMPTY_RESULT, "no_visible_comments")
    comments = []
    for row in rows:
        comment = _comment_row(row)
        subs = row.get("sub_comments")
        if isinstance(subs, list):
            comment["sub_comments"] = [_comment_row(child) for child in subs
                                       if isinstance(child, dict)]
        comments.append(comment)
    visible = len(comments)
    sub_visible = sum(len(row["sub_comments"]) for row in comments)
    sub_declared = sum(row["reply_count"] or 0 for row in comments)
    total = _int_or_none(payload.get("total"))
    more = bool(payload.get("has_more")) or bool(total is not None and total > visible)
    return {
        "kind": "comments",
        "url": url,
        "final_url": payload.get("url") or url,
        "note_id": str(payload.get("note_id") or note_id),
        "comment_count": total,
        "visible_comment_count": visible,
        "sub_comment_count": sub_visible,
        "sub_comment_total": sub_declared,
        "more_available": more,
        # 登录态也只加载首页评论：标出来，不把「没展开」说成「没有回复」。
        "login_limited": bool(more or sub_declared > sub_visible),
        "comments": comments,
        "channel": XHS_COMMENTS_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": _now_iso(),
    }
