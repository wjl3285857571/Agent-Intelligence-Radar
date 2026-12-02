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
from ..common import PlatformError, clamp_int, url_kind
from ..errors import ErrorClass
from .browser import BrowserFetchError, _command

ZHIHU_GUEST_CHANNEL = "zhihu_guest"
_QUESTION_PATH = re.compile(r"^/question/(\d+)")
_HOSTS = {"www.zhihu.com", "zhihu.com"}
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
    """知乎的回答时间文本 → UTC ISO（B6 口径），解析不出返回 ``None``。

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
    """Return "question" for zhihu question-page URLs, else None."""
    text = (value or "").strip()
    if not text:
        return None
    return url_kind(text, _HOSTS, _kind_for_path)


def _kind_for_path(path):
    if _QUESTION_PATH.match(path):
        return "question"
    return None


def _max_answers(params):
    return clamp_int(params.get("max_answers", _ANSWERS_CAP), _ANSWERS_CAP, 1, _ANSWERS_CAP)


def _bridge_fetch(url, params):
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(ZHIHU_GUEST_CHANNEL, params)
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
    question = payload.get("question")
    answers = payload.get("answers")
    if not isinstance(question, dict) or not isinstance(answers, list) \
            or not all(isinstance(row, dict) for row in answers):
        raise ZhihuError("invalid_browser_payload")
    return question, answers, payload


def fetch_zhihu(value, params=None):
    """Fetch one zhihu question page (guest mode) as structured data.

    ``value`` is a question URL of the form ``https://www.zhihu.com/question/<id>``.
    Returns ``{"kind": "question", "url", "title", "description", "answers":
    [{"author", "content", "vote", "answered_at", "truncated"}], "answer_count",
    "fetched_at"}``. Zero answers is EMPTY_RESULT (the question rendered but
    has none). Requires ``AIR_BROWSER_CMD`` to point at the bridge command.
    """
    params = dict(params or {})
    if kind_for_input(value) != "question":
        raise ValueError(f"not a zhihu question URL: {value}")
    params["max_answers"] = _max_answers(params)
    question, answers, payload = _bridge_fetch(value, params)
    answers = answers[:params["max_answers"]]
    title = str(question.get("title") or "").strip()
    if not title:
        raise ZhihuError("question_title_missing")
    if not answers:
        raise ZhihuError("question_has_no_answers", ErrorClass.EMPTY_RESULT)
    return {
        "kind": "question",
        "url": value,
        "final_url": payload.get("final_url") or value,
        "title": title,
        "description": str(question.get("description") or "").strip(),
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
