"""Xiaoyuzhou podcast detail fetch via Next.js SSR ``__NEXT_DATA__`` (no login).

Offline contract: a page without ``__NEXT_DATA__`` or with missing key fields
fails honestly (UPSTREAM_BROKEN / EMPTY_RESULT); HTML body text is never used
to fabricate structured fields.

Pagination contract (P1-a, 2026-12-03): the anonymous SSR page carries only the
first screen and exposes **no** cursor, and the site's own continuation
endpoint (``POST https://api.xiaoyuzhoufm.com/v1/episode/list``) answers
anonymous callers with HTTP 401. So asking for more than the first screen is
refused up front as ``INPUT_ERROR: pagination_unsupported`` — before any
request is sent — instead of pretending a token/config would fix it.
"""

import json
import re
import urllib.request

from ..common import PlatformError, http_json, htmltext, normalize_datetime, url_kind

USER_AGENT = "Mozilla/5.0 AIR/1.0"
PODCAST_URL = "https://www.xiaoyuzhoufm.com/podcast/{}"
EPISODE_URL = "https://www.xiaoyuzhoufm.com/episode/{}"

_PODCAST_PATH = re.compile(r"^/podcast/([^/?#]+)/?$")
_EPISODE_PATH = re.compile(r"^/episode/([^/?#]+)/?$")
_HOSTS = {"xiaoyuzhoufm.com", "www.xiaoyuzhoufm.com"}

# 翻页不支持的固定口径（P1-a）：detail 以 pagination_unsupported 开头，便于
# 调用方按子类型判断，同时把「为什么」和「已拿到的部分在哪看」写在同一条里。
PAGINATION_UNSUPPORTED = (
    "pagination_unsupported: 小宇宙分页需要登录——匿名 POST "
    "https://api.xiaoyuzhoufm.com/v1/episode/list 实测 HTTP 401（2026-12-02/03），"
    "页面 SSR 的 __NEXT_DATA__ 只带首屏且不含任何 cursor/loadMoreKey，"
    "带 ?page=N 的页面请求也只返回同一份首屏。本通道只返回首屏；"
    "差多少条看 episodes_returned / episodes_missing / episodes_truncated。"
)


class XiaoyuzhouError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def kind_for_url(url):
    """Return "podcast" / "episode" for xiaoyuzhoufm detail URLs, else None."""
    return url_kind(url, _HOSTS, _kind_for_path)


def _kind_for_path(path):
    if _PODCAST_PATH.match(path):
        return "podcast"
    if _EPISODE_PATH.match(path):
        return "episode"
    return None


def _require_kind(url):
    kind = kind_for_url(url)
    if kind is None:
        raise ValueError(f"not a xiaoyuzhoufm podcast/episode URL: {url}")
    return kind


def _requested_pages(params):
    """Return the requested page count (default 1); reject nonsense up front."""
    raw = params.get("max_pages", 1)
    try:
        pages = int(raw)
    except (TypeError, ValueError):
        raise XiaoyuzhouError(f"max_pages 必须是 ≥1 的整数，收到 {raw!r}", "INPUT_ERROR")
    if isinstance(raw, bool) or pages < 1:
        raise XiaoyuzhouError(f"max_pages 必须是 ≥1 的整数，收到 {raw!r}", "INPUT_ERROR")
    return pages


def _http_get(url, timeout):
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return http_json(request, timeout, error_factory=XiaoyuzhouError,
                     http_error=lambda code: ("xiaoyuzhou page not found (HTTP 404)",
                                              "EMPTY_RESULT") if code == 404 else None,
                     http_message="xiaoyuzhou request failed with HTTP {code}",
                     generic_message="xiaoyuzhou request failed: {exc}",
                     decode="text")


def _parse_next_data(page_html):
    match = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', page_html, re.S)
    if not match:
        raise XiaoyuzhouError("page has no __NEXT_DATA__ script", "UPSTREAM_BROKEN")
    try:
        return json.loads(match.group(1))
    except json.JSONDecodeError as exc:
        raise XiaoyuzhouError(f"__NEXT_DATA__ is not valid JSON: {exc}") from exc


def _page_props(data):
    try:
        return data["props"]["pageProps"]
    except (KeyError, TypeError) as exc:
        raise XiaoyuzhouError("__NEXT_DATA__ structure changed (no pageProps)") from exc


def _episode_row(row):
    eid = row.get("eid")
    title = row.get("title")
    if not eid or not title:
        raise XiaoyuzhouError("episode entry missing eid/title", "EMPTY_RESULT")
    brief = htmltext(row.get("shownotes") or row.get("description") or "")
    return {
        "eid": eid,
        "title": title,
        "duration_seconds": row.get("duration"),
        # B6：pubDate 统一成 UTC ISO（上游给的是带 Z 的 ISO；无时区则按 UTC 解释）
        "published_at": normalize_datetime(row.get("pubDate"), "auto"),
        "url": EPISODE_URL.format(eid),
        "brief": brief,
        "play_count": row.get("playCount"),
    }


