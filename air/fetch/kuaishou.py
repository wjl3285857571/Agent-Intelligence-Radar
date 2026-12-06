"""Kuaishou detail / comments / creator fetch through the browser bridge.

Three independent capabilities, one bridge script (``kuaishou.sh``) selected by
``AIR_KUAISHOU_MODE``:

* ``fetch_kuaishou_detail`` (channel ``kuaishou_detail``) — caption text, author,
  media direct link and the like count of one ``/short-video/<id>`` page.
* ``fetch_kuaishou_comments`` (channel ``kuaishou_comments``) — root comments the
  page itself requested (``visionCommentList``), plus the sub-comments that
  response already carries.  Measured 2026-12-06 as a guest: the page returns
  root comments but expanding a reply thread issues no request, so sub-comments
  stay empty and ``sub_comments_available`` is False — reported as such instead
  of pretending the video has no replies.
* ``fetch_kuaishou_creator`` (channel ``kuaishou_creator``) — a
  ``/profile/<user_id>`` page.  As a guest only the header renders (name /
  快手号 / bio / fan count); the works list is login-gated, so the channel
  raises ``NEED_CREDENTIAL`` and keeps the header it did read.

Nothing here signs, re-issues or replays a request, reads a cookie, logs in, or
solves a challenge.
"""

import os
import re
from urllib.parse import urlparse

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError
from ..errors import ErrorClass
from ..fetch.browser import _command

KUAISHOU_DETAIL_CHANNEL = "kuaishou_detail"
KUAISHOU_COMMENTS_CHANNEL = "kuaishou_comments"
KUAISHOU_CREATOR_CHANNEL = "kuaishou_creator"

_VIDEO_URL = re.compile(r"^https?://(?:www\.)?kuaishou\.com/short-video/([A-Za-z0-9_-]+)(?:[/?#]|$)")
_PROFILE_URL = re.compile(r"^https?://(?:www\.)?kuaishou\.com/profile/([A-Za-z0-9_-]+)(?:[/?#]|$)")
_KWAI_ID = re.compile(r"快手号[：:]\s*([A-Za-z0-9_.-]+)")
_FANS = re.compile(r"粉丝\s*([0-9.]+)\s*(万|亿)?")


class KuaishouFetchError(PlatformError):
    """An error reported by or detected around a kuaishou bridge call."""

    def __init__(self, error_class, reason):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        self.reason = reason
        super().__init__(reason)


def video_id(value):
    """Return the photo id of a kuaishou video URL, else None."""
    match = _VIDEO_URL.match((value or "").strip())
    return match.group(1) if match else None


def kind_for_input(value):
    """Return "detail" for kuaishou video URLs, else None."""
    return "detail" if video_id(value) else None


