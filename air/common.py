"""Shared skeletons for AIR channel modules.

Pure extraction (task-B audit §2, patterns 3/4/6/7/8/9): each helper below is
a verbatim lift of a duplicated channel pattern; call sites import from here
instead of re-implementing. Behavior, error wording, and parameter defaults
must stay byte-identical — some messages are pinned by tests.
"""

import email.utils
import html
import json
import socket
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import urlparse


class PlatformError(RuntimeError):
    """Base class for exceptions carrying an ``error_class`` taxonomy tag."""


# ---------------------------------------------------------------------------
# 原始 HTTP 请求计数（B8）
#
# 只统计**本进程真实发出的 urllib 请求**：`http_json` 与各通道自己调
# `urllib.request.urlopen` 的地方都过这里（调用点显式 `note_http_request`）。
# 不计的部分如实标注：浏览器桥里页面自发的请求（在桥进程里）、
# yt-dlp / ffmpeg / ed 子进程内部的请求 —— 这些在 Python 侧看不见，不假装统计到了。

_HTTP_STATS_LOCK = threading.Lock()
_HTTP_STATS = {"total": 0, "by_host": {}}


def note_http_request(url):
    """记一次真实发出的 HTTP 请求（按 host 分组）。"""
    host = urlparse(str(url or "")).hostname or ""
    with _HTTP_STATS_LOCK:
        _HTTP_STATS["total"] += 1
        _HTTP_STATS["by_host"][host] = _HTTP_STATS["by_host"].get(host, 0) + 1


def http_request_stats():
    """当前累计计数（总量 + 按 host）。"""
    with _HTTP_STATS_LOCK:
        return {"total": _HTTP_STATS["total"], "by_host": dict(_HTTP_STATS["by_host"])}


def http_request_delta(before):
    """相对 ``before`` 快照的增量：``{"total": n, "by_host": {...}}``。"""
    after = http_request_stats()
    hosts = {host: count - before["by_host"].get(host, 0)
             for host, count in after["by_host"].items()}
    return {"total": after["total"] - before["total"],
            "by_host": {host: count for host, count in hosts.items() if count}}


def _parse_iso(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _parse_rfc2822(value):
    try:
        return email.utils.parsedate_to_datetime(value)
    except (AttributeError, TypeError, ValueError):
        # AttributeError：非字符串（int/float 的 epoch）交给 auto 的 epoch 分支
        return None


def _parse_epoch(value):
    try:
        return datetime.fromtimestamp(float(value), timezone.utc)
    except (TypeError, ValueError, OverflowError):
        return None


def _format_utc(parsed):
    """aware datetime → UTC ISO-8601，``Z`` 收尾，微秒尾随的 0 去掉。

    ``.525000`` 写成 ``.525``、整秒不写小数位：各通道的 published_at 因此是同一
    种字面形状，逐字符比较和测试断言都稳定。
    """
    text = parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "")
    head, _, rest = text.partition(".")
    frac = rest.rstrip("0") if rest else ""
    return (head + "." + frac if frac else head) + "Z"


def normalize_datetime(value, style, *, unparsed="none", naive_tz=timezone.utc) -> str | None:
    """Normalize a timestamp into an ISO-8601 UTC string ending in ``Z``.

    ``style`` selects the parse order of the original channel implementations:
    - "epoch": epoch seconds/float (bilibili ``_published_at``; treats ``0``
      as a real timestamp, unlike the falsy guard of the other styles);
    - "iso": ISO-8601 (github ``_published_at``);
    - "rfc2822": RFC-2822 with an ISO-8601 fallback (rss ``_date`` /
      x_timeline ``_published_at``);
    - "auto": ISO-8601, then RFC-2822, then epoch seconds — for bridge
      payloads whose upstream mixes formats (site search / yt-dlp / xiaoyuzhou).

    A value **without** timezone information is interpreted in ``naive_tz``
    (UTC by default) and the call site documents the platform assumption.
    GitHub's API, yt-dlp's ``upload_date``, xiaoyuzhou's ``pubDate`` and the
    weibo bridge all hand out UTC, so UTC is the right default everywhere here;
    assuming the machine's local zone instead would silently shift dates.

    ``unparsed="raw"`` returns the original value when nothing parses (legacy
    rss semantics); the default returns ``None`` — callers compare and sort
    ``published_at`` as a timestamp, so a non-ISO string must not leak through.
    """
    if style == "epoch":
        if value in (None, ""):
            return None
    elif not value:
        return None
    parsed = None
    if style == "epoch":
        parsed = _parse_epoch(value)
    elif style == "iso":
        parsed = _parse_iso(value)
    elif style == "rfc2822":
        parsed = _parse_rfc2822(value) or _parse_iso(value)
    elif style == "auto":
        # 数字只在明确是数字时才当 epoch：8 位日期串（yt-dlp 的 upload_date）
        # 会被 float() 吞掉，所以 ISO / RFC-2822 先行，epoch 兜底只认数值型。
        parsed = _parse_iso(value) or _parse_rfc2822(value)
        if parsed is None and isinstance(value, (int, float)) and not isinstance(value, bool):
            parsed = _parse_epoch(value)
    else:
        raise ValueError(f"unsupported datetime style: {style}")
    if parsed is None:
        return str(value) if unparsed == "raw" else None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=naive_tz)
    return _format_utc(parsed)


