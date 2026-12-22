"""Bilibili public search discovery with a visitor cookie."""

import html
import json
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import (PlatformError, RateLimiter, http_json, normalize_datetime,
                      note_http_request, require_query_and_limit)
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


SPI_PATH = "/x/frontend/finger/spi"
DEFAULT_API_BASE = "https://api.bilibili.com"
DEFAULT_SEARCH_PATH = "/x/web-interface/search/type"
USER_AGENT = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 AIR/1.0"

_visitor_cache = None
_visitor_lock = threading.Lock()
_limiter_lock = threading.Lock()
_limiter = None


class BilibiliError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


class _RateLimiter(RateLimiter):
    """Module binding of the shared limiter: clock/sleep resolve through this
    module's ``_clock``/``_sleep`` so monkeypatched injection points keep
    working even for cached instances."""

    def __init__(self, min_interval_ms=1000, max_per_minute=20):
        super().__init__(min_interval_ms, max_per_minute,
                         clock=lambda: _clock(), sleep=lambda s: _sleep(s),
                         on_limit=lambda: BilibiliError("Bilibili search rate limit exceeded", "RATE_LIMITED"))


def _visitor_cookie(api_base=DEFAULT_API_BASE, ttl_seconds=1800):
    global _visitor_cache
    now = _clock()
    with _visitor_lock:
        if _visitor_cache and now < _visitor_cache[0]:
            return _visitor_cache[1]
        request = urllib.request.Request(
            urllib.parse.urljoin(api_base, SPI_PATH),
            headers={"User-Agent": USER_AGENT, "Referer": "https://www.bilibili.com/"},
        )
        try:
            note_http_request(request.full_url)
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = json.loads(response.read())
        except Exception as exc:
            raise BilibiliError(f"visitor cookie request failed: {exc}") from exc
        data = payload.get("data") if isinstance(payload, dict) else None
        b3 = data.get("b_3") if isinstance(data, dict) else None
        b4 = data.get("b_4") if isinstance(data, dict) else None
        if not b3 or not b4:
            raise BilibiliError("visitor cookie response missing b_3 or b_4")
        cookie = f"buvid3={b3}; buvid4={b4}"
        _visitor_cache = (now + ttl_seconds, cookie)
        return cookie


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 1000))
    maximum = int(params.get("max_per_minute", 20))
    with _limiter_lock:
        if (_limiter is None or _limiter.min_interval != minimum / 1000
                or _limiter.max_per_minute != maximum):
            _limiter = _RateLimiter(minimum, maximum)
        return _limiter


def _http_error(code):
    """Platform special case only: bilibili answers 412 for its own WAF.

    429 / 5xx / timeouts are mapped once in ``common.http_json`` (E1) — do not
    repeat them here.
    """
    if code == 412:
        return "Bilibili blocked the request (HTTP 412)", "PLATFORM_BLOCKED"
    return None


def _request_json(request, timeout=15):
    return http_json(request, timeout, error_factory=BilibiliError,
                     http_error=_http_error,
                     http_message="Bilibili request failed with HTTP {code}",
                     generic_message="Bilibili request failed: {exc}")


def _tokens(query):
    """Bag of tokens for relevance matching: whole latin/digit words (len>=2)
    plus 2-grams over each contiguous CJK run, so a long Chinese query no
    longer requires the title to contain the sentence verbatim."""
    tokens = []
    for token in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+", query):
        if token[0].isascii():
            if len(token) >= 2:
                tokens.append(token.lower())
        else:
            tokens.extend(token[i:i + 2].lower() for i in range(len(token) - 1))
    return tokens


# Acceptance: at least half of the query bag hits the row text, and at least
# 4 distinct tokens hit (capped at the bag size, so short queries still
# require all of them, matching the pre-2-gram behaviour). The floor is 4,
# not 2: live probing showed Bilibili's fuzzy search returns garbage rows for
# noise queries, and 2-3 generic CJK 2-gram coincidences (存在/在的/的词) do
# occur in ordinary text, while 4 hits means the row shares a ~5-char stretch
# of the query or several distinct query words.
_RELEVANT_MIN_HITS = 4


def _normalized_text(row):
    values = [row.get(key, "") for key in ("title", "tag", "author", "description")]
    text = " ".join(str(value) for value in values)
    return html.unescape(re.sub(r"<[^>]*>", "", text)).lower()


def _hits(tokens, text):
    return sum(1 for token in tokens if token in text)


def filter_relevant_rows(query, rows):
    tokens = _tokens(query)
    if not tokens:
        return list(rows)
    required = min(len(tokens), _RELEVANT_MIN_HITS)
    scored = []
    for row in rows:
        hits = _hits(tokens, _normalized_text(row))
        if hits >= required and 2 * hits >= len(tokens):
            scored.append((-hits, row))
    scored.sort(key=lambda item: item[0])
    return [row for _, row in scored]


def _published_at(value):
    return normalize_datetime(value, "epoch")


def _candidate(row, query):
    bvid = str(row.get("bvid") or "")
    url = f"https://www.bilibili.com/video/{bvid}"
    return Candidate(
        platform="bilibili", title=html.unescape(re.sub(r"<[^>]*>", "", str(row.get("title") or ""))),
        url=url, canonical_url=canonicalize_url(url), author=str(row.get("author") or ""),
        published_at=_published_at(row.get("pubdate")), metrics={"play": row.get("play")},
        fetchability=platform_fetchability("bilibili"),
        source_channel="bilibili_search",
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), query=query,
    )


def _search(params, query):
    _limiter_for(params).reserve()
    api_base = params.get("api_base", DEFAULT_API_BASE).rstrip("/")
    cookie = _visitor_cookie(api_base, int(params.get("cookie_ttl_seconds", 1800)))
    query_params = urllib.parse.urlencode({
        "search_type": "video", "keyword": query, "page": 1, "pagesize": 20,
    })
    request = urllib.request.Request(
        f"{api_base}{params.get('search_path', DEFAULT_SEARCH_PATH)}?{query_params}",
        headers={"User-Agent": USER_AGENT, "Referer": "https://search.bilibili.com/", "Cookie": cookie},
    )
    payload = _request_json(request)
    if not isinstance(payload, dict) or payload.get("code") not in (0, None):
        raise BilibiliError("Bilibili search returned an error")
    data = payload.get("data") or {}
    rows = data.get("result") if isinstance(data, dict) else None
    if not isinstance(rows, list):
        raise BilibiliError("Bilibili search response has no result list")
    return rows[:20]


def search_bilibili(query, limit=5, *, health=None):
    require_query_and_limit(query, limit)
    from .keenable import (CHANNEL_ID as KEENABLE_CHANNEL_ID, keenable_enabled,
                           keenable_row_to_candidate, search_keenable)
    callables = {"bilibili_search": lambda params: _search(params, query)}
    channel_ids = ["bilibili_search"]
    if keenable_enabled():
        callables[KEENABLE_CHANNEL_ID] = lambda params: search_keenable("bilibili", query, params, limit=limit)
        channel_ids = None
    outcome = run_chain("search_bilibili", callables, health=health, channel_ids=channel_ids)
    if outcome.used_channel == KEENABLE_CHANNEL_ID:
        candidates = [keenable_row_to_candidate(row, "bilibili", query)
                      for row in outcome.value if isinstance(row, dict)]
    else:
        relevant = filter_relevant_rows(query, outcome.value)
        if not relevant:
            raise BilibiliError(f"No relevant Bilibili results for {query}", "EMPTY_RESULT")
        candidates = [_candidate(row, query) for row in relevant if row.get("bvid")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise BilibiliError(f"No valid Bilibili results for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel