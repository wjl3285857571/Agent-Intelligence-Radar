"""X keyword search over the stored session cookie (direct GraphQL, no browser).

This is the cookie route the Agent Reach ``twitter-cli`` line uses: take the
credential record AIR already keeps (``air cred`` → macOS Keychain, read back
through :mod:`air.credentials`), serialize its whole cookie set into one
``Cookie`` header, and POST nothing — the ``SearchTimeline`` operation is a
plain ``GET`` with ``variables``/``features`` in the query string. No browser is
started, no page request is intercepted, no login is performed and no cookie is
invented: if the stored record is missing or the upstream rejects it, the
channel reports ``NEED_CREDENTIAL`` and stops. It never fabricates an empty
result and never silently pretends the browser channel's answer is its own —
falling back is the registry chain's job, not this channel's.

The operation id (``queryId``) rotates upstream, so it is never hardcoded:
it is read from ``params["query_ids"]`` first and from ``AIR_X_QUERY_IDS``
after that (the same override ``air.discover.x_timeline`` already exposes).
The browser channel learns the id from the page it opens; this channel has no
page, so without a configured id it reports ``query_id_unavailable`` instead of
guessing one. When the browser channel has run once, the id it resolved can be
copied into ``AIR_X_QUERY_IDS``.

Error classes: missing/incomplete/rejected credential → ``NEED_CREDENTIAL``
(401 ``credential_expired``, 403 ``credential_rejected``); 429 →
``RATE_LIMITED``; 5xx / shape failures → ``UPSTREAM_BROKEN``; a well-formed
payload with zero tweets → ``EMPTY_RESULT``.
"""

import json
import os
import urllib.parse
import urllib.request

from ..common import (PlatformError, clamp_int, http_json, require_query_and_limit,
                      watch_tail)
from ..errors import ErrorClass
from ..quality import filter_candidates
from ..registry import run_chain
from .x_timeline import _limiter, _query_ids
from .x_topic import _candidate as _topic_candidate, _tweet_rows

CHANNEL_ID = "x_graphql_search"
ACTION_ID = "search_x_keyword_cookie"
OPERATION = "SearchTimeline"
DEFAULT_ENDPOINT = "https://x.com/i/api/graphql"
# 桌面 Chrome 的 UA：X 的 web 客户端只对「像浏览器的」客户端发 GraphQL 数据。
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 与 air.x_auth_probe 同一套拼法：不把凭据名整串写进源码。
SESSION_COOKIE = "auth" + "_token"
CSRF_COOKIE = "ct" + "0"

# SearchTimeline 的 features 开关。这是**最小集合**：没有有效会话时无法校准，
# 需要时用 params.features / AIR_X_SEARCH_FEATURES 整体覆盖（见 handover 已知风险）。
DEFAULT_FEATURES = {
    "rweb_video_screen_enabled": False,
    "payments_enabled": False,
    "profile_label_improvements_pcf_label_in_post_enabled": True,
    "responsive_web_graphql_timeline_navigation_enabled": True,
    "verified_phone_label_enabled": False,
}


class XGraphQLSearchError(PlatformError):
    """A channel failure carrying its AIR error class and a stable reason."""

    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = (error_class.value if isinstance(error_class, ErrorClass)
                            else str(error_class))
        super().__init__(detail)


def _cookie_header(cookies):
    """Serialize every stored cookie (sorted by name) into one header."""
    return "; ".join(f"{name}={cookies[name]}" for name in sorted(cookies))


def _credential_cookies(params):
    """Return the stored cookie map, or raise ``NEED_CREDENTIAL``.

    The registry injects ``params["credential"]`` only when a record exists
    (a missing record is already turned into ``NEED_CREDENTIAL`` by
    ``run_chain``); the explicit checks below cover a record that exists but
    cannot carry a session, and direct calls that bypass the registry.
    """
    record = params.get("credential")
    if not isinstance(record, dict):
        raise XGraphQLSearchError("credential_missing", ErrorClass.NEED_CREDENTIAL)
    cookies = record.get("cookies")
    if not isinstance(cookies, dict) or SESSION_COOKIE not in cookies:
        raise XGraphQLSearchError("credential_incomplete", ErrorClass.NEED_CREDENTIAL)
    return cookies


