"""Zhihu question-page fetch through the guest Ego Lite session channel.

The configured session bridge opens the question page in the browser as a
guest (no account login, no cookie access, no signing). CDP network
interception counts the page's own ``/api/v4/(questions|answers)`` responses
as a load probe; the answers themselves are read from the page's hydrated DOM
(2026-11-30 spike: the guest question page never requests a feeds API). A
login wall maps to ``NEED_CREDENTIAL``, a risk-control page to
``PLATFORM_BLOCKED``, a page shell that never renders to ``UPSTREAM_BROKEN``,
a rendered question with zero answers to ``EMPTY_RESULT``; rate limiting and
the error-class taxonomy are shared with the other browser-session channels.
"""

import re
from datetime import datetime, timedelta, timezone

from ..bridge import run_bridge
from ..common import PlatformError, clamp_int, normalize_datetime, url_kind
from ..errors import ErrorClass
from .browser import BrowserFetchError, _command

ZHIHU_GUEST_CHANNEL = "zhihu_guest"
ZHIHU_COMMENTS_CHANNEL = "zhihu_comments"
ZHIHU_CREATOR_CHANNEL = "zhihu_creator"
_QUESTION_PATH = re.compile(r"^/question/(\d+)")
_ARTICLE_PATH = re.compile(r"^/p/(\d+)")
_ANSWER_PATH = re.compile(r"^/answer/(\d+)")
_PEOPLE_PATH = re.compile(r"^/people/([A-Za-z0-9_-]+)")
_ANSWER_IN_QUESTION = re.compile(r"^/question/(\d+)/answer/(\d+)")
_HOSTS = {"www.zhihu.com", "zhihu.com"}
_ZHUANLAN_HOSTS = {"zhuanlan.zhihu.com"}
_ANSWERS_CAP = 10
# 知乎页面上的时间戳不带时区（「编辑于 2024-01-02 03:04」「发布于 2020-03-01」），
# 按北京时间解释：zhihu.com 的中国站永远按 Asia/Shanghai（UTC+8）渲染。
ZHIHU_TZ = timezone(timedelta(hours=8))
_ANSWERED_AT = re.compile(
    r"(\d{4})-(\d{1,2})-(\d{1,2})(?:\s+(\d{1,2}):(\d{2}))?")
# 「赞同 896」「1.2 万」「12,345」「3.5w」——数字后可带 万/w 量级后缀。
_VOTE = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*(万|w|W)?")


def parse_vote(value):
    """把知乎的赞同数文本转成整数；空值或解析不出数字时返回 ``None``。

    「赞同 896」→ 896，「1.2 万」→ 12000，「3.5w」→ 35000，「12,345」→ 12345。
    缺数字就是没读到（不要补 0 冒充「0 赞」）。
    """
    text = str(value or "").strip()
    if not text:
        return None
    match = _VOTE.search(text.replace("赞同", ""))
    if not match:
        return None
    try:
        number = float(match.group(1).replace(",", ""))
    except ValueError:
        return None
    if match.group(2):
        number *= 10000
    return int(round(number))


def parse_answered_at(value):
    """知乎的回答时间文本 → UTC ISO，解析不出返回 ``None``。

    「编辑于 2024-01-02 03:04」/「发布于 2020-03-01」都是北京时间（见
    ``ZHIHU_TZ``）；只有日期时按当天 00:00+08:00。上游若已经给了 ISO（带
    ``Z`` 或偏移）就按 ISO 解析，不再套北京时区。
    """
    text = str(value or "").strip()
    if not text:
        return None
    iso = re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})", text)
    if iso:
        from ..common import normalize_datetime

        return normalize_datetime(iso.group(0), "auto")
    match = _ANSWERED_AT.search(text)
    if not match:
        return None
    year, month, day, hour, minute = match.groups()
    try:
        parsed = datetime(int(year), int(month), int(day),
                          int(hour or 0), int(minute or 0), tzinfo=ZHIHU_TZ)
    except ValueError:
        return None
    return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class ZhihuError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def kind_for_input(value):
    """Return "question" for www/bare zhihu question URLs, "article" for zhuanlan /p/<id>, else None."""
    text = (value or "").strip()
    if not text:
        return None
    kind = url_kind(text, _HOSTS, _kind_for_path)
    if kind:
        return kind
    return url_kind(text, _ZHUANLAN_HOSTS, _kind_for_zhuanlan_path)


def _kind_for_path(path):
    if _QUESTION_PATH.match(path):
        return "question"
    return None


def _kind_for_zhuanlan_path(path):
    if _ARTICLE_PATH.match(path):
        return "article"
    return None


def _max_answers(params):
    return clamp_int(params.get("max_answers", _ANSWERS_CAP), _ANSWERS_CAP, 1, _ANSWERS_CAP)


