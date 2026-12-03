"""脉脉（maimai.cn）：职言搜索 + 单条职言详情（**登录态**浏览器桥）。

2026-12-04 在本机实测（桥 = ``AIR_BRIDGE_BIN=ego-browser``，ego 会话已登录）：

* **职言搜索**只走站点自己的标签页路由
  ``/web/search_center?type=gossip&query=<kw>&highlight=true``：同一路由的
  ``type=status`` / ``type=company`` / ``type=job`` 渲染不出结果列表，``type=contact``
  出的是人脉卡。结果条目（``li.list-group-item``）没有 href —— 点整行由页面 handler
  调 ``window.open('/web/gossip_detail?gid=…&egid=…')``；桥脚本临时接管
  ``window.open`` 只记录参数、再用真实鼠标点前 N 条，把页面自己算出的详情地址读回来。
  取不到地址的条目直接丢弃，绝不拼路径。
* **单条详情**要带 ``egid`` 的地址才渲染正文：``/web/gossip_detail?gid=&egid=``
  会 302 到 ``/community/gossip-detail/<gid>?gid=&egid=``；只带 ``gid`` 时
  ``GossipDetailContent`` 不出现（实测）。作者 / 时间 / 圈子可见性 / 话题 / 正文都在
  该块里；作者名是页面给的脱敏昵称，时间页面只给 ``MM-DD``，原样透传不补年份。
* 互动区那排数字没有 aria / title 标注，映射不出来，只透传 ``metrics_raw`` 原文。
* 未登录：任何 web 页面 302 到 ``/platform/login``；滑块 / 人机验证 / 风控文案由桥
  如实上报，这里直接判 ``PLATFORM_BLOCKED`` 停手，不做任何绕过尝试。
"""

import re
import urllib.parse
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, require_query_and_limit
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain
from .browser import _command

CHANNEL_SEARCH = "maimai_search_browser"
CHANNEL_POST = "maimai_post_browser"

SEARCH_BASE = "https://maimai.cn/web/search_center"
#: 职言搜索的路由参数（站点标签页实测跳转的就是这三个）。
SEARCH_TYPE_GOSSIP = "gossip"
_HOSTS = {"maimai.cn", "www.maimai.cn"}
_DETAIL_PATHS = ("/web/gossip_detail", "/community/gossip-detail")

#: 搜索结果卡里的「发布者:」前缀（页面原样文案）。
_AUTHOR_PREFIX = re.compile(r"^发布者[:：]\s*")


