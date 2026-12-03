"""arXiv 公开 Atom API：搜索与单篇读取的共享底层（匿名、无 key）。

端点 ``https://export.arxiv.org/api/query`` 返回 Atom XML；本模块只解析
``<entry>``，正文口径是论文摘要 + 作者 / 时间 / 分类 / PDF 链接等元数据。
全文 PDF 不在本通道范围内，``text_source=atom_abstract`` 如实标注。
"""

import re
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, http_json, normalize_datetime

API_BASE = "https://export.arxiv.org/api/query"
CHANNEL_SEARCH = "arxiv_search"
CHANNEL_PAPER = "arxiv_paper"

NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}
_ID = re.compile(r"^(?:\d{4}\.\d{4,5}|[a-z-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?$")


class ArxivError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


_limiter_lock = __import__("threading").Lock()
_limiter = None


def _clock():
    import time
    return time.monotonic()


def _sleep(seconds):
    import time
    time.sleep(seconds)


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 3000))
    with _limiter_lock:
        if _limiter is None or _limiter.min_interval != minimum / 1000:
            _limiter = RateLimiter(minimum, clock=_clock, sleep=_sleep)
        return _limiter


def _clean(value):
    return " ".join(str(value or "").split())


def _paper(entry):
    raw_id = _clean(entry.findtext("atom:id", default="", namespaces=NS))
    paper_id = raw_id.rsplit("/", 1)[-1]
    authors = [_clean(node.findtext("atom:name", default="", namespaces=NS))
               for node in entry.findall("atom:author", NS)]
    links = entry.findall("atom:link", NS)
    pdf = next((link.get("href") for link in links
                if link.get("title") == "pdf" or link.get("type") == "application/pdf"), "")
    categories = [node.get("term", "") for node in entry.findall("atom:category", NS)]
    return {
        "paper_id": paper_id,
        "abs_url": f"https://arxiv.org/abs/{paper_id}",
        "title": _clean(entry.findtext("atom:title", default="", namespaces=NS)),
        "summary": _clean(entry.findtext("atom:summary", default="", namespaces=NS)),
        "authors": [name for name in authors if name],
        "published": _clean(entry.findtext("atom:published", default="", namespaces=NS)),
        "updated": _clean(entry.findtext("atom:updated", default="", namespaces=NS)),
        "pdf_url": str(pdf or ""),
        "categories": [cat for cat in categories if cat],
        "comment": _clean(entry.findtext("arxiv:comment", default="", namespaces=NS)),
        "journal_ref": _clean(entry.findtext("arxiv:journal_ref", default="", namespaces=NS)),
    }


def parse_feed(body):
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise ArxivError(f"arXiv returned malformed Atom XML: {exc}", "UPSTREAM_BROKEN") from None
    return [_paper(entry) for entry in root.findall("atom:entry", NS)]


def entries_for(params, *, search_query=None, id_list=None):
    query = {"start": 0, "max_results": int(params.get("max_results", 10))}
    if search_query:
        query["search_query"] = search_query
    if id_list:
        query["id_list"] = id_list
    base = params.get("api_base", API_BASE).rstrip("/")
    url = f"{base}?{urllib.parse.urlencode(query)}"
    _limiter_for(params).reserve()
    request = urllib.request.Request(url, headers={"User-Agent": "AIR/1.0 (public API)"})
    body = http_json(
        request, max(1, int(float(params.get("timeout_s", 30)))), decode="text",
        error_factory=ArxivError,
        http_error=lambda code: ("arXiv request not found (HTTP 404)", "EMPTY_RESULT")
        if code == 404 else None,
        http_message="arXiv request failed with HTTP {code}",
        generic_message="arXiv request failed: {exc}",
    )
    papers = parse_feed(body)
    if not papers:
        raise ArxivError("arXiv Atom feed carried no entry", "EMPTY_RESULT")
    return papers


def kind_for_arxiv(url):
    """``arxiv.org/abs/<id>`` / ``/pdf/<id>`` → ``"paper"``；否则 ``None``。"""
    try:
        parsed = urllib.parse.urlparse((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower()
    if parsed.scheme not in {"http", "https"} or not (
            host == "arxiv.org" or host.endswith(".arxiv.org")):
        return None
    path = parsed.path or ""
    for prefix in ("/abs/", "/pdf/", "/html/"):
        if path.startswith(prefix):
            paper_id = path[len(prefix):].removesuffix(".pdf")
            return "paper" if _ID.match(paper_id) else None
    return None


def fetch_arxiv_paper(url, params=None):
    """读一篇 arXiv 论文元数据与摘要，返回 AIR 统一 fetch 字典。"""
    params = dict(params or {})
    if kind_for_arxiv(url) is None:
        raise ArxivError(f"not an arXiv paper URL: {url}", "INPUT_ERROR")
    paper_id = urllib.parse.urlparse(url).path.split("/", 2)[-1].removesuffix(".pdf")
    paper = entries_for(params, id_list=paper_id)[0]
    lines = [f"标题：{paper['title']}",
             f"作者：{', '.join(paper['authors'])}",
             f"发表：{paper['published']}"]
    if paper["journal_ref"]:
        lines.append(f"期刊：{paper['journal_ref']}")
    if paper["categories"]:
        lines.append(f"分类：{', '.join(paper['categories'])}")
    if paper["pdf_url"]:
        lines.append(f"PDF：{paper['pdf_url']}")
    lines.append(f"摘要：{paper['summary']}")
    return {
        "kind": "paper",
        "title": paper["title"],
        "url": paper["abs_url"],
        "author": ", ".join(paper["authors"]),
        "published_at": normalize_datetime(paper["published"], "iso"),
        "text": "\n\n".join(lines),
        "paper_id": paper["paper_id"],
        "text_source": "atom_abstract",
        "complete": True,
        "fetched_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }
