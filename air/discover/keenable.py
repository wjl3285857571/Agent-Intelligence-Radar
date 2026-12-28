"""Native Python discovery channel backed by Keenable Search API.

Design & boundaries:
* Pure Python standard library (``urllib`` + ``json``), zero external CLI.
* Credential resolution order: ``KEENABLE_API_KEY`` / ``KEENABLE_API_KEY_2``
  (env or ``~/.config/air/config.toml`` ``[credentials]``) with automatic
  round-robin + failover rotation; when no key is configured, falls back to
  the keyless public pool (``POST /v1/search/public`` + ``X-Keenable-Title``).
* Discovery layer only (links + snippets, ``index_only=True``, ``source="keenable"``);
  full article/post body fetching remains on AIR's existing fetch chains.
  Xiaohongshu candidates explicitly carry an excerpt-only note because full-body
  reading still requires a logged-in browser bridge.
* Doctor probe performs a zero-quota readiness check (never fires a live search).
"""

from __future__ import annotations

import json
import os
import re
import threading
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Any

from ..common import PlatformError, normalize_datetime, note_http_request
from ..config import resolve_credential_pool
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url

CHANNEL_ID = "keenable_search"
ENABLED_ENV = "AIR_KEENABLE_SEARCH"
SEARCH_ENDPOINT = "https://api.keenable.ai/v1/search"
PUBLIC_ENDPOINT = "https://api.keenable.ai/v1/search/public"
PUBLIC_TITLE = "Agent-Intelligence-Radar"
_USER_AGENT = "AIR/0.4 (+https://github.com/wjl3285857571/Agent-Intelligence-Radar)"

# Platform → site: domain scope used for discovery fallback.
PLATFORM_SITE_DOMAINS: dict[str, str] = {
    "xiaohongshu": "xiaohongshu.com",
    "douyin": "douyin.com",
    "weibo": "m.weibo.cn",
    "zhihu": "zhihu.com",
    "douban": "douban.com",
    "tieba": "tieba.baidu.com",
    "bilibili": "bilibili.com",
    "x": "x.com",
    "v2ex": "v2ex.com",
    "reddit": "reddit.com",
    "youtube": "youtube.com",
    "github": "github.com",
}

_MOBILE_DOUBAN_RE = re.compile(
    r"^https?://m\.douban\.com/(book|movie|music)/subject/(\d+)(?:/.*)?$",
    re.IGNORECASE,
)
_STATIC_TIEBA_RE = re.compile(
    r"^https?://(?:static\.)?tieba\.baidu\.com/p/(\d+)(?:[/?#].*)?$",
    re.IGNORECASE,
)


def _normalize_platform_url(platform: str, url: str) -> str:
    """Normalize mobile/static mirror URLs returned by search indexes into AIR fetchable URLs."""
    plat = (platform or "").strip().lower()
    if plat == "douban":
        m = _MOBILE_DOUBAN_RE.match(url)
        if m:
            return f"https://{m.group(1).lower()}.douban.com/subject/{m.group(2)}/"
    elif plat == "tieba":
        m = _STATIC_TIEBA_RE.match(url)
        if m:
            return f"https://tieba.baidu.com/p/{m.group(1)}"
    return url

_ARTICLE_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/(?:i|[A-Za-z0-9_]{1,15})/article/\d+",
    re.IGNORECASE,
)

_rr_lock = threading.Lock()
_rr_index = 0


class KeenableError(PlatformError):
    """Structured error raised by the Keenable discovery channel."""

    def __init__(self, detail: str, error_class: str | ErrorClass = ErrorClass.UPSTREAM_BROKEN):
        self.error_class = (
            error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        )
        super().__init__(detail)


def keenable_enabled(params: dict[str, Any] | None = None) -> bool:
    """Return True unless explicitly disabled via ``AIR_KEENABLE_SEARCH=0``."""
    raw = (os.environ.get(ENABLED_ENV) or "").strip().lower()
    if raw in {"0", "false", "no", "off"}:
        return False
    if params is not None and params.get("enabled") is False:
        return False
    return True


def resolve_keenable_keys() -> list[str]:
    """Resolve Keenable API keys in priority order (env → config.toml [credentials])."""
    return resolve_credential_pool("KEENABLE_API_KEY", "KEENABLE_API_KEY_2")


def _ordered_keys(keys: list[str]) -> list[str]:
    """Rotate key pool round-robin so dual accounts share load evenly."""
    global _rr_index
    if len(keys) <= 1:
        return list(keys)
    with _rr_lock:
        start = _rr_index % len(keys)
        _rr_index += 1
    return keys[start:] + keys[:start]