def parse_podcast_payload(url, data):
    pod = _page_props(data).get("podcast")
    if not isinstance(pod, dict):
        raise XiaoyuzhouError("__NEXT_DATA__ has no podcast object", "UPSTREAM_BROKEN")
    title = pod.get("title")
    if not title:
        raise XiaoyuzhouError("podcast title missing in __NEXT_DATA__", "EMPTY_RESULT")
    episodes = pod.get("episodes")
    if not isinstance(episodes, list) or not episodes:
        raise XiaoyuzhouError("podcast payload has no episodes", "EMPTY_RESULT")
    declared = pod.get("episodeCount")
    declared_count = declared if isinstance(declared, int) and not isinstance(declared, bool) else None
    # B3 触面诊断：SSR 只给首屏 episode 列表。当声明总数大于本次返回条数时，
    # 说明还有没拿到的单集（可能因首屏截断，也可能是付费集/隐藏集不可见），
    # 如实记录差值，不再让读者以为「这就是全部」。
    # 翻页本体不做（P1-a 结论）：站点分页走 api.xiaoyuzhoufm.com/v1/episode/list
    # + loadMoreKey，匿名实测 HTTP 401，页面 SSR 既不带 cursor 也不认 ?page=N，
    # 所以匿名没有第二条路；要翻页只能用户自带 access token（本通道不实现）。
    missing = max(0, declared_count - len(episodes)) if declared_count is not None else None
    return {
        "kind": "podcast",
        "url": url,
        "pid": pod.get("pid"),
        "title": title,
        "brief": pod.get("brief") or "",
        "description": pod.get("description") or "",
        "author": pod.get("author") or "",
        "subscribers": pod.get("subscriptionCount"),
        "episode_count": declared_count,
        "episodes_returned": len(episodes),
        "episodes_missing": missing,
        "episodes_truncated": bool(missing),
        # 机器可读的翻页结论：False = 只能拿首屏（原因见 PAGINATION_UNSUPPORTED）。
        "pagination_supported": False,
        "latest_published_at": normalize_datetime(pod.get("latestEpisodePubDate"), "auto"),
        "episodes": [_episode_row(row) for row in episodes],
    }


def parse_episode_payload(url, data):
    episode = _page_props(data).get("episode")
    if not isinstance(episode, dict):
        raise XiaoyuzhouError("__NEXT_DATA__ has no episode object", "UPSTREAM_BROKEN")
    title = episode.get("title")
    if not title:
        raise XiaoyuzhouError("episode title missing in __NEXT_DATA__", "EMPTY_RESULT")
    text = htmltext(episode.get("shownotes") or episode.get("description") or "")
    if not text.strip():
        raise XiaoyuzhouError("episode has no shownotes/description", "EMPTY_RESULT")
    pod = episode.get("podcast") if isinstance(episode.get("podcast"), dict) else {}
    return {
        "kind": "episode",
        "url": url,
        "eid": episode.get("eid"),
        "title": title,
        "published_at": normalize_datetime(episode.get("pubDate"), "auto"),
        "duration_seconds": episode.get("duration"),
        "play_count": episode.get("playCount"),
        "enclosure_url": (episode.get("enclosure") or {}).get("url"),
        "text": text,
        "podcast": {
            "pid": pod.get("pid"),
            "title": pod.get("title") or "",
            "author": pod.get("author") or "",
            "brief": pod.get("brief") or "",
            "url": PODCAST_URL.format(pod.get("pid") or ""),
        },
    }


def fetch_podcast(url, params=None):
    """Fetch one xiaoyuzhoufm detail page and return structured fields.

    Podcast pages return the podcast profile plus the episodes the page's
    SSR payload carries (first screen). Episode pages return the episode's
    shownotes text and its podcast info. Missing ``__NEXT_DATA__`` or key
    fields raise XiaoyuzhouError with an honest error class instead of
    scraping HTML body text.

    ``params["max_pages"]`` defaults to 1. Asking for more than the first
    screen is refused as ``INPUT_ERROR: pagination_unsupported`` **before any
    request goes out** (anonymous pagination has no working route — see the
    module docstring), so a caller can never mistake a truncated first screen
    for a paginated result.
    """
    params = params or {}
    kind = _require_kind(url)
    if kind == "podcast" and _requested_pages(params) > 1:
        raise XiaoyuzhouError(PAGINATION_UNSUPPORTED, "INPUT_ERROR")
    page_html = _http_get(url, params.get("timeout_s", 30))
    data = _parse_next_data(page_html)
    if kind == "podcast":
        return parse_podcast_payload(url, data)
    return parse_episode_payload(url, data)
