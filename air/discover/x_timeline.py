"""X account timeline discovery through the browser DOM bridge.

The keychain-cookie GraphQL direct-connect path (``x_graphql_timeline``) was
retired in 2026-12-02: the spike judged the stored cookie 401/403-expired
upstream, so the channel could only ever fail.  It is gone from the registry
action chain and its request path is gone from this module.

What stays here is shared with the other channels and must not be removed
with it: the keyed rate limiter (``_limiter`` and its ``_clock``/``_sleep``
injection points) and the GraphQL operation-id resolution (``_query_ids``),
both of which ``air.discover.x_topic`` imports from this module.

The credential layer (``air cred`` plus the macOS Keychain backend) is
untouched by that retirement: the stored record stays available for other
channels, and ``x_auth_probe`` still judges whether it is alive.
"""

import json
import os
import re
import subprocess
import threading
import time
import urllib.parse
from datetime import datetime, timezone

from ..common import PlatformError, RateLimiter, normalize_datetime, require_query_and_limit, watch_tail
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..browser.throttle import slot
from ..fetch.browser import _command
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain


class XTimelineError(PlatformError):
    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


class _RateLimiter(RateLimiter):
    """Module binding of the shared limiter: clock/sleep resolve through this
    module's ``_clock``/``_sleep`` so monkeypatched injection points keep
    working even for cached instances. The "wait" minute-cap policy is this
    channel's own semantics (block until the window's oldest request leaves
    it, instead of rejecting) and is preserved verbatim; reserve() runs under
    a caller-held lock, so auto_lock is off."""

    def __init__(self, min_interval_ms, max_per_minute):
        super().__init__(min_interval_ms, max_per_minute,
                         clock=lambda: _clock(), sleep=lambda s: _sleep(s),
                         per_minute_policy="wait", auto_lock=False)


_limiters = {}
_limiters_lock = threading.Lock()


def _clock():
    return time.monotonic()


def _sleep(seconds):
    time.sleep(seconds)


def _limiter(key, params):
    minimum = int(params.get("min_interval_ms", 3000))
    maximum = int(params.get("max_per_minute", 12))
    with _limiters_lock:
        limiter = _limiters.get(key)
        if limiter is None or limiter.min_interval != minimum / 1000 or limiter.max_per_minute != maximum:
            limiter = _limiters[key] = _RateLimiter(minimum, maximum)
        return limiter


def _query_ids(params):
    """Resolve the GraphQL operation ids from params or the environment.

    Shared with ``air.discover.x_topic`` (it is the manual last resort there
    too), so it survives the retirement of the direct-connect path.
    """
    configured = params.get("query_ids")
    if configured is None:
        raw = os.environ.get("AIR_X_QUERY_IDS", "{}")
        try:
            configured = json.loads(raw)
        except json.JSONDecodeError:
            raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "query_id_unavailable") from None
    if not isinstance(configured, dict):
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "query_id_unavailable")
    return configured


def _account(value):
    text = value.strip()
    if "://" in text:
        parsed = urllib.parse.urlsplit(text)
        if parsed.netloc.lower().split(":", 1)[0] not in {"x.com", "www.x.com", "twitter.com", "www.twitter.com"}:
            raise ValueError("X account URL must use x.com or twitter.com")
        text = parsed.path.strip("/").split("/", 1)[0]
    text = text.lstrip("@")
    if not re.fullmatch(r"[A-Za-z0-9_]{1,15}", text):
        raise ValueError("invalid X account")
    return text


def _published_at(value):
    return normalize_datetime(value, "rfc2822")


def _candidate(tweet, source_channel, query, account):
    legacy = tweet.get("legacy") or {}
    try:
        author = tweet["core"]["user_results"]["result"]["legacy"]
    except (KeyError, TypeError):
        author = {}
    screen_name = author.get("screen_name") or account
    tweet_id = str(tweet.get("rest_id") or legacy.get("id_str") or "")
    url = f"https://x.com/{screen_name}/status/{tweet_id}"
    metrics = {
        key: legacy[source] for key, source in
        (("likes", "favorite_count"), ("comments", "reply_count"), ("retweets", "retweet_count"))
        if isinstance(legacy.get(source), (int, float))
    }
    return Candidate(
        platform="x", title=str(legacy.get("full_text") or ""), url=url,
        canonical_url=canonicalize_url(url), author=str(author.get("name") or screen_name),
        published_at=_published_at(legacy.get("created_at")), metrics=metrics or None,
        fetchability=platform_fetchability("x"),
        source_channel=source_channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), query=query,
    )


def _browser(account, params):
    command = _command(params)
    limiter = _limiter("x_timeline_browser", params)
    with slot("x"), limiter.lock:
        limiter.reserve()
        try:
            completed = subprocess.run(
                command + [f"https://x.com/{account}"], capture_output=True, text=True,
                timeout=float(params.get("timeout_s", 60)), check=False,
            )
        except subprocess.TimeoutExpired:
            raise XTimelineError(ErrorClass.TIMEOUT, "browser_timeout") from None
        except (OSError, ValueError):
            raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "browser_driver_unavailable") from None
    output = completed.stdout.strip()
    if not output or len(output.splitlines()) != 1:
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json")
    try:
        payload = json.loads(output)
    except (json.JSONDecodeError, TypeError):
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json") from None
    if not isinstance(payload, dict):
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_json")
    if completed.returncode or payload.get("error_class"):
        declared = payload.get("error_class", ErrorClass.UPSTREAM_BROKEN.value)
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise XTimelineError(category, "browser_driver_error")
    if payload.get("login_required"):
        raise XTimelineError(ErrorClass.NEED_CREDENTIAL, "login_required")
    if payload.get("blocked"):
        # 风控页在产物上表现为「complete 但 0 条推文」，所以先判风控：
        # 落到截断/空结果上，链就再也不会因为被封而回退（E3）。
        raise XTimelineError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if payload.get("complete") is not True or payload.get("truncated"):
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "incomplete_browser_timeline")
    rows = payload.get("tweets")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise XTimelineError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_timeline")
    return rows


def discover_x_timeline(account, limit=5, *, health=None, watch=False, source_id=None,
                        watermark_store=None):
    require_query_and_limit(account, limit, required=None)
    account = _account(account)

    outcome = run_chain("search_x_timeline", {
        "x_timeline_browser": lambda params: _browser(account, params),
    }, health=health)
    candidates = [_candidate(row, outcome.used_channel, account, account) for row in outcome.value]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel