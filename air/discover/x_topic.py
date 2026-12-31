"""X topic (keyword) search through the logged-in browser interception channel.

The configured session bridge opens the browser's own logged-in x.com tab on
the search page, lets the page issue its own ``SearchTimeline`` GraphQL
request, and reads that response back through CDP (``Network.enable`` before
navigation, then ``Network.responseReceived`` + ``Network.getResponseBody``).
Only the URL shape ``/i/api/graphql/<queryId>/SearchTimeline`` is read. No
request is modified or re-issued, no cookies are read, no response headers
are read, no login is performed and no challenge is solved.

The GraphQL operation id (``queryId``) rotates upstream, so it is never
hardcoded: it is resolved at runtime from the intercepted request URL, then
from the SPA bundle's operation table, and only as a last resort from the
``AIR_X_QUERY_IDS`` environment variable.

Rate limiting and the error-class taxonomy are shared with
``air.discover.x_timeline``; clock/sleep resolve through that module so tests
can inject fakes at a single point.
"""

import os
import re
import urllib.parse
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..browser.throttle import slot
from ..common import PlatformError, clamp_int, normalize_datetime, require_query_and_limit, watch_tail
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..fetch.browser import _command
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import run_chain
from . import x_timeline as _x_timeline
from .x_timeline import _limiter, _query_ids

CHANNEL_ID = "x_topic_ego"
ACTION_ID = "search_x_topic"
SEARCH_URL = "https://x.com/search"
OPERATION = "SearchTimeline"
_MAX_PAGES_CAP = 3
# One backoff before the single 429 retry. The bridge reports no response
# headers (a 429 reply may carry set-cookie), so the delay is fixed.
_RETRY_BACKOFF_S = 5.0

_GRAPHQL_PATH = re.compile(r"/i/api/graphql/([^/]+)/([A-Za-z0-9_]+)")
_PAIR_QUERY_ID_FIRST = re.compile(r'queryId:"([^"]+)",\s*operationName:"([^"]+)"')
_PAIR_OPERATION_FIRST = re.compile(r'operationName:"([^"]+)",\s*queryId:"([^"]+)"')


class XTopicError(PlatformError):
    """A channel failure carrying its AIR error class and a stable reason."""

    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def _dig(value, *keys):
    """Walk nested dicts, returning ``{}`` when any level is missing."""
    for key in keys:
        if not isinstance(value, dict):
            return {}
        value = value.get(key)
    return value if isinstance(value, dict) else {}


def _search_url(query):
    return SEARCH_URL + "?q=" + urllib.parse.quote(query, safe="") + "&f=live"


def _max_pages(params):
    """Clamp the channel's max_pages into the bridge's supported 1..3 range."""
    return clamp_int(params.get("max_pages", 1), 1, 1, _MAX_PAGES_CAP)


def _query_id_from_url(url):
    """Path A: the operation id the page itself used, from the request URL."""
    match = _GRAPHQL_PATH.search(url or "")
    return match.group(1) if match else None


def _query_id_from_bundle(pairs):
    """Path B: the operation id the SPA bundle advertises for the operation.

    ``pairs`` are the raw ``queryId:"...",operationName:"..."`` fragments the
    bridge scraped from the client-web bundles; either field order is
    accepted.
    """
    found = {}
    for text in pairs or []:
        for match in _PAIR_QUERY_ID_FIRST.finditer(text or ""):
            found.setdefault(match.group(2), match.group(1))
        for match in _PAIR_OPERATION_FIRST.finditer(text or ""):
            found.setdefault(match.group(1), match.group(2))
    return found.get(OPERATION)


def _query_id(payload, params):
    """Resolve the SearchTimeline operation id at runtime.

    Path A (intercepted request URL) first, then path B (SPA bundle table),
    then the ``AIR_X_QUERY_IDS`` manual fallback. Returns ``None`` when no
    source yields an id.
    """
    for page in payload.get("pages") or []:
        if not isinstance(page, dict):
            continue
        query_id = _query_id_from_url(page.get("url"))
        if query_id:
            return query_id
    query_id = _query_id_from_bundle(payload.get("bundle_pairs"))
    if query_id:
        return query_id
    try:
        configured = _query_ids(params)
    except Exception:
        return None
    value = configured.get(OPERATION)
    return value if isinstance(value, str) and value.strip() else None