def require_query_and_limit(value, limit, *, required: str | None = "query is required",
                            strip=False, limit_first=False):
    """Validate discover/fetch entry inputs.

    Error wording is pinned by tests and the task contract — do not change it.
    ``required=None`` skips the value check (entries that take no free-text
    query, e.g. the x account handles validated by their own rules).
    ``strip=True`` mirrors the blank-check variants (``not str(value or
    "").strip()``). ``limit_first=True`` preserves site_search's original
    check order (limit before value); every other call site checks value
    first.
    """
    if limit_first and limit <= 0:
        raise ValueError("limit must be positive")
    if required is not None:
        if strip:
            if not str(value or "").strip():
                raise ValueError(required)
        elif not value:
            raise ValueError(required)
    if not limit_first and limit <= 0:
        raise ValueError("limit must be positive")


def clamp_int(raw, default, lo, hi):
    """``int(raw)`` with a fallback default, clamped into ``[lo, hi]``."""
    try:
        value = int(raw)
    except (TypeError, ValueError):
        value = default
    return max(lo, min(hi, value))


def watch_tail(watermark_store, source_id, kept, limit, watch=False):
    """Watermark filtering plus the increment tail slice, shared by watch channels.

    Callers previously updated the watermark from the pre-slice list (youtube,
    rss) or from the sliced tail (x_timeline / site_search); the two are
    equivalent because every caller rejects ``limit <= 0`` before this
    point, so ``final[0] == kept[0]`` whenever the tail is non-empty.
    """
    active = watch and source_id and watermark_store
    if active:
        kept = watermark_store.filter_new(source_id, kept)
    final = kept[:limit]
    if active and final:
        watermark_store.update(source_id, final[0])
    return final


class _TextExtractor(HTMLParser):
    """Minimal HTML-to-text, shared by pipeline and xiaoyuzhou (was duplicated)."""

    def __init__(self):
        super().__init__()
        self.parts = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in {"script", "style", "noscript", "svg"}:
            self.skip += 1

    def handle_endtag(self, tag):
        if tag in {"script", "style", "noscript", "svg"} and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip and data.strip():
            self.parts.append(data.strip())


def htmltext(value):
    """HTML → plain text; any parse failure yields an empty string."""
    parser = _TextExtractor()
    try:
        parser.feed(value or "")
    except Exception:
        return ""
    return html.unescape("\n\n".join(parser.parts))