def _error_class_from(payload):
    declared = payload.get("error_class")
    if not declared:
        return ErrorClass.UPSTREAM_BROKEN
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def _run(url, params, mode, channel_id, expected, allow_login_wall=False):
    """Run the bridge once; ``expected`` is the URL matcher for this channel."""
    text = (url or "").strip()
    if not expected.match(text):
        raise KuaishouFetchError(ErrorClass.INPUT_ERROR, f"unsupported_url:{channel_id}")
    params = dict(params or {})
    params.setdefault("command_env", "AIR_BROWSER_CMD_KUAISHOU")
    command = _command(params)
    env = {**os.environ, "AIR_KUAISHOU_MODE": mode}
    with slot("kuaishou"):
        result = run_bridge(
            command, text, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: KuaishouFetchError(error_class, reason),
            env=env,
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        raise KuaishouFetchError(_error_class_from(payload),
                                 payload.get("reason") or "browser_driver_error")
    if result.login_required and not allow_login_wall:
        raise KuaishouFetchError(ErrorClass.NEED_CREDENTIAL, f"login_required:{channel_id}")
    if payload.get("blocked"):
        raise KuaishouFetchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if not result.complete or result.truncated:
        raise KuaishouFetchError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    return payload, result.elapsed_ms, command[0]


def _strings(value):
    return [item for item in (value or []) if isinstance(item, str) and item]


def fetch_kuaishou_detail(url, params):
    """Read one kuaishou video page: caption text + media direct link."""
    payload, elapsed_ms, driver = _run(url, params, "detail", KUAISHOU_DETAIL_CHANNEL, _VIDEO_URL)
    text = payload.get("text")
    if not isinstance(text, str) or not text.strip():
        raise KuaishouFetchError(ErrorClass.EMPTY_RESULT, "empty_detail_text")
    media = payload.get("media") or {}
    media = media if isinstance(media, dict) else {}
    statistics = payload.get("statistics") or {}
    statistics = statistics if isinstance(statistics, dict) else {}
    return {
        "url": url,
        "final_url": payload.get("final_url") or url,
        "text": text,
        "text_source": "detail_caption",
        "title": payload.get("title") or text.split("\n")[0],
        "author": payload.get("author") or "",
        "complete": True,
        "media": {
            "video_urls": _strings(media.get("video_urls")),
            "cover_urls": _strings(media.get("cover_urls")),
        },
        "statistics": statistics,
        "photo_id": payload.get("photo_id") or video_id(url) or "",
        "meta": {
            "driver": driver,
            "text_len": len(text),
            "elapsed_ms": elapsed_ms,
            "captured": payload.get("captured", 0),
        },
    }


def fetch_kuaishou_comments(url, params):
    """Read the comments the page itself loaded for one kuaishou video."""
    payload, elapsed_ms, driver = _run(url, params, "comments", KUAISHOU_COMMENTS_CHANNEL, _VIDEO_URL)
    comments = payload.get("comments")
    if not isinstance(comments, list) or not all(isinstance(item, dict) for item in comments):
        raise KuaishouFetchError(ErrorClass.UPSTREAM_BROKEN, "invalid_comments_payload")
    if not comments:
        raise KuaishouFetchError(ErrorClass.EMPTY_RESULT, "no_comments")
    sub_total = sum(len(item.get("sub_comments") or []) for item in comments)
    return {
        "url": url,
        "final_url": payload.get("final_url") or url,
        "photo_id": video_id(url) or "",
        "comment_count": payload.get("comment_count"),
        "comments": comments,
        "sub_comment_count": sub_total,
        # 游客态展开回复不发请求：二级评论拿不到时如实标 False，
        # 由调用方决定要不要带登录态再取。
        "sub_comments_available": bool(payload.get("sub_comments_available")) or sub_total > 0,
        "complete": True,
        "meta": {
            "driver": driver,
            "elapsed_ms": elapsed_ms,
            "captured": payload.get("captured", 0),
            "root_comments": len(comments),
        },
    }


def parse_creator_header(text):
    """Parse the guest-rendered profile header (``.user-info`` innerText).

    Layout as measured 2026-12-06::

        义沉沉
        快手号：C7770006
        性别：
        <bio … 可能多行>
        关注 35 粉丝 151万
    """
    lines = [line.strip() for line in (text or "").split("\n") if line.strip()]
    if not lines:
        return {"name": "", "kuaishou_id": "", "bio": "", "fan_count": None}
    kuaishou_id = ""
    bio_lines = []
    for line in lines[1:]:
        match = _KWAI_ID.search(line)
        if match:
            kuaishou_id = match.group(1)
            continue
        if line.startswith("性别"):
            continue
        if re.match(r"^(关注|粉丝|作品)\b", line):
            continue
        bio_lines.append(line)
    fan_count = None
    fans = _FANS.search(" ".join(lines))
    if fans:
        value = float(fans.group(1))
        unit = fans.group(2)
        fan_count = int(value * (10000 if unit == "万" else 100000000 if unit == "亿" else 1))
    return {
        "name": lines[0],
        "kuaishou_id": kuaishou_id,
        "bio": "\n".join(bio_lines),
        "fan_count": fan_count,
    }


def fetch_kuaishou_creator(url, params):
    """Read one kuaishou creator profile: header always, works list when available."""
    # 创作者页游客态本身就是「头部有、作品列表没有」，所以这里不让登录墙
    # 提前短路：先把头部读出来，再按「有没有作品列表」决定要不要报 NEED_CREDENTIAL。
    payload, elapsed_ms, driver = _run(url, params, "creator", KUAISHOU_CREATOR_CHANNEL,
                                       _PROFILE_URL, allow_login_wall=True)
    creator = payload.get("creator") or {}
    creator = creator if isinstance(creator, dict) else {}
    header = parse_creator_header(creator.get("user_info_text") or "")
    matched = _PROFILE_URL.match(url.strip())
    profile = {
        "id": creator.get("id") or (matched.group(1) if matched else ""),
        "name": creator.get("name") or header["name"],
        "kuaishou_id": creator.get("kuaishou_id") or header["kuaishou_id"],
        "bio": creator.get("bio") or header["bio"],
        "avatar": creator.get("avatar") or "",
        "fan_count": creator.get("fan_count") if creator.get("fan_count") is not None else header["fan_count"],
    }
    works = [row for row in (payload.get("results") or []) if isinstance(row, dict) and row.get("url")]
    if not works:
        # 头部读到了、作品列表没有：游客态就是这个结果（作品列表要登录），
        # 抛 NEED_CREDENTIAL 并把已读到的头部带在 detail 里，不给假空列表。
        raise KuaishouFetchError(
            ErrorClass.NEED_CREDENTIAL,
            "login_required:works_list" + (f"|header={profile['name']}" if profile["name"] else ""),
        )
    return {
        "url": url,
        "final_url": payload.get("final_url") or url,
        "creator": profile,
        "works": works,
        "complete": True,
        "meta": {
            "driver": driver,
            "elapsed_ms": elapsed_ms,
            "captured": payload.get("captured", 0),
            "works_count": len(works),
        },
    }