class MaimaiError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _detail_parts(value):
    """``/web/gossip_detail`` 或 ``/community/gossip-detail/<gid>`` → (gid, 有无 egid)。"""
    try:
        parsed = urllib.parse.urlparse((value or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in _HOSTS:
        return None
    path = parsed.path or ""
    if not path.startswith(_DETAIL_PATHS):
        return None
    params = urllib.parse.parse_qs(parsed.query)
    gid = (params.get("gid") or [""])[0].strip()
    if not gid:
        tail = path.rstrip("/").rsplit("/", 1)[-1]
        gid = tail if tail.isdigit() else ""
    if not gid:
        return None
    egid = (params.get("egid") or [""])[0].strip()
    return gid, bool(egid)


def gossip_id(value):
    """详情 URL → gid；不是职言详情页返回 ``None``。"""
    parts = _detail_parts(value)
    return parts[0] if parts else None


def kind_for_maimai(value):
    """职言详情 URL → ``"post"``；其它返回 ``None``。"""
    return "post" if _detail_parts(value) else None


def search_url(query):
    return (f"{SEARCH_BASE}?type={SEARCH_TYPE_GOSSIP}"
            f"&query={urllib.parse.quote(str(query), safe='')}&highlight=true")


def _run(url, params, channel):
    """跑一次桥，返回 payload；登录墙 / 风控 / 缺桥按 AIR 错误类抛 ``MaimaiError``。"""
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 100)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: MaimaiError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise MaimaiError(str(payload.get("reason") or "browser_driver_error"), category)
    # 人机验证 / 风控先于登录墙判：验证页本身也可能带「登录」字样。
    if payload.get("challenge") or payload.get("blocked"):
        raise MaimaiError(
            "脉脉返回人机验证 / 风控页（未做任何绕过尝试，按红线停手）",
            ErrorClass.PLATFORM_BLOCKED)
    if payload.get("login_required"):
        raise MaimaiError(
            "脉脉对未登录会话不渲染职言搜索结果 / 详情。登录入口：air login maimai",
            ErrorClass.NEED_CREDENTIAL)
    return payload


def _metrics(row):
    likes = str(row.get("likes") or "").strip()
    comments = str(row.get("comments") or "").strip()
    return {
        "likes": likes or None,
        "comments": comments or None,
        "likes_available": bool(likes),
        "comments_available": bool(comments),
        # 卡片上「N 赞 M 评论」原样文本（如「7 赞 32 评论」）。
        "counts_text": str(row.get("counts_raw") or "").strip(),
    }


def _absolute(value):
    """页面 ``window.open`` 给的是站内相对路径（``/web/gossip_detail?...``），补成绝对地址。"""
    url = str(value or "").strip()
    if not url:
        return ""
    if url.startswith("/"):
        return "https://maimai.cn" + url
    return url


def _candidate_from_row(row, query, channel):
    url = _absolute(row.get("url"))
    if kind_for_maimai(url) is None:
        return None
    preview = str(row.get("preview") or "").strip()
    author = _AUTHOR_PREFIX.sub("", str(row.get("author") or "").strip())
    if not preview and not author:
        return None  # 卡片上没有可读字段：不当候选，也不编标题
    title = preview.splitlines()[0].strip() if preview else ""
    return Candidate(
        platform="maimai",
        title=title,
        url=url,
        canonical_url=canonicalize_url(url),
        author=author,
        published_at=None,  # 搜索卡不显示时间；详情页才有，原样透传
        metrics=_metrics(row),
        fetchability=platform_fetchability("maimai"),
        source_channel=channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    payload = _run(search_url(query), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise MaimaiError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise MaimaiError(
            f"脉脉职言搜索页没有返回结果卡：{query}（不拿空列表冒充「搜不到」）",
            ErrorClass.EMPTY_RESULT)
    return rows


def search_maimai(query, limit=5, *, health=None):
    """登录态职言搜索 → 候选列表（薪资爆料 / 员工评价类帖子）。"""
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_maimai", {
        CHANNEL_SEARCH: lambda params: _search(params, query),
    }, health=health)
    candidates = [candidate for candidate in
                  (_candidate_from_row(row, query, outcome.used_channel)
                   for row in outcome.value if isinstance(row, dict))
                  if candidate is not None]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise MaimaiError(f"No valid maimai gossip posts for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel


def _first_line(text, limit=80):
    line = (text or "").splitlines()[0].strip() if text else ""
    return line[:limit]


def fetch_maimai_post(url, params=None):
    """读一条职言详情（登录态浏览器），返回 ``{"kind": "post", "text": ...}``。"""
    params = dict(params or {})
    parts = _detail_parts(url)
    if parts is None:
        raise MaimaiError(f"not a maimai gossip detail URL: {url}", ErrorClass.INPUT_ERROR)
    gid, has_egid = parts
    if not has_egid:
        raise MaimaiError(
            f"脉脉职言详情地址 {gid} 缺少 egid：实测只有带 egid 的地址才渲染正文"
            "（egid 由搜索结果卡点击后页面自己给出，不要手拼）",
            ErrorClass.INPUT_ERROR)
    payload = _run(url, params, CHANNEL_POST)
    if not payload.get("found"):
        raise MaimaiError(
            f"脉脉职言 {gid} 的详情页没有渲染帖子正文（GossipDetailContent 缺失）",
            ErrorClass.EMPTY_RESULT)
    body = str(payload.get("body") or "").strip()
    author = str(payload.get("author") or "").strip()
    published_at = str(payload.get("published_at") or "").strip()
    circle = str(payload.get("circle") or "").strip()
    metrics_raw = str(payload.get("metrics_raw") or "").strip()
    topics = payload.get("topics")
    topics = [str(item).strip() for item in topics if str(item).strip()] \
        if isinstance(topics, list) else []
    if not body:
        raise MaimaiError(
            f"脉脉职言 {gid} 没有可读的正文（不拿页面其它区块冒充）",
            ErrorClass.EMPTY_RESULT)
    title = _first_line(body)
    text_parts = []
    if author:
        text_parts.append(f"作者：{author}")
    if published_at:
        text_parts.append(f"时间：{published_at}")
    if circle:
        text_parts.append(f"圈子：{circle}")
    if topics:
        text_parts.append("话题：" + " / ".join(topics))
    text_parts.append("正文：\n" + body)
    if metrics_raw:
        text_parts.append(f"互动（页面原样数字，未映射）：{metrics_raw}")
    return {
        "kind": "post",
        "gid": gid,
        "url": url,
        "final_url": payload.get("final_url") or url,
        "title": title,
        "author": author,
        # 页面只给 MM-DD，原样透传；不猜年份。
        "published_at": published_at,
        "circle": circle,
        "topics": topics,
        "body": body,
        "metrics_raw": metrics_raw,
        "text": "\n\n".join(text_parts).strip(),
        "text_source": "dom",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
