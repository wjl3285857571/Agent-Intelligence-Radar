"""GitHub official REST search discovery (anonymous, no token)."""

import json
import re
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
GITHUB_ISSUES_CHANNEL = "github_rest_issues"

_REPO_NAME = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_ISSUE_REF = re.compile(r"^https?://github\.com/([^/]+)/([^/]+)/issues/(\d+)$")
_BOT_LOGINS = {"github-actions", "dependabot", "stale", "codecov", "renovate", "web-flow"}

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


# ---------------------------------------------------------------------------
# Issue search / reading (anonymous REST, no token)
# ---------------------------------------------------------------------------

def _is_bot(login, user_type=""):
    """Best-effort bot/maintenance account check used by evidence filtering."""
    name = str(login or "").lower()
    if str(user_type or "").lower() == "bot":
        return True
    base = name[:-5] if name.endswith("[bot]") else name
    return base in _BOT_LOGINS or name.endswith("[bot]")


def _repo_from_issue_url(url):
    match = _ISSUE_REF.match(str(url or ""))
    if not match:
        return "", None
    return f"{match.group(1)}/{match.group(2)}", int(match.group(3))


def _issue_candidate(row, query, *, include_body=True):
    url = str(row.get("html_url") or "")
    repo = ""
    repository = row.get("repository") if isinstance(row.get("repository"), dict) else {}
    if repository.get("full_name"):
        repo = str(repository["full_name"])
    if not repo:
        repo, _ = _repo_from_issue_url(url)
    number = row.get("number")
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    body = str(row.get("body") or "")
    labels = []
    for label in row.get("labels") or []:
        if isinstance(label, dict) and label.get("name"):
            labels.append(str(label["name"]))
        elif isinstance(label, str):
            labels.append(label)
    metrics = {
        "repo": repo or None,
        "number": number,
        "created_at": normalize_datetime(row.get("created_at"), "iso"),
        "updated_at": normalize_datetime(row.get("updated_at"), "iso"),
        "comments": row.get("comments"),
        "state": str(row.get("state") or ""),
        "labels": labels,
        "author_type": str(user.get("type") or ""),
        "is_pr": "pull_request" in row,
        "body_excerpt": body[:500],
    }
    if include_body:
        metrics["body"] = body
    title = str(row.get("title") or "").strip()
    if not title and repo and number is not None:
        title = f"{repo}#{number}"
    return Candidate(
        platform="github",
        title=title,
        url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=str(user.get("login") or ""),
        published_at=metrics["created_at"],
        metrics=metrics,
        fetchability=platform_fetchability("github"),
        source_channel=GITHUB_ISSUES_CHANNEL,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search_issues(params, query):
    _limiter_for(params).reserve()
    api_base = params.get("api_base", DEFAULT_API_BASE).rstrip("/")
    query_params = urllib.parse.urlencode({
        "q": query,
        "per_page": int(params.get("page_size", 10)),
        "sort": params.get("sort", "updated"),
        "order": params.get("order", "desc"),
    })
    request = urllib.request.Request(
        f"{api_base}/search/issues?{query_params}", headers=_headers())
    payload = _request_json(request)
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        raise GitHubError("GitHub issue search response has no items list", "EMPTY_RESULT")
    return items


def search_github_issues(query, limit=10, *, include_body=True, health=None):
    """Search GitHub Issues only (PRs excluded locally as well).

    Returns candidates whose ``metrics`` carry repo, number, created_at,
    updated_at, comment count and (optionally) the issue body.  The historical
    repository search :func:`search_github` is untouched.
    """
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain("search_github_issues", {
        GITHUB_ISSUES_CHANNEL: lambda params: _search_issues(params, query),
    }, health=health)
    rows = outcome.value
    candidates = []
    pr_excluded = 0
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        if row.get("pull_request") is not None:
            pr_excluded += 1
            continue
        if not row.get("html_url") or row.get("number") is None:
            continue
        candidates.append(_issue_candidate(row, query, include_body=include_body))
    kept, dropped = filter_candidates(candidates)
    if pr_excluded:
        dropped["pull_request_excluded"] = pr_excluded
    if not kept:
        raise GitHubError(f"No valid GitHub issue results for {query}", "EMPTY_RESULT")
    return kept[:limit], dropped, outcome.used_channel


def _require_repo(full_name):
    value = str(full_name or "").strip()
    if not _REPO_NAME.match(value):
        raise GitHubError(f"invalid GitHub repository name: {value!r}", "INPUT_ERROR")
    return value


def _require_issue_number(number):
    if isinstance(number, bool):
        raise GitHubError("invalid GitHub issue number", "INPUT_ERROR")
    try:
        value = int(number)
    except (TypeError, ValueError):
        raise GitHubError("invalid GitHub issue number", "INPUT_ERROR") from None
    if value <= 0:
        raise GitHubError("invalid GitHub issue number", "INPUT_ERROR")
    return value


def _api_base():
    return DEFAULT_API_BASE.rstrip("/")


def get_github_repo(full_name):
    """Resolve repository identity through the anonymous REST API."""
    repo = _require_repo(full_name)
    request = urllib.request.Request(f"{_api_base()}/repos/{repo}", headers=_headers())
    row = _request_json(request)
    if not isinstance(row, dict):
        raise GitHubError("GitHub repository response is not an object", "UPSTREAM_BROKEN")
    return {
        "requested": repo,
        "full_name": str(row.get("full_name") or repo),
        "html_url": str(row.get("html_url") or f"https://github.com/{repo}"),
        "has_issues": bool(row.get("has_issues")),
        "archived": bool(row.get("archived")),
        "open_issues_count": row.get("open_issues_count"),
        "description": str(row.get("description") or ""),
        "pushed_at": normalize_datetime(row.get("pushed_at"), "iso"),
        "default_branch": str(row.get("default_branch") or ""),
    }


def fetch_github_issue(full_name, number):
    """Read one GitHub issue body/metadata by repository + issue number."""
    repo = _require_repo(full_name)
    issue_number = _require_issue_number(number)
    request = urllib.request.Request(
        f"{_api_base()}/repos/{repo}/issues/{issue_number}", headers=_headers())
    row = _request_json(request)
    if not isinstance(row, dict):
        raise GitHubError("GitHub issue response is not an object", "UPSTREAM_BROKEN")
    if row.get("pull_request") is not None:
        raise GitHubError("GitHub item is a pull request, not an issue", "EMPTY_RESULT")
    user = row.get("user") if isinstance(row.get("user"), dict) else {}
    login = str(user.get("login") or "")
    labels = [str(label.get("name")) for label in row.get("labels") or []
              if isinstance(label, dict) and label.get("name")]
    body = str(row.get("body") or "")
    html_url = str(row.get("html_url") or f"https://github.com/{repo}/issues/{issue_number}")
    return {
        "repo": repo,
        "number": int(row.get("number") or issue_number),
        "title": str(row.get("title") or "").strip(),
        "body": body,
        "author": login,
        "author_type": str(user.get("type") or ""),
        "is_bot": _is_bot(login, user.get("type") or ""),
        "created_at": normalize_datetime(row.get("created_at"), "iso"),
        "updated_at": normalize_datetime(row.get("updated_at"), "iso"),
        "state": str(row.get("state") or ""),
        "comments_total": row.get("comments"),
        "labels": labels,
        "html_url": html_url,
        "body_chars": len(body),
    }


def fetch_github_issue_comments(full_name, number, *, since=None, per_page=20, page=1):
    """Read issue comments (oldest page order as returned by GitHub).

    ``since`` only narrows server-side by last update; callers must filter by
    each comment's actual ``created_at`` after this returns.
    """
    repo = _require_repo(full_name)
    issue_number = _require_issue_number(number)
    per_page = max(1, min(int(per_page), 100))
    page = max(1, int(page))
    params = {"per_page": str(per_page), "page": str(page)}
    if since:
        params["since"] = str(since)
    request = urllib.request.Request(
        f"{_api_base()}/repos/{repo}/issues/{issue_number}/comments?{urllib.parse.urlencode(params)}",
        headers=_headers())
    payload = _request_json(request)
    if not isinstance(payload, list):
        raise GitHubError("GitHub issue comments response is not a list", "UPSTREAM_BROKEN")
    rows = []
    for item in payload:
        if not isinstance(item, dict):
            continue
        user = item.get("user") if isinstance(item.get("user"), dict) else {}
        login = str(user.get("login") or "")
        body = str(item.get("body") or "")
        comment_id = str(item.get("id") or item.get("node_id") or "")
        html_url = str(item.get("html_url") or "")
        if not html_url and comment_id:
            html_url = f"https://github.com/{repo}/issues/{issue_number}#issuecomment-{comment_id}"
        rows.append({
            "id": comment_id,
            "author": login,
            "author_type": str(user.get("type") or ""),
            "is_bot": _is_bot(login, user.get("type") or ""),
            "body": body,
            "created_at": normalize_datetime(item.get("created_at"), "iso"),
            "updated_at": normalize_datetime(item.get("updated_at"), "iso"),
            "html_url": html_url,
        })
    return rows


def parse_github_issue_url(url):
    """Return ``(repo, number)`` for a github.com issue URL, else ``None``."""
    match = _ISSUE_REF.match(str(url or "").split("?", 1)[0].rstrip("/"))
    if not match:
        return None
    return f"{match.group(1)}/{match.group(2)}", int(match.group(3))