class RateLimiter:
    """Shared serial rate limiter (audit pattern 1).

    One instance serializes one channel: modules keep a module-wide instance
    (``_limiter_for``) or a per-key store (x_timeline's ``_limiters``). Two
    minute-cap policies, lifted verbatim from the channel originals:

    - ``per_minute_policy="reject"``: raise via ``on_limit()`` once
      ``max_per_minute`` requests sit inside the sliding 60s window
      (bilibili / github).
    - ``per_minute_policy="wait"``: never raise; block until the window's
      oldest request leaves it (x_timeline; site_search / zhihu
      share this store through x_timeline's ``_limiter``).

    ``auto_lock=True`` makes ``reserve()`` hold ``self.lock`` itself; the
    x_timeline family instead reserves under a caller-held lock (its callers
    wrap ``limiter.lock`` around reserve + subprocess). ``clock`` / ``sleep``
    must be late-bound callables — modules pass lambdas resolving their own
    ``_clock`` / ``_sleep`` module functions so the existing monkeypatch
    injection points keep working even for cached instances.
    """

    def __init__(self, min_interval_ms=1000, max_per_minute=None, *,
                 clock=None, sleep=None, on_limit=None,
                 per_minute_policy="reject", auto_lock=True):
        if per_minute_policy not in ("reject", "wait"):
            raise ValueError(f"unsupported per_minute_policy: {per_minute_policy}")
        self.min_interval = min_interval_ms / 1000
        self.max_per_minute = max_per_minute
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._on_limit = on_limit or (lambda: RuntimeError("rate limit exceeded"))
        self._policy = per_minute_policy
        self._auto_lock = auto_lock
        self.lock = threading.Lock()
        self.last = None
        self.requests = []

    def reserve(self):
        if self._auto_lock:
            with self.lock:
                self._reserve()
        else:
            self._reserve()

    def _reserve(self):
        now = self._clock()
        self.requests = [stamp for stamp in self.requests if now - stamp < 60]
        wait = 0 if self.last is None else self.min_interval - (now - self.last)
        if self._policy == "reject":
            if self.max_per_minute is not None and len(self.requests) >= self.max_per_minute:
                raise self._on_limit()
        elif self.max_per_minute and len(self.requests) >= self.max_per_minute:
            wait = max(wait, 60 - (now - self.requests[0]))
        if wait > 0:
            self._sleep(wait)
            now += wait
        self.last = now
        self.requests.append(now)


def http_json(request, timeout=15, *, error_factory, http_error=None,
              http_message="request failed with HTTP {code}",
              generic_message="request failed: {exc}", decode="json"):
    """urlopen + decode + HTTPError→platform-error mapping (audit pattern 2).

    The **default** status mapping lives here, once (E1): 429 → RATE_LIMITED,
    5xx → UPSTREAM_BROKEN, timeouts → TIMEOUT. ``http_error(code)`` stays for
    the platform special cases only (bilibili 412, github 401/403 or 404,
    v2ex / xiaoyuzhou 404) and returns ``(detail, error_class)`` or ``None`` to
    fall through to the defaults. Any other exception (network, JSON decode)
    maps to ``generic_message``; a ``PlatformError`` raised inside passes
    through untouched. ``decode="text"`` returns the body decoded as UTF-8
    (xiaoyuzhou / v2ex parse it later).
    """
    note_http_request(getattr(request, "full_url", ""))
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read()
        if decode == "text":
            return body.decode("utf-8", errors="replace")
        return json.loads(body)
    except urllib.error.HTTPError as exc:
        mapped = http_error(exc.code) if http_error else None
        if mapped is not None:
            detail, error_class = mapped
            raise error_factory(detail, error_class) from exc
        if exc.code == 429:
            raise error_factory(http_message.format(code=exc.code), "RATE_LIMITED") from exc
        if exc.code >= 500:
            raise error_factory(http_message.format(code=exc.code), "UPSTREAM_BROKEN") from exc
        raise error_factory(http_message.format(code=exc.code)) from exc
    except Exception as exc:
        if isinstance(exc, PlatformError):
            raise
        if isinstance(exc, (TimeoutError, socket.timeout)):
            raise error_factory(generic_message.format(exc=exc), "TIMEOUT") from exc
        raise error_factory(generic_message.format(exc=exc)) from exc


def url_kind(value, hosts, classify):
    """Shared URL classifier skeleton (audit pattern 10).

    Parse ``value`` as an http(s) URL on one of ``hosts`` and hand the path to
    the platform's ``classify`` callback; anything else returns ``None``. Only
    the "scheme+host gate → platform callback" layer is shared: the kind rules
    themselves (v2ex hot/topic, zhihu question, xiaoyuzhou podcast/episode)
    are three different rule sets and stay in their platform modules.
    """
    try:
        parsed = urlparse(value)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or (parsed.hostname or "").lower() not in hosts:
        return None
    return classify(parsed.path or "")
