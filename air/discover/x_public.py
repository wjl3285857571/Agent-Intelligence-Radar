"""Native Python public-index search and paginated comments channels for X (Twitter).

Pure Python standard-library implementation (zero external CLI dependencies):
* ``x_public_search``: guest, index-based (non-realtime) X discovery across
  public web search indexes (DuckDuckGo HTML / Bing ``site:x.com``). Article
  links (``x.com/i/article/...`` or ``x.com/<handle>/article/...``) are tagged
  as preview-only; full articles remain on ``x_browser``.
* ``x_public_comments``: guest paginated X replies via rotating public Nitter
  instances (configurable via ``AIR_X_NITTER_INSTANCES``), with page/count
  caps, root-post deduplication, and explicit completeness flags.
"""

from __future__ import annotations

import html
import json
import os
import re
import threading
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from typing import Any

from ..common import PlatformError, normalize_datetime
from ..config import resolve_credential_pool
from ..errors import ErrorClass

CHANNEL_SEARCH = "x_public_search"
CHANNEL_COMMENTS = "x_public_comments"
ACTION_COMMENTS = "fetch_x_comments"

PUBLIC_SEARCH_ENV = "AIR_X_PUBLIC_SEARCH"
NITTER_INSTANCES_ENV = "AIR_X_NITTER_INSTANCES"
TAVILY_ENDPOINT = "https://api.tavily.com/search"
DEFAULT_SEARCH_ENGINES: tuple[str, ...] = ("tavily", "keenable", "duckduckgo", "bing")

_tavily_rr_lock = threading.Lock()
_tavily_rr_index = 0

DEFAULT_NITTER_INSTANCES: tuple[str, ...] = (
    "https://xcancel.com",
    "https://nitter.net",
    "https://nitter.privacyredirect.com",
    "https://nitter.poast.org",
)

_USER_AGENT = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

