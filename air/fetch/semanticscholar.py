"""Semantic Scholar Graph API：搜索与单篇读取的共享底层。

匿名可用，但限流很紧：官方未带 key 的公共池实测会随机返回 ``HTTP 429``
（body：``Too Many Requests … apply for a key``）。本模块的处理口径：

* 429 退避 3 秒重试一次，仍 429 就如实抛 ``RATE_LIMITED``；
* 环境变量 ``SEMANTIC_SCHOLAR_API_KEY`` 存在时作为 ``x-api-key`` 发出（提额用，
  **仓库里不存任何 key**，申请入口见 docs/channel-status.md）；
* 单篇读取只给摘要 / TLDR / 元数据，``text_source`` 如实标注，不假装拿到了全文。
"""

import os
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, http_json, normalize_datetime

API_BASE = "https://api.semanticscholar.org/graph/v1"
CHANNEL_SEARCH = "s2_search"
CHANNEL_PAPER = "s2_paper"

API_KEY_ENV = "SEMANTIC_SCHOLAR_API_KEY"
SEARCH_FIELDS = "paperId,title,abstract,url,year,publicationDate,authors,citationCount,externalIds"
PAPER_FIELDS = SEARCH_FIELDS + ",tldr,venue,openAccessPdf"


class SemanticScholarError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def _sleep(seconds):
    import time
    time.sleep(seconds)


_limiter_lock = __import__("threading").Lock()
_limiter = None


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 1100))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = RateLimiter(minimum)
        return _limiter


def _http_error(code):
    if code == 400:
        return "Semantic Scholar rejected the query (HTTP 400)", "INPUT_ERROR"
    if code == 404:
        return "Semantic Scholar paper not found (HTTP 404)", "EMPTY_RESULT"
    return None


def _get(path, query, params, *, retries=None):
    base = params.get("api_base", API_BASE).rstrip("/")
    url = f"{base}/{path}?{urllib.parse.urlencode(query)}"
    headers = {"Accept": "application/json", "User-Agent": "AIR/1.0 (public API)"}
    key = os.environ.get(API_KEY_ENV)
    if key:
        headers["x-api-key"] = key
    request = urllib.request.Request(url, headers=headers)
    limiter = _limiter_for(params)
    attempts_left = int(params.get("retries", 2)) if retries is None else retries
    base_sleep = float(params.get("retry_sleep_s", 2))
    attempt = 0
    while True:
        limiter.reserve()
        try:
            return http_json(
                request, max(1, int(float(params.get("timeout_s", 25)))),
                error_factory=SemanticScholarError, http_error=_http_error,
                http_message="Semantic Scholar request failed with HTTP {code}",
                generic_message="Semantic Scholar request failed: {exc}",
            )
        except SemanticScholarError as exc:
            if exc.error_class == "RATE_LIMITED" and attempt < attempts_left:
                # 匿名公共池是共享配额，429 常是瞬时的：指数退避再试，仍 429 才上报。
                attempt += 1
                _sleep(base_sleep * (2 ** (attempt - 1)))
                continue
            raise


def search_payload(query, params):
    payload = _get("paper/search", {
        "query": query, "limit": int(params.get("page_size", 10)),
        "fields": SEARCH_FIELDS,
    }, params)
    rows = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(rows, list):
        raise SemanticScholarError("Semantic Scholar search response has no data list",
                                   "UPSTREAM_BROKEN")
    return rows


def paper_payload(paper_id, params):
    payload = _get(f"paper/{urllib.parse.quote(str(paper_id))}",
                   {"fields": PAPER_FIELDS}, params)
    if not isinstance(payload, dict) or not payload.get("paperId"):
        raise SemanticScholarError(f"Semantic Scholar paper {paper_id} was empty",
                                   "EMPTY_RESULT")
    return payload


def paper_url(paper_id):
    return f"https://www.semanticscholar.org/paper/{paper_id}"


def kind_for_semanticscholar(url):
    """``semanticscholar.org/paper/<paperId>`` → ``"paper"``；否则 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (
            host == "semanticscholar.org" or host.endswith(".semanticscholar.org")):
        return None
    parts = [part for part in (parsed.path or "").split("/") if part]
    if len(parts) == 2 and parts[0] == "paper":
        return "paper"
    return None


def _external_ids(payload):
    ids = payload.get("externalIds") if isinstance(payload.get("externalIds"), dict) else {}
    return {str(key): str(value) for key, value in ids.items() if value}


def fetch_semanticscholar_paper(url, params=None):
    """读一篇论文的摘要 / TLDR / 元数据，返回 AIR 统一 fetch 字典。"""
    params = dict(params or {})
    if kind_for_semanticscholar(url) is None:
        raise SemanticScholarError(f"not a Semantic Scholar paper URL: {url}", "INPUT_ERROR")
    paper_id = urllib.parse.urlparse(url).path.rstrip("/").rsplit("/", 1)[-1]
    paper = paper_payload(paper_id, params)
    authors = [str(item.get("name") or "") for item in (paper.get("authors") or [])
               if isinstance(item, dict)]
    lines = [f"标题：{paper.get('title') or ''}",
             f"作者：{', '.join(name for name in authors if name)}"]
    if paper.get("year"):
        lines.append(f"年份：{paper['year']}")
    if paper.get("venue"):
        lines.append(f"发表处：{paper['venue']}")
    if paper.get("citationCount") is not None:
        lines.append(f"引用数：{paper['citationCount']}")
    ids = _external_ids(paper)
    if ids:
        lines.append("外部 ID：" + ", ".join(f"{key}={value}" for key, value in ids.items()))
    pdf = (paper.get("openAccessPdf") or {}).get("url") if isinstance(
        paper.get("openAccessPdf"), dict) else None
    if pdf:
        lines.append(f"开放 PDF：{pdf}")
    abstract = str(paper.get("abstract") or "").strip()
    tldr = paper.get("tldr")
    tldr_text = str(tldr.get("text") or "").strip() if isinstance(tldr, dict) else ""
    text_source = "abstract"
    if abstract:
        lines.append(f"摘要：{abstract}")
    elif tldr_text:
        text_source = "tldr"
        lines.append(f"TLDR：{tldr_text}")
    else:
        text_source = "metadata_only"
        lines.append("摘要：上游未提供（只有元数据）")
    return {
        "kind": "paper",
        "title": str(paper.get("title") or ""),
        "url": url,
        "author": ", ".join(name for name in authors if name),
        "published_at": normalize_datetime(paper.get("publicationDate"), "iso"),
        "text": "\n\n".join(lines),
        "paper_id": str(paper.get("paperId") or paper_id),
        "text_source": text_source,
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
