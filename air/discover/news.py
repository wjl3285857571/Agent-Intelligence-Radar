"""Keyless news discovery. A search hit is a pointer, never an article body."""

import ipaddress
import json
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, http_json, normalize_datetime, require_query_and_limit
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import filter_candidates
from ..registry import run_chain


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


def search_news(query, limit=5, *, source="gdelt", health=None):
    require_query_and_limit(query, limit, strip=True)
    if source != "gdelt":
        raise ValueError("unsupported news source")
    outcome = run_chain("search_news", {
        "gdelt_doc": lambda params: gdelt(query.strip(), limit, params),
    }, health=health)
    rows, dropped = outcome.value
    return rows, dropped, outcome.used_channel