def _http_post_json(
    url: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str],
    timeout: float = 15.0,
) -> tuple[int, dict[str, Any]]:
    """POST JSON to Keenable and return ``(status_code, decoded_json)``."""
    data = json.dumps(body, ensure_ascii=False).encode("utf-8")
    req_headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": _USER_AGENT,
        **headers,
    }
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    try:
        note_http_request(req.full_url)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = int(getattr(resp, "status", 200) or 200)
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        code = int(getattr(exc, "code", 0) or 0)
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:180].strip()
        except Exception:
            pass
        if code == 429:
            raise KeenableError(f"keenable_rate_limited (HTTP 429): {detail}", ErrorClass.RATE_LIMITED) from exc
        if code in (401, 402):
            raise KeenableError(f"keenable_auth_or_quota (HTTP {code}): {detail}", ErrorClass.NEED_CREDENTIAL) from exc
        if code == 403:
            raise KeenableError(f"keenable_blocked (HTTP 403): {detail}", ErrorClass.PLATFORM_BLOCKED) from exc
        if code == 400:
            raise KeenableError(f"keenable_bad_request (HTTP 400): {detail}", ErrorClass.INPUT_ERROR) from exc
        raise KeenableError(f"keenable_http_{code}: {detail}", ErrorClass.UPSTREAM_BROKEN) from exc
    except TimeoutError as exc:
        raise KeenableError(f"keenable_timeout ({timeout:g}s)", ErrorClass.TIMEOUT) from exc
    except urllib.error.URLError as exc:
        reason = str(getattr(exc, "reason", exc))
        low = reason.lower()
        err_cls = ErrorClass.TIMEOUT if "timed out" in low or "timeout" in low else ErrorClass.UPSTREAM_BROKEN
        raise KeenableError(f"keenable_url_error: {reason[:160]}", err_cls) from exc
    except OSError as exc:
        raise KeenableError(f"keenable_os_error: {str(exc)[:160]}", ErrorClass.UPSTREAM_BROKEN) from exc

    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise KeenableError(f"keenable_invalid_json: {exc}", ErrorClass.UPSTREAM_BROKEN) from exc
    if not isinstance(payload, dict):
        raise KeenableError("keenable_invalid_payload: expected JSON object", ErrorClass.UPSTREAM_BROKEN)
    return status, payload


def _scoped_query(platform: str, query: str) -> str:
    domain = PLATFORM_SITE_DOMAINS.get((platform or "").strip().lower())
    clean_q = (query or "").strip()
    if domain and f"site:{domain}" not in clean_q.lower():
        return f"site:{domain} {clean_q}".strip()
    return clean_q


def _article_url_in(url: str, text: str) -> str:
    for candidate in (url, text):
        m = _ARTICLE_URL_RE.search(candidate or "")
        if m:
            return m.group(0)
    return ""