_ZHIHU_CHANNEL_ENV = {
    ZHIHU_COMMENTS_CHANNEL: "AIR_BROWSER_CMD_ZHIHU_COMMENTS",
    ZHIHU_CREATOR_CHANNEL: "AIR_BROWSER_CMD_ZHIHU_CREATOR",
}


def _bridge_call(url, params, channel):
    from ..discover.x_timeline import _limiter

    if channel in _ZHIHU_CHANNEL_ENV:
        # 新通道的默认环境变量名；zhihu_guest 保持原语义（registry 传什么用什么）。
        params = dict(params)
        params.setdefault("command_env", _ZHIHU_CHANNEL_ENV[channel])
        params.setdefault("fallback_command_env", "AIR_BROWSER_CMD")
    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: ZhihuError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise ZhihuError(str(payload.get("reason") or "browser_driver_error"), category)
    if result.login_required:
        raise ZhihuError("login_wall", ErrorClass.NEED_CREDENTIAL)
    if payload.get("blocked"):
        raise ZhihuError("risk_control_page", ErrorClass.PLATFORM_BLOCKED)
    if not result.complete or result.truncated:
        raise ZhihuError("truncated_text")
    return payload


def _bridge_fetch(url, params):
    payload = _bridge_call(url, params, ZHIHU_GUEST_CHANNEL)
    question = payload.get("question")
    answers = payload.get("answers")
    if not isinstance(question, dict) or not isinstance(answers, list) \
            or not all(isinstance(row, dict) for row in answers):
        raise ZhihuError("invalid_browser_payload")
    return question, answers, payload