_ARTICLE_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:i|[A-Za-z0-9_]{1,15})/article/\d+",
    re.IGNORECASE,
)
_STATUS_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,15})/status/(\d+)",
    re.IGNORECASE,
)
_STATUS_PATH_RE = re.compile(
    r"/([A-Za-z0-9_]{1,15})/status/(\d+)(?:[#/?]|$)",
    re.IGNORECASE,
)
_ANCHOR_RE = re.compile(
    r'<a\b[^>]*\bhref=["\']([^"\']+)["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_TAG_RE = re.compile(r"<[^>]+>")
_SPACE_RE = re.compile(r"\s+")

# Nitter HTML parsing patterns (tolerant across Nitter forks/xcancel).
_NITTER_ITEM_SPLIT_RE = re.compile(
    r'(?=<div[^>]+class=["\'][^"\']*\btimeline-item\b[^"\']*["\'])',
    re.IGNORECASE,
)
_NITTER_USERNAME_RE = re.compile(
    r'class=["\'][^"\']*\busername\b[^"\']*["\'][^>]*>(.*?)</a>',
    re.IGNORECASE | re.DOTALL,
)
_NITTER_CONTENT_RE = re.compile(
    r'class=["\'][^"\']*\btweet-content\b[^"\']*["\'][^>]*>(.*?)</div>',
    re.IGNORECASE | re.DOTALL,
)
_NITTER_DATE_RE = re.compile(
    r'class=["\'][^"\']*\btweet-date\b[^"\']*["\'][^>]*>.*?title=["\']([^"\']+)["\']',
    re.IGNORECASE | re.DOTALL,
)
_NITTER_LINK_RE = re.compile(
    r'href=["\'](/[^"\']+/status/(\d+)(?:#m)?)["\']',
    re.IGNORECASE,
)
_NITTER_CURSOR_RE = re.compile(
    r'class=["\'][^"\']*\bshow-more\b[^"\']*["\'][^>]*>.*?href=["\']([^"\']*cursor=[^"\']+)["\']',
    re.IGNORECASE | re.DOTALL,
)
_NITTER_STAT_RE = re.compile(
    r'icon-(comment|retweet|heart|quote)[^>]*></span>\s*([\d,]+)',
    re.IGNORECASE,
)


class XPublicError(PlatformError):
    """Structured error raised by AIR's native public X channels."""

    def __init__(self, detail: str, error_class: str | ErrorClass = ErrorClass.UPSTREAM_BROKEN):
        self.error_class = (
            error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        )
        super().__init__(detail)


def public_search_enabled(params: dict[str, Any] | None = None) -> bool:
    """Return True unless explicitly disabled via ``AIR_X_PUBLIC_SEARCH=0``."""
    raw = (os.environ.get(PUBLIC_SEARCH_ENV) or "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if params is not None and params.get("enabled") is False:
        return False
    return True


def resolve_nitter_instances(params: dict[str, Any] | None = None) -> list[str]:
    """Resolve Nitter base URLs: ``AIR_X_NITTER_INSTANCES`` → ``params['instances']`` → defaults."""
    raw_env = (os.environ.get(NITTER_INSTANCES_ENV) or "").strip()
    if raw_env:
        items = [u.strip().rstrip("/") for u in raw_env.split(",") if u.strip()]
        if items:
            return items
    raw_param = (params or {}).get("instances")
    if isinstance(raw_param, (list, tuple)):
        items = [str(u).strip().rstrip("/") for u in raw_param if str(u).strip()]
        if items:
            return items
    return list(DEFAULT_NITTER_INSTANCES)


def _strip_html(fragment: str) -> str:
    text = _TAG_RE.sub(" ", fragment or "")
    text = html.unescape(text)
    return _SPACE_RE.sub(" ", text).strip()


def _http_get(
    url: str,
    *,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, str]:
    """Perform a simple HTTP GET and return ``(status_code, text)``."""
    req_headers = {
        "User-Agent": _USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            body = resp.read().decode("utf-8", errors="replace")
            return status, body
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 429:
            raise XPublicError(f"http_429_rate_limited ({url})", ErrorClass.RATE_LIMITED) from exc
        if code == 403:
            raise XPublicError(f"http_403_blocked ({url})", ErrorClass.PLATFORM_BLOCKED) from exc
        if code == 404:
            raise XPublicError(f"http_404_not_found ({url})", ErrorClass.EMPTY_RESULT) from exc
        raise XPublicError(f"http_{code}_error ({url})", ErrorClass.UPSTREAM_BROKEN) from exc
    except TimeoutError as exc:
        raise XPublicError(f"http_timeout ({url})", ErrorClass.TIMEOUT) from exc
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        low = reason.lower()
        err_cls = ErrorClass.TIMEOUT if "timed out" in low or "timeout" in low else ErrorClass.UPSTREAM_BROKEN
        raise XPublicError(f"http_url_error: {reason[:160]}", err_cls) from exc
    except OSError as exc:
        raise XPublicError(f"http_os_error: {str(exc)[:160]}", ErrorClass.UPSTREAM_BROKEN) from exc


def _has_article_link(url: str, text: str) -> str:
    for candidate in (url, text):
        m = _ARTICLE_URL_RE.search(candidate or "")
        if m:
            return m.group(0)
    return ""


def _unwrap_search_href(href: str) -> str:
    """Decode DuckDuckGo ``uddg=`` redirects and relative wrappers."""
    raw = html.unescape((href or "").strip())
    if not raw:
        return ""
    if raw.startswith("//"):
        raw = "https:" + raw
    parsed = urllib.parse.urlsplit(raw)
    qs = urllib.parse.parse_qs(parsed.query)
    if "uddg" in qs and qs["uddg"]:
        return urllib.parse.unquote(qs["uddg"][0])
    return raw


def _extract_x_rows_from_search_html(
    page_html: str,
    *,
    engine: str,
    limit: int,
) -> list[dict[str, Any]]:
    """Extract deduplicated X status/article rows from a search engine HTML page."""
    rows: list[dict[str, Any]] = []
    seen_keys: set[str] = set()

    for match in _ANCHOR_RE.finditer(page_html or ""):
        href = _unwrap_search_href(match.group(1))
        anchor_text = _strip_html(match.group(2))
        if not href:
            continue

        status_m = _STATUS_URL_RE.search(href)
        article_m = _ARTICLE_URL_RE.search(href)
        if status_m:
            handle = status_m.group(1)
            tid = status_m.group(2)
            canonical_url = f"https://x.com/{handle}/status/{tid}"
            dedupe_key = f"status:{tid}"
        elif article_m:
            canonical_url = article_m.group(0)
            parts = urllib.parse.urlsplit(canonical_url).path.strip("/").split("/")
            handle = parts[0] if parts and parts[0].lower() != "i" else ""
            tid = parts[-1] if parts and parts[-1].isdigit() else ""
            dedupe_key = f"article:{canonical_url.lower()}"
        else:
            continue

        if dedupe_key in seen_keys:
            continue
        seen_keys.add(dedupe_key)

        # Grab a short trailing text window as snippet fallback when anchor text is thin.
        snippet = anchor_text
        if len(snippet) < 18:
            tail = _strip_html((page_html or "")[match.end(): match.end() + 600])
            if tail:
                snippet = f"{snippet} {tail}".strip()[:220]
        if not snippet:
            snippet = canonical_url

        article_url = _has_article_link(canonical_url, snippet)
        is_article_preview = bool(article_url)
        metrics: dict[str, Any] = {}
        if is_article_preview:
            metrics["article_preview_only"] = True

        rows.append({
            "id": tid,
            "url": canonical_url,
            "author": f"@{handle}" if handle else "",
            "text": snippet,
            "published_at": None,
            "metrics": metrics or None,
            "engine": engine,
            "index_only": True,
            "freshness": "index",
            "article_preview_only": is_article_preview,
            "article_url": article_url,
            "preview_note": (
                "X 长文仅预览，完整全文请走登录态 x_browser 通道"
                if is_article_preview
                else ""
            ),
        })
        if len(rows) >= limit:
            break

    return rows


def _search_engine_url(engine: str, query: str) -> str:
    scoped = f"site:x.com {query}".strip()
    encoded = urllib.parse.quote_plus(scoped)
    if engine == "duckduckgo":
        return f"https://html.duckduckgo.com/html/?q={encoded}"
    if engine == "bing":
        return f"https://www.bing.com/search?q={encoded}&setlang=en"
    raise XPublicError(f"unsupported_search_engine: {engine}", ErrorClass.INPUT_ERROR)


def _rank_error(errors: list[XPublicError]) -> XPublicError:
    priority = {
        ErrorClass.RATE_LIMITED.value: 0,
        ErrorClass.PLATFORM_BLOCKED.value: 1,
        ErrorClass.TIMEOUT.value: 2,
        ErrorClass.UPSTREAM_BROKEN.value: 3,
        ErrorClass.EMPTY_RESULT.value: 4,
    }
    return min(errors, key=lambda exc: priority.get(exc.error_class, 9))


def _http_post_json(
    url: str,
    body: dict[str, Any],
    *,
    timeout: float = 15.0,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, Any]]:
    """Perform a JSON POST and return ``(status_code, decoded_json)``."""
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
    }
    if headers:
        req_headers.update(headers)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        if code == 429:
            raise XPublicError(f"http_429_rate_limited ({url})", ErrorClass.RATE_LIMITED) from exc
        if code in (401, 402):
            raise XPublicError(f"http_{code}_credential ({url})", ErrorClass.NEED_CREDENTIAL) from exc
        if code == 403:
            raise XPublicError(f"http_403_blocked ({url})", ErrorClass.PLATFORM_BLOCKED) from exc
        raise XPublicError(f"http_{code}_error ({url})", ErrorClass.UPSTREAM_BROKEN) from exc
    except TimeoutError as exc:
        raise XPublicError(f"http_timeout ({url})", ErrorClass.TIMEOUT) from exc
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        low = reason.lower()
        err_cls = ErrorClass.TIMEOUT if "timed out" in low or "timeout" in low else ErrorClass.UPSTREAM_BROKEN
        raise XPublicError(f"http_url_error: {reason[:160]}", err_cls) from exc
    except OSError as exc:
        raise XPublicError(f"http_os_error: {str(exc)[:160]}", ErrorClass.UPSTREAM_BROKEN) from exc
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise XPublicError(f"http_invalid_json ({url})", ErrorClass.UPSTREAM_BROKEN) from exc
    if not isinstance(payload, dict):
        raise XPublicError(f"http_invalid_payload ({url})", ErrorClass.UPSTREAM_BROKEN)
    return status, payload


def _ordered_tavily_keys() -> list[str]:
    global _tavily_rr_index
    keys = resolve_credential_pool("TAVILY_API_KEY", "TAVILY_API_KEY_2")
    if len(keys) <= 1:
        return keys
    with _tavily_rr_lock:
        start = _tavily_rr_index % len(keys)
        _tavily_rr_index += 1
    return keys[start:] + keys[:start]


def _normalize_x_result_item(
    *,
    url: str,
    title: str,
    snippet: str,
    engine: str,
    published_at: Any = None,
) -> dict[str, Any] | None:
    status_m = _STATUS_URL_RE.search(url or "")
    article_m = _ARTICLE_URL_RE.search(url or "")
    if status_m:
        handle = status_m.group(1)
        tid = status_m.group(2)
        canonical_url = f"https://x.com/{handle}/status/{tid}"
    elif article_m:
        canonical_url = article_m.group(0)
        parts = urllib.parse.urlsplit(canonical_url).path.strip("/").split("/")
        handle = parts[0] if parts and parts[0].lower() != "i" else ""
        tid = parts[-1] if parts and parts[-1].isdigit() else ""
    else:
        return None

    text = (snippet or title or canonical_url).strip()
    article_url = _has_article_link(canonical_url, f"{title} {text}")
    is_article_preview = bool(article_url)
    metrics: dict[str, Any] = {}
    if is_article_preview:
        metrics["article_preview_only"] = True

    return {
        "id": tid,
        "url": canonical_url,
        "author": f"@{handle}" if handle else "",
        "text": text,
        "published_at": normalize_datetime(published_at, "auto") if published_at else None,
        "metrics": metrics or None,
        "engine": engine,
        "index_only": True,
        "freshness": "index",
        "article_preview_only": is_article_preview,
        "article_url": article_url,
        "preview_note": (
            "X 长文仅预览，完整全文请走登录态 x_browser 通道"
            if is_article_preview
            else ""
        ),
    }


def _search_tavily_leg(query: str, *, limit: int, timeout_s: float) -> list[dict[str, Any]]:
    """Primary X index leg backed by Tavily Search API (dual-key rotation; skipped if unconfigured)."""
    keys = _ordered_tavily_keys()
    if not keys:
        return []
    errors: list[XPublicError] = []
    for key in keys:
        try:
            _status, payload = _http_post_json(
                TAVILY_ENDPOINT,
                {
                    "api_key": key,
                    "query": query,
                    "include_domains": ["x.com", "twitter.com"],
                    "max_results": limit,
                    "search_depth": "basic",
                },
                timeout=timeout_s,
            )
        except XPublicError as exc:
            errors.append(exc)
            continue
        raw_results = payload.get("results")
        if not isinstance(raw_results, list):
            continue
        rows: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            row = _normalize_x_result_item(
                url=str(item.get("url") or ""),
                title=str(item.get("title") or ""),
                snippet=str(item.get("content") or ""),
                engine="tavily",
                published_at=item.get("published_date"),
            )
            if row and row["url"] not in seen:
                seen.add(row["url"])
                rows.append(row)
                if len(rows) >= limit:
                    break
        if rows:
            return rows
    if errors:
        raise _rank_error(errors)
    return []


def _search_keenable_leg(query: str, *, limit: int, timeout_s: float) -> list[dict[str, Any]]:
    """Second X index leg backed by AIR's native Keenable discovery channel."""
    from .keenable import KeenableError, keenable_enabled, search_keenable

    if not keenable_enabled():
        return []
    try:
        raw_rows = search_keenable("x", query, {"timeout_s": timeout_s, "max_results": limit}, limit=limit)
    except KeenableError as exc:
        if exc.error_class == ErrorClass.EMPTY_RESULT.value:
            return []
        raise XPublicError(str(exc), exc.error_class) from exc
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw_rows:
        row = _normalize_x_result_item(
            url=str(item.get("url") or ""),
            title=str(item.get("title") or ""),
            snippet=str(item.get("snippet") or item.get("text") or ""),
            engine="keenable",
            published_at=item.get("published_at"),
        )
        if row and row["url"] not in seen:
            seen.add(row["url"])
            rows.append(row)
            if len(rows) >= limit:
                break
    return rows


def search_x_public(
    query: str,
    params: dict[str, Any] | None = None,
    *,
    limit: int = 10,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Run guest index-based X search: Tavily → Keenable → DuckDuckGo → Bing (no Exa)."""
    params = dict(params or {})
    if not public_search_enabled(params):
        raise XPublicError("x_public_search_disabled", ErrorClass.NEED_CONFIG)

    count = max(1, min(int(params.get("count") or limit or 10), 50))
    timeout_s = float(params.get("timeout_s", 20))
    engines = tuple(params.get("engines") or DEFAULT_SEARCH_ENGINES)

    collected: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    used_engines: list[str] = []
    errors: list[XPublicError] = []

    for engine in engines:
        eng = str(engine).strip().lower()
        try:
            if eng == "tavily":
                rows = _search_tavily_leg(query, limit=count, timeout_s=timeout_s)
            elif eng == "keenable":
                rows = _search_keenable_leg(query, limit=count, timeout_s=timeout_s)
            else:
                url = _search_engine_url(eng, query)
                _status, page_html = _http_get(url, timeout=timeout_s)
                rows = _extract_x_rows_from_search_html(page_html, engine=eng, limit=count)
        except XPublicError as exc:
            errors.append(exc)
            continue

        if rows:
            used_engines.append(eng)
            for row in rows:
                if row["url"] in seen_urls:
                    continue
                seen_urls.add(row["url"])
                collected.append(row)
                if len(collected) >= count:
                    break
        if len(collected) >= count:
            break

    if not collected:
        if errors:
            raise _rank_error(errors)
        raise XPublicError(
            "x_public_no_results: 公开索引未返回匹配的 X 帖子",
            ErrorClass.EMPTY_RESULT,
        )

    article_preview_count = sum(1 for row in collected if row.get("article_preview_only"))
    diagnostics = {
        "via": ",".join(used_engines),
        "engines_tried": list(engines),
        "index_only": True,
        "freshness": "index",
        "article_preview_count": article_preview_count,
        "row_count": len(collected),
    }
    return collected, diagnostics


def _parse_status_target(url_or_id: str) -> tuple[str, str]:
    """Return ``(handle, tweet_id)`` from an X URL or bare numeric tweet ID."""
    target = (url_or_id or "").strip()
    if not target:
        raise XPublicError("missing_tweet_target: 需要 X 帖子 URL 或数字 ID", ErrorClass.INPUT_ERROR)
    if target.isdigit():
        return "i", target
    m = _STATUS_URL_RE.search(target)
    if m:
        return m.group(1), m.group(2)
    raise XPublicError(f"invalid_tweet_target: {target}", ErrorClass.INPUT_ERROR)


def _parse_nitter_page(
    page_html: str,
    *,
    root_tid: str,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str | None]:
    """Parse one Nitter status page into ``(root_post, replies, next_cursor_href)``."""
    root_post: dict[str, Any] | None = None
    replies: list[dict[str, Any]] = []
    seen_ids: set[str] = set()

    blocks = _NITTER_ITEM_SPLIT_RE.split(page_html or "")
    for block in blocks:
        if "timeline-item" not in block.lower():
            continue
        link_m = _NITTER_LINK_RE.search(block)
        if not link_m:
            continue
        path_m = _STATUS_PATH_RE.search(link_m.group(1))
        if not path_m:
            continue
        handle = path_m.group(1)
        tid = path_m.group(2)

        user_m = _NITTER_USERNAME_RE.search(block)
        if user_m:
            parsed_handle = _strip_html(user_m.group(1)).lstrip("@").strip()
            if parsed_handle:
                handle = parsed_handle

        content_m = _NITTER_CONTENT_RE.search(block)
        body = _strip_html(content_m.group(1)) if content_m else ""

        date_m = _NITTER_DATE_RE.search(block)
        published_at = normalize_datetime(date_m.group(1), "auto") if date_m else None

        stats: dict[str, int] = {}
        stat_map = {"comment": "replies", "retweet": "reposts", "heart": "likes", "quote": "quotes"}
        for icon, raw_num in _NITTER_STAT_RE.findall(block):
            num_str = raw_num.replace(",", "")
            if num_str.isdigit():
                stats[stat_map[icon.lower()]] = int(num_str)

        record = {
            "id": tid,
            "author": f"@{handle}",
            "handle": handle,
            "url": f"https://x.com/{handle}/status/{tid}",
            "content": body,
            "published_at": published_at,
            "metrics": stats or None,
        }
        if tid == root_tid:
            if root_post is None:
                root_post = record
            continue
        if tid in seen_ids:
            continue
        seen_ids.add(tid)
        replies.append(record)

    cursor_m = _NITTER_CURSOR_RE.search(page_html or "")
    next_href = html.unescape(cursor_m.group(1)).strip() if cursor_m else None
    return root_post, replies, next_href


def _build_next_nitter_url(instance: str, handle: str, tid: str, next_href: str) -> str:
    if next_href.startswith(("http://", "https://")):
        return next_href
    if next_href.startswith("?"):
        return f"{instance}/{handle}/status/{tid}{next_href}"
    if next_href.startswith("/"):
        return f"{instance}{next_href}"
    return f"{instance}/{handle}/status/{tid}?{next_href}"


def fetch_x_comments(
    url_or_id: str,
    params: dict[str, Any] | None = None,
    *,
    count: int = 50,
    pages: int = 5,
) -> dict[str, Any]:
    """Fetch paginated X post comments via rotating public Nitter instances."""
    params = dict(params or {})
    handle, root_tid = _parse_status_target(url_or_id)
    max_count = max(1, min(int(params.get("count") or count or 50), 200))
    max_pages = max(1, min(int(params.get("pages") or pages or 5), 20))
    timeout_s = float(params.get("timeout_s", 20))
    instances = resolve_nitter_instances(params)

    errors: list[XPublicError] = []
    for instance in instances:
        root_post: dict[str, Any] | None = None
        all_replies: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        pages_fetched = 0
        has_more = False
        next_url: str | None = f"{instance}/{handle}/status/{root_tid}"

        try:
            while next_url and pages_fetched < max_pages and len(all_replies) < max_count:
                _status, page_html = _http_get(next_url, timeout=timeout_s)
                if "rate limit" in page_html.lower() and "timeline-item" not in page_html.lower():
                    raise XPublicError(f"nitter_rate_limited ({instance})", ErrorClass.RATE_LIMITED)
                page_root, page_replies, next_href = _parse_nitter_page(page_html, root_tid=root_tid)
                pages_fetched += 1
                if root_post is None and page_root is not None:
                    root_post = page_root
                for row in page_replies:
                    if row["id"] in seen_ids:
                        continue
                    seen_ids.add(row["id"])
                    all_replies.append(row)
                    if len(all_replies) >= max_count:
                        break
                if next_href and len(all_replies) < max_count:
                    has_more = True
                    next_url = _build_next_nitter_url(instance, handle, root_tid, next_href)
                else:
                    has_more = bool(next_href)
                    next_url = None
        except XPublicError as exc:
            errors.append(exc)
            continue

        if not all_replies and root_post is None:
            errors.append(XPublicError(f"nitter_unparsed_page ({instance})", ErrorClass.UPSTREAM_BROKEN))
            continue

        if not all_replies:
            raise XPublicError(
                "no_comments: 未获取到评论（帖子可能无回复或实例未返回回复区）",
                ErrorClass.EMPTY_RESULT,
            )

        root_replies_total = None
        if root_post and isinstance(root_post.get("metrics"), dict):
            root_replies_total = root_post["metrics"].get("replies")

        hit_page_cap = pages_fetched >= max_pages and has_more
        hit_count_cap = len(all_replies) >= max_count and has_more
        fewer_than_declared = (
            root_replies_total is not None and len(all_replies) < root_replies_total
        )
        possibly_incomplete = bool(hit_page_cap or hit_count_cap or has_more or fewer_than_declared)

        notes: list[str] = []
        if hit_page_cap:
            notes.append(f"已达页数上限（pages={max_pages}）")
        if hit_count_cap:
            notes.append(f"已达条数上限（count={max_count}）")
        if fewer_than_declared:
            notes.append(f"根帖显示共 {root_replies_total} 条回复，本次实取 {len(all_replies)} 条")
        if not notes and possibly_incomplete:
            notes.append("上游存在更多分页未继续拉取")

        return {
            "kind": "x_comments",
            "platform": "x",
            "channel": CHANNEL_COMMENTS,
            "url": f"https://x.com/{handle}/status/{root_tid}",
            "root_post_id": root_tid,
            "root_post": root_post,
            "comments": all_replies,
            "comment_count": len(all_replies),
            "root_replies_total": root_replies_total,
            "pages_fetched": pages_fetched,
            "max_pages": max_pages,
            "max_count": max_count,
            "possibly_incomplete": possibly_incomplete,
            "completeness_note": "；".join(notes) if notes else "完整",
            "via": instance,
            "text_source": "x_public_comments",
            "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        }

    if errors:
        raise _rank_error(errors)
    raise XPublicError("no_nitter_instances_configured", ErrorClass.NEED_CONFIG)


def probe_x_public_search(timeout: float, channel: dict[str, Any]) -> tuple[bool, str]:
    """Doctor probe for ``x_public_search`` (zero-quota leg readiness check)."""
    del timeout
    params = dict(channel.get("params") or {})
    if not public_search_enabled(params):
        raise XPublicError("x_public_search_disabled (AIR_X_PUBLIC_SEARCH=0)", ErrorClass.NEED_CONFIG)
    from .keenable import keenable_enabled, resolve_keenable_keys

    legs: list[str] = []
    tavily_keys = resolve_credential_pool("TAVILY_API_KEY", "TAVILY_API_KEY_2")
    if tavily_keys:
        legs.append(f"tavily(keys={len(tavily_keys)})")
    if keenable_enabled():
        k_keys = resolve_keenable_keys()
        legs.append(f"keenable({'keys=' + str(len(k_keys)) if k_keys else 'public'})")
    legs.extend(("duckduckgo", "bing"))
    return True, f"x_public_search ok (index-only/non-realtime; zero-quota check; legs={','.join(legs)})"


def probe_x_public_comments(timeout: float, channel: dict[str, Any]) -> tuple[bool, str]:
    """Doctor probe for ``x_public_comments`` (rotating Nitter instance reachability)."""
    params = dict(channel.get("params") or {})
    instances = resolve_nitter_instances(params)
    errors: list[XPublicError] = []
    for instance in instances:
        try:
            status, body = _http_get(instance + "/", timeout=min(float(timeout), 10.0))
            if 200 <= status < 400 and len(body) > 100:
                return True, f"x_public_comments ok (nitter instance={instance})"
        except XPublicError as exc:
            errors.append(exc)
            continue
    if errors:
        raise _rank_error(errors)
    raise XPublicError("x_public_comments_no_reachable_instance", ErrorClass.UPSTREAM_BROKEN)