def _instructions(body):
    """Return the instruction list of a SearchTimeline payload, or ``None``.

    ``None`` means the payload shape is not recognised at all (upstream
    changed it); an empty list is a well-formed payload without entries.
    """
    if not isinstance(body, dict):
        return None
    data = body.get("data")
    if not isinstance(data, dict):
        return None
    search = data.get("search_by_raw_query")
    if not isinstance(search, dict):
        return None
    for holder in (search.get("search_timeline"), search.get("result"), search):
        if not isinstance(holder, dict):
            continue
        timeline = holder.get("timeline")
        if isinstance(timeline, dict) and isinstance(timeline.get("instructions"), list):
            return timeline["instructions"]
        if isinstance(holder.get("instructions"), list):
            return holder["instructions"]
    return None


def _tweet_rows(body):
    """Extract the tweet rows of one SearchTimeline payload.

    Returns ``None`` when the payload shape is unrecognised (a parse
    failure), otherwise a list of tweet rows — possibly empty.
    """
    instructions = _instructions(body)
    if instructions is None:
        return None
    rows = []
    for instruction in instructions:
        if not isinstance(instruction, dict):
            continue
        entries = instruction.get("entries")
        if not isinstance(entries, list):
            entries = [instruction["entry"]] if isinstance(instruction.get("entry"), dict) else []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            item = _dig(entry, "content", "itemContent")
            result = _dig(item, "tweet_results", "result")
            tweet = result.get("tweet") if isinstance(result.get("tweet"), dict) else result
            if not isinstance(tweet, dict):
                continue
            tweet_id = str(tweet.get("rest_id") or "")
            if not tweet_id:
                continue
            legacy = _dig(tweet, "legacy")
            user = _dig(tweet, "core", "user_results", "result")
            handle = str(_dig(user, "core").get("screen_name")
                         or _dig(user, "legacy").get("screen_name") or "")
            media = _dig(legacy, "extended_entities").get("media")
            media = media if isinstance(media, list) else []
            note = _dig(tweet, "note_tweet", "note_tweet_results", "result")
            text = str(note.get("text") or legacy.get("full_text") or "")
            views = _dig(tweet, "views")
            view_count = views.get("count") if views.get("count") is not None else legacy.get("ext_views")
            rows.append({
                "id": tweet_id,
                "text": text,
                "handle": handle,
                "created_at": legacy.get("created_at"),
                "conversation_id": str(legacy.get("conversation_id_str") or tweet_id),
                "in_reply_to_status_id": str(legacy.get("in_reply_to_status_id_str") or ""),
                "in_reply_to_screen_name": str(legacy.get("in_reply_to_screen_name") or ""),
                "reply_count": legacy.get("reply_count"),
                "like_count": legacy.get("favorite_count"),
                "retweet_count": legacy.get("retweet_count"),
                "quote_count": legacy.get("quote_count"),
                "bookmark_count": legacy.get("bookmark_count"),
                "view_count": view_count,
                # A card image and a quoted tweet are media too, but they do
                # not appear in extended_entities.media.
                "has_media": bool(media) or bool(legacy.get("card")) or bool(tweet.get("quoted_status_result")),
                "media_count": len(media),
                "media_types": [str(item.get("type") or "") for item in media if isinstance(item, dict)],
            })
    return rows


