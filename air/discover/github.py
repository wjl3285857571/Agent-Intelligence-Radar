"""GitHub official REST search discovery (anonymous, no token)."""

import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, http_json, normalize_datetime, require_query_and_limit
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


DEFAULT_API_BASE = "https://api.github.com"
USER_AGENT = "AIR/1.0 (offline candidate discovery)"
ACCEPT = "application/vnd.github+json"

_limiter_lock = threading.Lock()
_limiter = None


class GitHubError(PlatformError):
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

    def __init__(self, min_interval_ms=6000, max_per_minute=10):
        super().__init__(min_interval_ms, max_per_minute,
                         clock=lambda: _clock(), sleep=lambda s: _sleep(s),
                         on_limit=lambda: GitHubError("GitHub search rate limit exceeded", "RATE_LIMITED"))


def _limiter_for(params):
    global _limiter
    minimum = int(params.get("min_interval_ms", 6000))
    maximum = int(params.get("search_per_minute", 10))
    with _limiter_lock:
        if (_limiter is None or _limiter.min_interval != minimum / 1000
                or _limiter.max_per_minute != maximum):
            _limiter = _RateLimiter(minimum, maximum)
        return _limiter


def _headers():
    # Anonymous by contract: no Authorization, no Cookie, nothing else.
    return {"Accept": ACCEPT, "User-Agent": USER_AGENT}


def _http_error(code):
    """Platform special cases only: GitHub hides rate limiting behind 401/403.

    429 / 5xx / timeouts are mapped once in ``common.http_json`` (E1) — do not
    repeat them here.
    """
    if code in (401, 403):
        return f"GitHub refused the request (HTTP {code}, rate limit or auth)", "RATE_LIMITED"
    if code == 404:
        return "GitHub resource not found (HTTP 404)", "EMPTY_RESULT"
    return None


def _request_json(request, timeout=15):
    return http_json(request, timeout, error_factory=GitHubError,
                     http_error=_http_error,
                     http_message="GitHub request failed with HTTP {code}",
                     generic_message="GitHub request failed: {exc}")


def _published_at(value):
    return normalize_datetime(value, "iso")


def _candidate(row, query):
    url = str(row.get("html_url") or "")
    owner = row.get("owner") if isinstance(row.get("owner"), dict) else {}
    return Candidate(
        platform="github", title=str(row.get("full_name") or ""),
        url=url, canonical_url=canonicalize_url(url),
        author=str(owner.get("login") or ""),
        published_at=_published_at(row.get("pushed_at")),
        metrics={"stars": row.get("stargazers_count"), "forks": row.get("forks_count"),
                 "open_issues": row.get("open_issues_count")},
        fetchability=platform_fetchability("github"),
        source_channel="github_rest",
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), query=query,
    )


def _search(params, query):
    _limiter_for(params).reserve()
    api_base = params.get("api_base", DEFAULT_API_BASE).rstrip("/")
    query_params = urllib.parse.urlencode({
        "q": query, "per_page": int(params.get("page_size", 10)),
    })
    request = urllib.request.Request(
        f"{api_base}/search/repositories?{query_params}", headers=_headers())
    payload = _request_json(request)
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise GitHubError("GitHub search response has no items list", "EMPTY_RESULT")
    return items


def search_github(query, limit=5, *, health=None):
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_github", {"github_rest": lambda params: _search(params, query)},
                        health=health)
    candidates = [_candidate(row, query) for row in outcome.value
                  if row.get("full_name") and row.get("html_url")]
    kept, dropped = filter_candidates(candidates)
    if not kept:
        raise GitHubError(f"No valid GitHub results for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel
