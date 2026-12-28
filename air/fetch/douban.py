"""豆瓣：条目页读取 + 站内搜索（游客态浏览器桥）。

2026-12-04 在本机实测（桥 = ``AIR_BRIDGE_BIN=ego-browser``）：

* 纯 HTTP ``GET movie.douban.com/subject/<id>/`` → 200，但响应体是
  ``sec.douban.com`` 的 SHA-512 工作量证明挑战页（隐藏表单 tok/cha/sol，
  页面自己的 JS 算完 nonce 再 POST 回 ``/c``）。Python 侧拿不到条目内容；
  **浏览器正常导航时该挑战由站点自己的 JS 完成**，桥只做正常导航，不读
  挑战字段、不代填表单、不解验证码 —— 等同于一个普通浏览器用户访问。
* ``search.douban.com/movie/subject_search?search_text=`` → 「搜索访问太频繁。」
  （限流墙，游客态实测；如实报 rate_limited，不伪造结果）。
* ``movie.douban.com/j/subject_suggest?q=`` → 恒返回 ``[]``（该接口已失效）。
* ``movie.douban.com/j/new_search_subjects?...&keyword=`` → 带 keyword 恒 0 条
  （keyword 被忽略，只当「选电影」列表用）。
* ``www.douban.com/search?q=`` → 游客可读，返回「相关书影音」卡片（电影 /
  图书 / 音乐，带**原样**评分与评价人数）。所以搜索通道走这个入口。

评分只取页面原样文本（如 ``8.7``），不四舍五入、不做区间推测；取不到时
``rating=None`` + ``rating_available=False``。
"""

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

CHANNEL_SUBJECT = "douban_subject_browser"
CHANNEL_SEARCH = "douban_search_browser"

SEARCH_BASE = "https://www.douban.com/search"

# 条目页的三种「书影音」类型 → 主机名。音乐/图书/电影的条目页模板基本一致
# （标题、评分、#info、简介、标签、短评），所以一个通道覆盖三类。
KIND_HOSTS = {
    "movie": "movie.douban.com",
    "book": "book.douban.com",
    "music": "music.douban.com",
}
_HOST_KINDS = {host: kind for kind, host in KIND_HOSTS.items()}
# 搜索结果卡片的类型标签 → 条目类型（豆瓣站内搜索只给这三类书影音）。
_TYPE_LABELS = {"[电影]": "movie", "[图书]": "book", "[音乐]": "music"}

_SUBJECT_PATH = "/subject/"
_MAX_COMMENTS = 8


class DoubanError(PlatformError):
    def __init__(self, detail, error_class=ErrorClass.UPSTREAM_BROKEN):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _subject_parts(value):
    """``(kind, subject_id)`` —— 解析 ``<movie|book|music>.douban.com/subject/<id>/``。"""
    if not isinstance(value, str) or not value.isprintable():
        return None
    try:
        parsed = urllib.parse.urlsplit(value.strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    host = parsed.netloc.lower()
    path = parsed.path
    if host == "m.douban.com":
        kind, _, rest = path.removeprefix("/").partition("/")
        path = "/" + rest
    else:
        kind = _HOST_KINDS.get(host)
    if kind not in KIND_HOSTS or not path.startswith(_SUBJECT_PATH):
        return None
    subject_id = path[len(_SUBJECT_PATH):].split("/", 1)[0]
    if not subject_id.isascii() or not subject_id.isdigit():
        return None
    return kind, subject_id


def kind_for_douban(value):
    """书影音条目页 → ``"movie"`` / ``"book"`` / ``"music"``；其它返回 ``None``。"""
    parts = _subject_parts(value)
    return parts[0] if parts else None


def subject_url(kind, subject_id):
    return f"https://{KIND_HOSTS[kind]}/subject/{subject_id}/"


def search_url(query):
    return f"{SEARCH_BASE}?q={urllib.parse.quote(str(query), safe='')}"


def _run(url, params, channel):
    """跑一次桥，返回 payload；风控 / 限流 / 缺桥按 AIR 错误类抛 ``DoubanError``。"""
    from ..discover.x_timeline import _limiter

    command = _command(params)
    limiter = _limiter(channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 90)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: DoubanError(reason, error_class),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise DoubanError(str(payload.get("reason") or "browser_driver_error"), category)
    # 限流墙先于其它判定：搜索页给的就是这一句，判成 UPSTREAM_BROKEN 会误导
    # 使用者以为豆瓣整个挂了。
    if payload.get("rate_limited"):
        raise DoubanError(
            "豆瓣返回「搜索访问太频繁」（站点限流墙，未做任何绕过尝试）",
            ErrorClass.RATE_LIMITED)
    if payload.get("blocked"):
        raise DoubanError(
            "豆瓣返回安全验证 / 加载中页面（未做任何绕过尝试，按红线停手）",
            ErrorClass.PLATFORM_BLOCKED)
    if result.login_required:
        raise DoubanError("豆瓣该页要求登录：air login douban", ErrorClass.NEED_CREDENTIAL)
    return payload


def _rating_fields(payload):
    """评分只透传页面原样文本；拿不到就明确标不可用，不四舍五入、不推测。"""
    raw = str(payload.get("rating") or "").strip()
    if raw:
        return raw, True
    return None, False


def _subject_text(payload, kind):
    """条目正文：标题 + 评分 + 基本信息 + 简介 + 标签 + 热门短评。"""
    parts = []
    title = str(payload.get("title") or "").strip()
    year = str(payload.get("year") or "").strip()
    if title:
        parts.append(f"{title}{' ' + year if year else ''}")
    rating, available = _rating_fields(payload)
    if available:
        count = str(payload.get("rating_count") or "").strip()
        parts.append(f"豆瓣评分：{rating}" + (f"（{count}）" if count else ""))
    info = str(payload.get("info") or "").strip()
    if info:
        parts.append("基本信息：\n" + info)
    intro = str(payload.get("intro") or "").strip()
    if intro:
        parts.append("简介：\n" + intro)
    tags = [str(item).strip() for item in (payload.get("tags") or []) if str(item).strip()]
    if tags:
        parts.append("标签：" + " / ".join(tags))
    comments = payload.get("hot_comments") or []
    lines = []
    for item in comments[:_MAX_COMMENTS]:
        if not isinstance(item, dict):
            continue
        text = str(item.get("text") or "").strip()
        if not text:
            continue
        author = str(item.get("author") or "").strip() or "匿名"
        votes = str(item.get("votes") or "").strip()
        lines.append(f"[{author}] {text}" + (f"（{votes} 有用）" if votes else ""))
    if lines:
        parts.append("热门短评：\n" + "\n".join(lines))
    return "\n\n".join(parts).strip()


def fetch_douban_subject(url, params=None):
    """读书影音条目页（游客态浏览器），返回 ``{"kind": <类型>, "text": ...}``。"""
    params = dict(params or {})
    parts = _subject_parts(url)
    if parts is None:
        raise DoubanError("not a Douban subject URL", ErrorClass.INPUT_ERROR)
    kind, subject_id = parts
    target = subject_url(kind, subject_id)
    payload = _run(target, params, CHANNEL_SUBJECT)
    text = _subject_text(payload, kind)
    if not text:
        raise DoubanError("豆瓣条目页没有可读内容", ErrorClass.EMPTY_RESULT)
    rating, rating_available = _rating_fields(payload)
    tags = payload.get("tags")
    comments = payload.get("hot_comments")
    return {
        "kind": kind,
        "subject_id": subject_id,
        "url": url,
        "final_url": payload.get("final_url") or target,
        "title": str(payload.get("title") or "").strip(),
        "year": str(payload.get("year") or "").strip(),
        "rating": rating,
        "rating_available": rating_available,
        "rating_count": str(payload.get("rating_count") or "").strip() or None,
        "info": str(payload.get("info") or "").strip(),
        "intro": str(payload.get("intro") or "").strip(),
        "tags": [str(item).strip() for item in tags if str(item).strip()]
        if isinstance(tags, list) else [],
        "hot_comments": [item for item in comments if isinstance(item, dict)]
        if isinstance(comments, list) else [],
        "text": text,
        "text_source": "dom",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def _candidate_from_card(card, query):
    """搜索结果卡片 → 候选；类型/ID 认不出来就返回 ``None``（不拼猜的 URL）。"""
    kind = _TYPE_LABELS.get(str(card.get("type") or "").strip())
    if kind is None:
        return None
    href = str(card.get("href") or "")
    match = __import__("re").search(r"uri=/" + kind + r"/(\d+)", href)
    if match is None:
        return None
    subject_id = match.group(1)
    url = subject_url(kind, subject_id)
    rating, rating_available = _rating_fields(card)
    title = str(card.get("title") or "").strip()
    return Candidate(
        platform="douban", title=title, url=url,
        canonical_url=canonicalize_url(url), author="",
        published_at=None,
        # 评分与评价人数是卡片上原样出现的文本，进 metrics 随候选一起序列化。
        metrics={"rating": rating, "rating_available": rating_available,
                 "rating_count": str(card.get("rating_count") or "").strip() or None,
                 "kind": kind},
        fetchability=platform_fetchability("douban"),
        source_channel=CHANNEL_SEARCH,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search(params, query):
    payload = _run(search_url(query), params, CHANNEL_SEARCH)
    rows = payload.get("results")
    if not isinstance(rows, list):
        raise DoubanError("bridge returned no results list", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise DoubanError(f"豆瓣搜索没有返回书影音结果：{query}", ErrorClass.EMPTY_RESULT)
    return rows


def search_douban(query, limit=5, *, health=None):
    require_query_and_limit(query, limit, strip=True)
    from ..discover.keenable import (CHANNEL_ID as KEENABLE_CHANNEL_ID, keenable_enabled,
                                     keenable_row_to_candidate, search_keenable)
    callables = {CHANNEL_SEARCH: lambda params: _search(params, query)}
    channel_ids = [CHANNEL_SEARCH]
    if keenable_enabled():
        callables[KEENABLE_CHANNEL_ID] = lambda params: search_keenable("douban", query, params, limit=limit)
        channel_ids = None
    outcome = run_chain("search_douban", callables, health=health, channel_ids=channel_ids)
    if outcome.used_channel == KEENABLE_CHANNEL_ID:
        candidates = [keenable_row_to_candidate(row, "douban", query)
                      for row in outcome.value if isinstance(row, dict)]
    else:
        candidates = [candidate for candidate in
                      (_candidate_from_card(card, query) for card in outcome.value
                       if isinstance(card, dict))
                      if candidate is not None]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise DoubanError(f"No valid Douban subjects for {query}", ErrorClass.EMPTY_RESULT)
    return kept[:limit], dropped, outcome.used_channel
