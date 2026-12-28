"""RSS 2.0 and Atom feed discovery."""

import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

from ..common import PlatformError, normalize_datetime, note_http_request, require_query_and_limit, watch_tail
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import filter_candidates
from ..registry import run_chain


class FeedError(PlatformError):
    def __init__(self, message, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(message)


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _child(element, name):
    for child in list(element):
        if _tag(child) == name:
            return child
    return None


def _text(element, name):
    child = _child(element, name)
    return (child.text or "").strip() if child is not None and child.text else ""


def _date(value):
    # B6：published_at 只出 UTC ISO。不可解析的日期写 null，不再原样透传 ——
    # 调用方（排序 / 水位）按时间戳比较，非 ISO 字符串混进来就是错序。
    return normalize_datetime(value, "auto")


def _entry_values(entry, atom):
    title = _text(entry, "title")
    author = _text(_child(entry, "author"), "name") if _child(entry, "author") is not None else ""
    if not author:
        author = _text(entry, "author")
    if not author:
        author = _text(entry, "creator")
    date = _text(entry, "updated" if atom else "pubDate") or _text(entry, "published")
    link = ""
    link_node = _child(entry, "link")
    if link_node is not None:
        link = (link_node.get("href") or link_node.text or "").strip()
    return title, link, author, _date(date)


def parse_feed(payload, feed_url, source_channel, query):
    try:
        root = ET.fromstring(payload)
    except ET.ParseError as exc:
        raise FeedError(f"feed XML parse failed: {exc}") from exc
    root_name = _tag(root)
    if root_name == "rss":
        container = _child(root, "channel")
        if container is None:
            container = root
        entries = [child for child in list(container) if _tag(child) == "item"]
        atom = False
    elif root_name == "feed":
        entries = [child for child in list(root) if _tag(child) == "entry"]
        atom = True
    else:
        raise FeedError(f"unsupported feed root: {root_name}")
    if not entries:
        raise FeedError("feed contained no entries", "EMPTY_RESULT")
    candidates = []
    dropped = {}
    discovered_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    for entry in entries:
        title, url, author, published_at = _entry_values(entry, atom)
        if source_channel == "google_news_rss":
            author = _text(entry, "source") or author
        if not title or not url:
            dropped["missing_field"] = dropped.get("missing_field", 0) + 1
            continue
        candidates.append(Candidate(
            platform="rss", title=title, url=url, canonical_url="",
            author=author, published_at=published_at, metrics=None, fetchability=platform_fetchability("rss"),
            source_channel=source_channel, discovered_at=discovered_at, query=query,
        ))
    if not candidates:
        return [], {**dropped, "missing_field": dropped.get("missing_field", 0)}
    kept, quality_dropped = filter_candidates(candidates)
    for key, count in quality_dropped.items():
        dropped[key] = dropped.get(key, 0) + count
    return kept, dropped


def _fetch(feed_url, timeout=15):
    request = urllib.request.Request(feed_url, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    note_http_request(request.full_url)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.read()


def discover_rss(feed_url, limit=5, *, health=None, watch=False, source_id=None, watermark_store=None):
    require_query_and_limit(feed_url, limit, required="feed is required")
    def fetch_and_parse(params):
        return parse_feed(_fetch(feed_url), feed_url, "rss_http", feed_url)

    outcome = run_chain("fetch_feed", {"rss_http": fetch_and_parse}, health=health)
    candidates, dropped = outcome.value
    candidates = watch_tail(watermark_store, source_id, candidates, limit, watch=watch)
    return candidates, dropped, outcome.used_channel