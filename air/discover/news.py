"""Keyless news discovery. A search hit is a pointer, never an article body."""

import ipaddress
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, http_json, normalize_datetime, require_query_and_limit
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import filter_candidates
from ..registry import run_chain
from .rss import parse_feed

NEWS_SOURCES = ("news", "gdelt", "google_news")
_HAN = re.compile(r"[\u3400-\u9fff]")


class NewsError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def _public_link(value):
    if not isinstance(value, str):
        return False
    try:
        parsed = urllib.parse.urlsplit(value)
        host = (parsed.hostname or "").rstrip(".")
        if (parsed.scheme not in ("https", "http") or parsed.username is not None or
                parsed.port not in (None, 80, 443) or not host or "\\" in value or
                any(c.isspace() for c in value)):
            return False
    except ValueError:
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        return ("." in host and host.rsplit(".", 1)[-1].isalpha()
                and not host.endswith((".localhost", ".local", ".internal")))


def _get(endpoint, params, timeout):
    query = urllib.parse.urlencode(params, quote_via=urllib.parse.quote)
    request = urllib.request.Request(f"{endpoint}?{query}", headers={"User-Agent": "AIR/1.0"})
    return http_json(request, timeout, error_factory=NewsError, decode="text",
                     http_error=lambda code: ("news HTTP 403", "PLATFORM_BLOCKED")
                     if code == 403 else None, generic_message="news request failed")


def gdelt(query, limit, params):
    fields = {"query": query, "mode": "artlist", "format": "json", "maxrecords": min(limit, 250)}
    if params.get("days"):
        fields["timespan"] = f"{int(params['days'])}d"
    raw = _get("https://api.gdeltproject.org/api/v2/doc/doc", fields, params.get("timeout_s", 20))
    try:
        data = json.loads(raw)
    except ValueError:
        message = raw[:300].lower()
        if "limit requests" in message or "too many requests" in message:
            raise NewsError("GDELT request limit", "RATE_LIMITED") from None
        if "query" in message and any(x in message for x in ("short", "invalid", "too long")):
            raise NewsError("GDELT rejected the search terms", "INPUT_ERROR") from None
        raise NewsError("GDELT returned invalid JSON") from None
    if not isinstance(data, dict) or not isinstance(data.get("articles"), list):
        raise NewsError("GDELT response lacks articles")
    if not data["articles"]:
        raise NewsError("GDELT search returned no articles", "EMPTY_RESULT")

    now = datetime.now(timezone.utc).isoformat()
    candidates = []
    for row in data["articles"]:
        if not isinstance(row, dict) or not _public_link(row.get("url")):
            continue
        if not isinstance(row.get("title"), str) or not row["title"].strip():
            continue
        candidates.append(Candidate(
            platform="gdelt", title=row["title"].strip(), url=row["url"], canonical_url="",
            author=str(row.get("domain") or ""), published_at=None,
            metrics={"seen_at": normalize_datetime(row.get("seendate"), "iso"),
                     "language": row.get("language"), "country": row.get("sourcecountry"),
                     "index_only": True},
            fetchability=platform_fetchability("gdelt"), source_channel="gdelt_doc",
            discovered_at=now, query=query))
    if not candidates:
        raise NewsError("GDELT returned no usable article records")
    kept, dropped = filter_candidates(candidates)
    invalid = len(data["articles"]) - len(candidates)
    if invalid:
        dropped["invalid_article"] = invalid
    return kept[:limit], dropped


def google_news(query, limit, params):
    chinese = bool(_HAN.search(query))
    locale = ({"hl": "zh-CN", "gl": "CN", "ceid": "CN:zh-Hans"} if chinese else
              {"hl": "en-US", "gl": "US", "ceid": "US:en"})
    endpoint = "https://news.google.com/rss/search"
    term = f"{query} when:{int(params['days'])}d" if params.get("days") else query
    raw = _get(endpoint, {"q": term, **locale}, params.get("timeout_s", 15))
    if "<!DOCTYPE" in raw.upper() or "<!ENTITY" in raw.upper():
        raise NewsError("unexpected XML declaration in Google News")
    rows, dropped = parse_feed(raw, endpoint, "google_news_rss", query)
    kept = []
    for row in rows:
        if not _public_link(row.url):
            dropped["bad_url"] = dropped.get("bad_url", 0) + 1
            continue
        row.platform = "google_news"
        row.metrics = {"index_only": True}
        row.fetchability = platform_fetchability("google_news")
        if urllib.parse.urlsplit(row.url).hostname == "news.google.com":
            row.metrics.update(excerpt_only=True, note="Google News 中转链接，仅保留标题与来源")
            row.fetchability = "unfetchable"
        kept.append(row)
    if not kept:
        raise NewsError("Google News returned no usable links")
    return kept[:limit], dropped


def search_news(query, limit=5, *, source="news", health=None, diagnostics=None, days=None):
    """Use one ordered registry chain, optionally pinning a single provider."""
    require_query_and_limit(query, limit, strip=True)
    if source not in NEWS_SOURCES:
        raise ValueError("unsupported news source")
    if days is not None and (type(days) is not int or days < 1):
        raise ValueError("days must be a positive integer")
    window = {"days": days} if days else {}
    pinned = {"gdelt": ["gdelt_doc"], "google_news": ["google_news_rss"]}
    preferred = "google_news_rss" if _HAN.search(query) else "gdelt_doc"
    outcome = run_chain("search_news", {
        "gdelt_doc": lambda params: gdelt(query.strip(), limit, {**params, **window}),
        "google_news_rss": lambda params: google_news(query.strip(), limit, {**params, **window}),
    }, health=health, channel_ids=pinned.get(source), preferred_channel=preferred)
    if diagnostics is not None:
        failures = [{"channel": a.channel_id,
                     "error_class": "cooling" if a.skipped else a.error_class.value}
                    for a in outcome.attempts if not a.ok and a.channel_id == preferred]
        if failures:
            diagnostics["fallback"] = failures
    rows, dropped = outcome.value
    return rows, dropped, outcome.used_channel