def _normalize_results(
    platform: str,
    raw_results: list[dict[str, Any]],
    *,
    limit: int,
    mode: str,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    plat = (platform or "").strip().lower()

    for item in raw_results:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        if not url or not url.startswith(("http://", "https://")):
            continue
        url = _normalize_platform_url(plat, url)
        canon = canonicalize_url(url)
        if canon in seen_urls:
            continue
        seen_urls.add(canon)

        title = str(item.get("title") or "").strip()
        snippet = str(item.get("snippet") or item.get("description") or "").strip()
        if not title:
            title = snippet[:120] or url

        article_url = _article_url_in(url, f"{title} {snippet}") if plat == "x" else ""
        is_article_preview = bool(article_url)
        if is_article_preview and "[长文仅预览]" not in title:
            title = f"[长文仅预览] {title}".strip()

        metrics: dict[str, Any] = {
            "index_only": True,
            "source": "keenable",
            "freshness": "index",
            "keenable_mode": mode,
        }
        if snippet:
            metrics["snippet"] = snippet[:400]
        if plat == "xiaohongshu":
            metrics["excerpt_only"] = True
            metrics["note"] = "小红书全文仍需登录态浏览器桥，当前为发现层摘录"
        if is_article_preview:
            metrics["article_preview_only"] = True
            metrics["preview_note"] = "X 长文仅预览，完整全文请走登录态 x_browser 通道"

        published = normalize_datetime(item.get("published_at"), "auto") if item.get("published_at") else None
        rows.append({
            "id": str(item.get("id") or ""),
            "title": title,
            "url": url,
            "author": "",
            "text": snippet or title,
            "snippet": snippet,
            "published_at": published,
            "metrics": metrics,
            "index_only": True,
            "source": "keenable",
            "freshness": "index",
            "article_preview_only": is_article_preview,
            "article_url": article_url,
            "preview_note": metrics.get("preview_note", ""),
        })
        if len(rows) >= limit:
            break
    return rows


def search_keenable(
    platform: str,
    query: str,
    params: dict[str, Any] | None = None,
    *,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Query Keenable for ``platform`` using ``site:<domain>`` and return normalized rows."""
    params = dict(params or {})
    if not keenable_enabled(params):
        raise KeenableError("keenable_search_disabled (AIR_KEENABLE_SEARCH=0)", ErrorClass.NEED_CONFIG)

    clean_q = (query or "").strip()
    if not clean_q:
        raise KeenableError("empty_query", ErrorClass.INPUT_ERROR)

    count = max(1, min(int(params.get("max_results") or params.get("limit") or limit or 10), 20))
    timeout_s = float(params.get("timeout_s", 15))
    body: dict[str, Any] = {
        "query": _scoped_query(platform, clean_q),
        "max_results": count,
    }

    keys = _ordered_keys(resolve_keenable_keys())
    errors: list[KeenableError] = []
    payload: dict[str, Any] | None = None
    used_mode = "public"

    for key in keys:
        try:
            _status, payload = _http_post_json(
                SEARCH_ENDPOINT,
                body,
                headers={"X-API-Key": key, "Authorization": f"Bearer {key}"},
                timeout=timeout_s,
            )
            used_mode = "keyed"
            break
        except KeenableError as exc:
            errors.append(exc)
            # Rotate on auth/quota/rate-limit/transient failures.
            continue

    if payload is None:
        # No configured key, or all keyed attempts failed → try keyless public pool.
        try:
            _status, payload = _http_post_json(
                PUBLIC_ENDPOINT,
                body,
                headers={"X-Keenable-Title": PUBLIC_TITLE},
                timeout=timeout_s,
            )
            used_mode = "public"
        except KeenableError as exc:
            errors.append(exc)
            priority = {
                ErrorClass.RATE_LIMITED.value: 0,
                ErrorClass.TIMEOUT.value: 1,
                ErrorClass.PLATFORM_BLOCKED.value: 2,
                ErrorClass.NEED_CREDENTIAL.value: 3,
                ErrorClass.UPSTREAM_BROKEN.value: 4,
            }
            raise min(errors, key=lambda err: priority.get(err.error_class, 9)) from exc

    raw_results = payload.get("results")
    if not isinstance(raw_results, list) or not raw_results:
        raise KeenableError(
            f"keenable_no_results: 未找到 {platform} 匹配结果",
            ErrorClass.EMPTY_RESULT,
        )

    rows = _normalize_results(platform, raw_results, limit=count, mode=used_mode)
    if not rows:
        raise KeenableError(
            f"keenable_no_valid_results: {platform} 返回结果缺少有效链接",
            ErrorClass.EMPTY_RESULT,
        )
    return rows


def keenable_row_to_candidate(row: dict[str, Any], platform: str, query: str) -> Candidate:
    """Convert one normalized Keenable row dict into an AIR ``Candidate``."""
    url = str(row.get("url") or "").strip()
    metrics = dict(row.get("metrics") or {})
    metrics.setdefault("index_only", True)
    metrics.setdefault("source", "keenable")
    return Candidate(
        platform=platform,
        title=str(row.get("title") or "").strip(),
        url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=str(row.get("author") or "").strip(),
        published_at=normalize_datetime(row.get("published_at"), "auto"),
        metrics=metrics,
        fetchability=platform_fetchability(platform),
        source_channel=CHANNEL_ID,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
        needs_browser=bool(row.get("article_preview_only")),
    )


def probe_keenable_search(timeout: float, channel: dict[str, Any]) -> tuple[bool, str]:
    """Doctor probe: zero-quota readiness check (never fires a live search)."""
    del timeout
    params = dict(channel.get("params") or {})
    if not keenable_enabled(params):
        raise KeenableError("keenable_search disabled (AIR_KEENABLE_SEARCH=0)", ErrorClass.NEED_CONFIG)
    keys = resolve_keenable_keys()
    if keys:
        return True, f"keenable_search ready (config keys={len(keys)}, zero-quota check)"
    return True, "keenable_search ready (keyless public pool fallback, zero-quota check)"