def fetch_zhihu(value, params=None):
    """Fetch one zhihu question or zhuanlan article page (guest mode) as structured data.

    ``value`` is a question URL (``https://www.zhihu.com/question/<id>``) or
    column article URL (``https://zhuanlan.zhihu.com/p/<id>``).
    Returns ``{"kind": "question"|"article", "url", "title", "description", "answers":
    [{"author", "content", "vote", "answered_at", "truncated"}], "answer_count",
    "fetched_at"}``. Zero answers on a question (or empty content on an article)
    is EMPTY_RESULT. Requires ``AIR_BROWSER_CMD`` to point at the bridge command.
    """
    params = dict(params or {})
    kind = kind_for_input(value)
    if kind not in {"question", "article"}:
        raise ValueError(f"not a zhihu question or article URL: {value}")
    params["max_answers"] = _max_answers(params)
    question, answers, payload = _bridge_fetch(value, params)
    answers = answers[:params["max_answers"]]
    title = str(question.get("title") or "").strip()
    description = str(question.get("description") or "").strip()
    if not title:
        raise ZhihuError("question_title_missing")
    if kind == "question" and not answers:
        raise ZhihuError("question_has_no_answers", ErrorClass.EMPTY_RESULT)
    if kind == "article" and not answers and not description:
        raise ZhihuError("article_has_no_content", ErrorClass.EMPTY_RESULT)
    return {
        "kind": kind,
        "url": value,
        "final_url": payload.get("final_url") or value,
        "title": title,
        "description": description,
        "answers": [
            {
                "author": str(row.get("author") or ""),
                "content": str(row.get("content") or ""),
                # B2：vote 文本转数值、answered_at 转 UTC ISO；读不到就是 None，
                # 不写 0 / "" 冒充真实值。
                "vote": parse_vote(row.get("vote")),
                "answered_at": parse_answered_at(row.get("answered_at")),
                "vote_text": str(row.get("vote") or ""),
                "answered_at_text": str(row.get("answered_at") or ""),
                "truncated": bool(row.get("truncated")),
            }
            for row in answers
        ],
        "answer_count": len(answers),
        "captured": payload.get("captured"),
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def comments_target(value):
    """评论输入校验：问题页或回答页 URL → 原样返回（桥自己导航）。

    接受 ``/question/<id>``、``/question/<qid>/answer/<aid>``、``/answer/<id>``。
    其它输入抛 ``ValueError``（输入错误，不是上游坏了）。
    """
    from urllib.parse import urlparse

    text = (value or "").strip()
    parsed = urlparse(text)
    if parsed.netloc.endswith("zhihu.com"):
        path = parsed.path or ""
        if _ANSWER_IN_QUESTION.match(path) or _QUESTION_PATH.match(path) \
                or _ANSWER_PATH.match(path):
            return text
    raise ValueError(f"not a zhihu question or answer URL: {value}")


def people_token(value):
    """创作者主页输入 → 知乎 people token。

    接受 ``https://www.zhihu.com/people/<token>``（可带 ``/answers`` 等后缀）
    和裸 token。其它输入抛 ``ValueError``。
    """
    from urllib.parse import urlparse

    text = (value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{2,64}", text):
        return text
    parsed = urlparse(text)
    if parsed.netloc.endswith("zhihu.com"):
        match = _PEOPLE_PATH.match(parsed.path or "")
        if match:
            return match.group(1)
    raise ValueError(f"not a zhihu people id or profile URL: {value}")


def creator_answers_url(value):
    """创作者输入 → 桥要导航的 ``/people/<token>/answers`` 页面。"""
    return f"https://www.zhihu.com/people/{people_token(value)}/answers"


def _comment_row(row):
    return {
        "id": str(row.get("id") or ""),
        "author": str(row.get("author") or ""),
        "content": str(row.get("content") or "").strip(),
        "like_count": row.get("like_count"),
        "created_at": normalize_datetime(row.get("created_at"), "auto"),
        "reply_count": row.get("reply_count"),
        "sub_comments": [_comment_row(child) for child in (row.get("sub_comments") or [])
                         if isinstance(child, dict)],
    }


def fetch_zhihu_comments(value, params=None):
    """拉一个知乎问题/回答的评论（含二级回复），独立于详情的 action。

    ``value`` 是问题页或回答页 URL。返回 ``{"kind": "comments", "url",
    "question_title", "answer_id", "comment_count", "visible_comment_count",
    "sub_comment_count", "more_available", "login_limited", "comments": [...]}``。
    ``comment_count`` 是平台自己给的 ``paging.totals``/``counts.total``；只看到
    一部分时两个数都给，并把 ``login_limited`` 标出来。知乎的评论区要账号才
    展开——撞登录墙时桥报 ``NEED_CREDENTIAL``，不当成「没有评论」。需要
    ``AIR_BROWSER_CMD_ZHIHU_COMMENTS``（或 ``AIR_BROWSER_CMD``）。
    """
    params = dict(params or {})
    target = comments_target(value)
    payload = _bridge_call(target, params, ZHIHU_COMMENTS_CHANNEL)
    rows = payload.get("comments")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ZhihuError("invalid_browser_payload")
    if not rows:
        raise ZhihuError("no_visible_comments", ErrorClass.EMPTY_RESULT)
    comments = [_comment_row(row) for row in rows]
    visible = len(comments)
    sub_total = sum(len(row["sub_comments"]) for row in comments)
    declared = payload.get("comment_count")
    comment_count = declared if isinstance(declared, int) else None
    limited = bool(comment_count is not None and comment_count > visible)
    return {
        "kind": "comments",
        "url": target,
        "final_url": payload.get("url") or target,
        "question_title": str(payload.get("question_title") or ""),
        "answer_id": str(payload.get("answer_id") or ""),
        "comment_count": comment_count,
        "visible_comment_count": visible,
        "sub_comment_count": sub_total,
        "sub_comments_available": sub_total > 0,
        "more_available": limited,
        "login_limited": limited,
        "comments": comments,
        "channel": ZHIHU_COMMENTS_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def fetch_zhihu_creator(value, params=None):
    """按创作者 token/主页 URL 拉其回答列表（独立 action）。

    ``value`` 可以是 ``https://www.zhihu.com/people/<token>`` 或裸 token。
    返回 ``{"kind": "creator", "token", "creator": {"name","headline",
    "answer_count","articles_count","follower_count"}, "items": [{"kind","id",
    "title","excerpt","url","vote","comment_count","created_at"}], "item_count",
    "total"}``。需要 ``AIR_BROWSER_CMD_ZHIHU_CREATOR``（或 ``AIR_BROWSER_CMD``）。
    """
    params = dict(params or {})
    token = people_token(value)
    url = creator_answers_url(value)
    payload = _bridge_call(url, params, ZHIHU_CREATOR_CHANNEL)
    creator = payload.get("creator")
    items = payload.get("items")
    if not isinstance(creator, dict) or not isinstance(items, list) \
            or not all(isinstance(row, dict) for row in items):
        raise ZhihuError("invalid_browser_payload")
    if not items:
        raise ZhihuError("creator_has_no_visible_answers", ErrorClass.EMPTY_RESULT)
    declared = payload.get("total")
    return {
        "kind": "creator",
        "url": url,
        "final_url": payload.get("url") or url,
        "token": token,
        "creator": {
            "name": str(creator.get("name") or ""),
            "headline": str(creator.get("headline") or ""),
            "answer_count": creator.get("answer_count"),
            "articles_count": creator.get("articles_count"),
            "follower_count": creator.get("follower_count"),
        },
        "items": [
            {
                "kind": str(row.get("kind") or "answer"),
                "id": str(row.get("id") or ""),
                "title": str(row.get("title") or "").strip(),
                "excerpt": str(row.get("excerpt") or "").strip(),
                "url": str(row.get("url") or ""),
                "vote": row.get("vote"),
                "comment_count": row.get("comment_count"),
                "created_at": normalize_datetime(row.get("created_at"), "auto"),
            }
            for row in items
        ],
        "item_count": len(items),
        "total": declared if isinstance(declared, int) else None,
        "more_available": isinstance(declared, int) and declared > len(items),
        "channel": ZHIHU_CREATOR_CHANNEL,
        "complete": True,
        "captured": payload.get("captured"),
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