def _candidate(row, source_channel, query):
    handle = str(row.get("handle") or row.get("author") or "").lstrip("@")
    url = str(row.get("url") or "").strip() or (
        f"https://x.com/{handle}/status/{row['id']}" if handle and row.get("id") else ""
    )
    if source_channel == "x_public_search":
        metrics = dict(row.get("metrics") or {})
        if row.get("id"):
            metrics.setdefault("tweet_id", row["id"])
        metrics["index_only"] = True
        metrics["freshness"] = "index"
        if row.get("engine"):
            metrics["engine"] = row["engine"]
        if row.get("article_preview_only"):
            metrics["article_preview_only"] = True
            metrics["preview_note"] = row.get("preview_note") or "X 长文仅预览，完整全文请走登录态 x_browser 通道"
        title = row.get("text") or ""
        if row.get("article_preview_only") and "[长文仅预览]" not in title:
            title = f"[长文仅预览] {title}".strip()
        published_at = row.get("published_at")
    else:
        metrics = {
            "tweet_id": row["id"],
            "has_media": row["has_media"],
            "media_count": row["media_count"],
        }
        # Conversation identity and engagement stay on the candidate so the
        # research layer can merge replies into threads and sample by
        # platform-local engagement without re-querying X.
        for key in ("conversation_id", "in_reply_to_status_id", "in_reply_to_screen_name",
                    "reply_count", "like_count", "retweet_count", "quote_count",
                    "bookmark_count", "view_count"):
            if row.get(key) not in (None, ""):
                metrics[key] = row[key]
        if row.get("in_reply_to_status_id"):
            metrics["is_reply"] = True
        if row["media_types"]:
            metrics["media_types"] = row["media_types"]
        title = row["text"]
        published_at = normalize_datetime(row["created_at"], "rfc2822")
    return Candidate(
        platform="x", title=title, url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=handle, published_at=published_at,
        metrics=metrics, fetchability=platform_fetchability("x"),
        source_channel=source_channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"), query=query,
        needs_browser=bool(row.get("article_preview_only")),
    )


def _run_bridge(params, query):
    """Run the session bridge once and return its decoded result."""
    command = _command(params)
    limiter = _limiter(CHANNEL_ID, params)
    url = _search_url(query)
    env = {**os.environ, "AIR_X_MAX_PAGES": str(_max_pages(params))}
    with slot("x"), limiter.lock:
        limiter.reserve()
        return run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser_timeout",
            error=lambda error_class, reason: XTopicError(error_class, reason),
            env=env,
        )


def _declared_error(payload):
    declared = payload.get("error_class")
    if not declared:
        return None
    try:
        return ErrorClass(declared)
    except ValueError:
        return ErrorClass.UPSTREAM_BROKEN


def _login_wall(payload):
    return bool(payload.get("login_wall") or payload.get("login_required"))


def _challenge(payload):
    return bool(payload.get("challenge") or payload.get("blocked"))


def _search(params, query):
    """Channel body: navigate, intercept, and turn the payloads into rows.

    Returns ``(rows, diagnostics)``: the diagnostics are what the caller needs
    to tell「只抓到第 1 页」from「翻页真的跟进了」— pages requested, pages that
    parsed as SearchTimeline payloads, and whether more than one page arrived
    (the page follows its own cursor when scrolling, so a second captured
    SearchTimeline response *is* the cursor follow).
    """
    result = _run_bridge(params, query)
    payload = result.payload
    declared = _declared_error(payload)
    if result.returncode or declared is not None:
        raise XTopicError(declared or ErrorClass.UPSTREAM_BROKEN,
                          payload.get("reason") or "browser_driver_error")
    if payload.get("rate_limited"):
        raise XTopicError(ErrorClass.RATE_LIMITED, "rate_limited")
    pages = payload.get("pages")
    if not isinstance(pages, list) or not pages:
        # 风控先于截断（E3 口径）：登录墙和风控页在产物上就是「一页都没拦到」，
        # 而且往往还带着 complete=true/truncated=true，先判截断就会把「被封」当成
        # 上游抖动，链再也不会因为被拦而回退。所以这两条判定排在 truncated 前面。
        # 已经拦到 body 的情况仍以 body 为准：wall/challenge 信号来自页面文本正则，
        # 推文正文里出现「sign in to x」「验证码」也会误触（见
        # test_captured_body_wins_over_a_spurious_wall_signal）。
        if _login_wall(payload):
            raise XTopicError(ErrorClass.NEED_CREDENTIAL, "login_required")
        if _challenge(payload):
            raise XTopicError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if payload.get("truncated") or not payload.get("complete", True):
        raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "truncated_text")
    if not isinstance(pages, list):
        raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "invalid_search_pages")
    if not pages:
        # A page load that produced no SearchTimeline response at all is
        # upstream breakage, not an empty result: report it as such so the
        # chain can fall back. 拦到了响应但解析出 0 条才走 EMPTY_RESULT。
        raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "no_search_response_captured")
    if not _query_id(payload, params):
        # Without the operation id the captured body cannot be attributed to
        # SearchTimeline, so it is not trusted at all.
        raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "query_id_unavailable")
    rows = []
    seen = set()
    unparsed = 0
    parsed_pages = 0
    for page in pages:
        if not isinstance(page, dict):
            continue
        body = page.get("body")
        if isinstance(body, dict) and body.get("errors"):
            raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "graphql_error")
        page_rows = _tweet_rows(body)
        if page_rows is None:
            unparsed += 1
            continue
        parsed_pages += 1
        for row in page_rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            rows.append(row)
    if not rows:
        if unparsed:
            # The response arrived but its shape is not the documented one:
            # that is a parse failure, not an empty result.
            raise XTopicError(ErrorClass.UPSTREAM_BROKEN, "invalid_search_response")
        raise XTopicError(ErrorClass.EMPTY_RESULT, "no_results")
    diagnostics = {
        "pages_requested": _max_pages(params),
        "pages_captured": parsed_pages,
        "responses_captured": len(pages),
        "cursor_followed": parsed_pages > 1,
        # 页面自己报「到底了」时，页数没跟满是正常现象，不是通道坏。
        "end_of_results": bool(payload.get("end_of_results")),
        "rows": len(rows),
    }
    return rows, diagnostics


def _channel(params, query, max_pages=None):
    """The registry channel: one 429 backoff retry around the bridge run.

    ``max_pages`` overrides the registry value for this call (clamped 1..3) so
    a caller can ask for one page (cheap) or three (deeper) without editing
    the registry.
    """
    if max_pages is not None:
        params = {**params, "max_pages": max_pages}
    try:
        return _search(params, query)
    except XTopicError as exc:
        if exc.error_class != ErrorClass.RATE_LIMITED.value:
            raise
        _x_timeline._sleep(_RETRY_BACKOFF_S)
        return _search(params, query)


def discover_x_topic(query, limit=5, *, health=None, watch=False, source_id=None,
                     watermark_store=None, max_pages=None, diagnostics=None):
    """Discovery-shaped entry point: return ``(kept, dropped, channel)``.

    Same shape as the other discovery entry points (``discover_youtube``,
    ``search_bilibili``, ...), so the pipeline's platform registry can call
    the topic-search channel the same way it calls them.  Failures propagate
    as ``AllChannelsFailed`` carrying the channel's error class.

    ``max_pages`` (1..3) overrides the registry value for this call. When a
    dict is passed as ``diagnostics`` it is filled with the pagination facts
    (pages requested/captured, whether the cursor follow produced a second
    page, row count) — the return tuple keeps its historical shape.
    """
    require_query_and_limit(query, limit, strip=True)
    from .x_public import (CHANNEL_SEARCH as PUBLIC_CHANNEL_ID,
                           public_search_enabled, search_x_public)

    callables = {CHANNEL_ID: lambda params: _channel(params, query, max_pages)}
    channel_ids = [CHANNEL_ID]
    if public_search_enabled():
        callables[PUBLIC_CHANNEL_ID] = lambda params: search_x_public(query, params, limit=limit)
        channel_ids = None

    outcome = run_chain(ACTION_ID, callables, health=health, channel_ids=channel_ids)
    rows, channel_diagnostics = outcome.value
    if diagnostics is not None:
        diagnostics.update(channel_diagnostics)
        diagnostics["channel"] = outcome.used_channel
        diagnostics["max_pages"] = _max_pages({"max_pages": max_pages}
                                              if max_pages is not None else {})
    candidates = [_candidate(row, outcome.used_channel, query) for row in rows]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel


def search_x_topic(query, limit=5, *, health=None, max_pages=None, diagnostics=None):
    """Discover X topic-search candidates for ``query``.

    Returns the list of kept candidates; each candidate carries the channel
    that produced it. Failures propagate as ``AllChannelsFailed`` carrying
    the channel's error class, with the reason in the attempt detail.
    """
    kept, _dropped, _channel = discover_x_topic(
        query, limit, health=health, max_pages=max_pages, diagnostics=diagnostics)
    return kept