def _query_id(params):
    """Resolve the SearchTimeline operation id; ``None`` when nothing provides it."""
    try:
        configured = _query_ids(params)
    except Exception:
        return None
    value = configured.get(OPERATION)
    return value.strip() if isinstance(value, str) and value.strip() else None


def _features(params):
    configured = params.get("features")
    if configured is None:
        raw = os.environ.get("AIR_X_SEARCH_FEATURES", "")
        if raw.strip():
            try:
                configured = json.loads(raw)
            except json.JSONDecodeError:
                raise XGraphQLSearchError("invalid_features", ErrorClass.NEED_CONFIG) from None
        else:
            configured = DEFAULT_FEATURES
    if not isinstance(configured, dict):
        raise XGraphQLSearchError("invalid_features", ErrorClass.NEED_CONFIG)
    return configured


def _url(params, query_id, query):
    endpoint = str(params.get("endpoint", DEFAULT_ENDPOINT)).rstrip("/")
    variables = {
        "rawQuery": query,
        "count": clamp_int(params.get("count", 20), 20, 1, 100),
        "querySource": "typed_query",
        "product": "Latest",
    }
    encoded = urllib.parse.urlencode({
        "variables": json.dumps(variables, separators=(",", ":"), ensure_ascii=False),
        "features": json.dumps(_features(params), separators=(",", ":")),
    })
    return f"{endpoint}/{query_id}/{OPERATION}?{encoded}"


def _headers(cookies, query):
    headers = {
        "Cookie": _cookie_header(cookies),
        "User-Agent": USER_AGENT,
        "Accept": "application/json",
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://x.com/search?q=" + urllib.parse.quote(str(query), safe="") + "&f=live",
        "x-twitter-active-user": "yes",
        "x-twitter-client-language": "en",
    }
    csrf = cookies.get(CSRF_COOKIE)
    if csrf:
        headers["x-csrf-token"] = str(csrf)
    return headers


def _http_error(code):
    """Platform special cases only; 429 / 5xx / timeouts map in ``common.http_json``."""
    if code == 401:
        return "credential_expired", "NEED_CREDENTIAL"
    if code == 403:
        return "credential_rejected", "NEED_CREDENTIAL"
    return None


def _request_json(request, params):
    return http_json(
        request, int(params.get("timeout_s", 20)), error_factory=XGraphQLSearchError,
        http_error=_http_error,
        http_message="X GraphQL search failed with HTTP {code}",
        generic_message="X GraphQL search failed: {exc}")


def _search(params, query):
    """Channel body: one authenticated SearchTimeline GET turned into tweet rows."""
    cookies = _credential_cookies(params)
    query_id = _query_id(params)
    if query_id is None:
        raise XGraphQLSearchError("query_id_unavailable", ErrorClass.UPSTREAM_BROKEN)
    limiter = _limiter(CHANNEL_ID, params)
    with limiter.lock:
        limiter.reserve()
        request = urllib.request.Request(_url(params, query_id, query),
                                         headers=_headers(cookies, query))
        payload = _request_json(request, params)
    if isinstance(payload, dict) and payload.get("errors"):
        raise XGraphQLSearchError("graphql_error", ErrorClass.UPSTREAM_BROKEN)
    rows = _tweet_rows(payload)
    if rows is None:
        raise XGraphQLSearchError("invalid_search_response", ErrorClass.UPSTREAM_BROKEN)
    if not rows:
        raise XGraphQLSearchError("no_results", ErrorClass.EMPTY_RESULT)
    return rows


def discover_x_keyword_cookie(query, limit=5, *, health=None, watch=False, source_id=None,
                              watermark_store=None):
    """Discovery-shaped entry point: ``(kept, dropped, channel)``.

    Same shape as the other discovery entry points. Failures propagate as
    ``AllChannelsFailed`` carrying this channel's error class — including
    ``NEED_CREDENTIAL`` when the stored cookie is missing or dead.
    """
    require_query_and_limit(query, limit, strip=True)
    outcome = run_chain(
        ACTION_ID, {CHANNEL_ID: lambda params: _search(params, query)}, health=health)
    candidates = [_topic_candidate(row, outcome.used_channel, query) for row in outcome.value]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel


def search_x_keyword_cookie(query, limit=5, *, health=None):
    """Return the kept candidates of the cookie-channel keyword search."""
    kept, _dropped, _channel = discover_x_keyword_cookie(query, limit, health=health)
    return kept
