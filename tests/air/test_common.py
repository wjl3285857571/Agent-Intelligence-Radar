"""Contract tests for air/common.py (S1 extraction).

Pins (a) the error_class contract of every taxonomy-tagged exception class —
the task card requires these to stay byte-identical through the extraction —
and (b) the exact behavior/wording of the shared skeletons.
"""

import importlib

import pytest

from air.common import (
    PlatformError,
    clamp_int,
    htmltext,
    normalize_datetime,
    require_query_and_limit,
    watch_tail,
)
from air.errors import ErrorClass

# (module, class name, init args, expected error_class) — every exception class
# in air/ that carries an error_class taxonomy tag (14 classes; AllChannelsFailed
# is excluded as the run-chain aggregation error).
CONTRACT_CASES = [
    ("air.discover.rss", "FeedError", ("msg",), "UPSTREAM_BROKEN"),
    ("air.discover.rss", "FeedError", ("msg", "EMPTY_RESULT"), "EMPTY_RESULT"),
    ("air.discover.bilibili", "BilibiliError", ("detail",), "UPSTREAM_BROKEN"),
    ("air.discover.bilibili", "BilibiliError", ("detail", "RATE_LIMITED"), "RATE_LIMITED"),
    ("air.discover.github", "GitHubError", ("detail",), "UPSTREAM_BROKEN"),
    ("air.discover.github", "GitHubError", ("detail", "EMPTY_RESULT"), "EMPTY_RESULT"),
    ("air.discover.x_timeline", "XTimelineError", ("NEED_CREDENTIAL", "detail"), "NEED_CREDENTIAL"),
    ("air.discover.x_timeline", "XTimelineError", ("RAW_CLASS", "detail"), "RAW_CLASS"),
    ("air.discover.site_search", "SiteSearchError", ("PLATFORM_BLOCKED", "detail"), "PLATFORM_BLOCKED"),
    ("air.discover.site_search", "SiteSearchError", ("RAW_CLASS", "detail"), "RAW_CLASS"),
    ("air.fetch.xiaoyuzhou", "XiaoyuzhouError", ("detail",), "UPSTREAM_BROKEN"),
    ("air.fetch.xiaoyuzhou", "XiaoyuzhouError", ("detail", "EMPTY_RESULT"), "EMPTY_RESULT"),
    ("air.fetch.browser", "BrowserFetchError", ("TIMEOUT", "reason"), "TIMEOUT"),
    ("air.fetch.browser", "BrowserFetchError", ("RAW_CLASS", "reason"), "RAW_CLASS"),
    ("air.fetch.zhihu", "ZhihuError", ("detail",), "UPSTREAM_BROKEN"),
    ("air.fetch.zhihu", "ZhihuError", ("detail", "EMPTY_RESULT"), "EMPTY_RESULT"),
    ("air.fetch.x_post", "XPostFetchError", ("RATE_LIMITED", "reason"), "RATE_LIMITED"),
    ("air.fetch.x_post", "XPostFetchError", ("RAW_CLASS", "reason"), "RAW_CLASS"),
    ("air.fetch.v2ex", "V2exError", ("detail",), "UPSTREAM_BROKEN"),
    ("air.pipeline", "PipelineError", ("reason",), "UPSTREAM_BROKEN"),
    ("air.pipeline", "PipelineError", ("reason", "EMPTY_RESULT"), "EMPTY_RESULT"),
    ("air.x_auth_probe", "ProbeError", (ErrorClass.NEED_CREDENTIAL,), "NEED_CREDENTIAL"),
    ("air.registry", "SafeChannelError", ("X",), "X"),
    ("air.registry", "MissingCredential", (), "NEED_CREDENTIAL"),
]


@pytest.mark.parametrize("module,name,args,expected", CONTRACT_CASES)
def test_error_class_contract(module, name, args, expected):
    cls = getattr(importlib.import_module(module), name)
    exc = cls(*args)
    assert exc.error_class == expected
    assert isinstance(exc, PlatformError)
    assert isinstance(exc, RuntimeError)


def test_error_class_coerces_enum_value():
    from air.errors import ErrorClass

    x_timeline = importlib.import_module("air.discover.x_timeline")
    exc = x_timeline.XTimelineError(ErrorClass.RATE_LIMITED, "detail")
    assert exc.error_class == "RATE_LIMITED"


def test_browser_fetch_error_keeps_reason():
    browser = importlib.import_module("air.fetch.browser")
    exc = browser.BrowserFetchError("TIMEOUT", "reason")
    assert exc.reason == "reason"
    assert str(exc) == "reason"


def test_normalize_datetime_epoch():
    assert normalize_datetime(1700000000, "epoch") == "2023-11-14T22:13:20Z"
    assert normalize_datetime("1700000000", "epoch") == "2023-11-14T22:13:20Z"
    # bilibili semantics: 0 is a real timestamp (its guard is `in (None, "")`).
    assert normalize_datetime(0, "epoch") == "1970-01-01T00:00:00Z"
    assert normalize_datetime(None, "epoch") is None
    assert normalize_datetime("", "epoch") is None
    assert normalize_datetime("bogus", "epoch") is None


def test_normalize_datetime_iso():
    assert normalize_datetime("2024-01-02T03:04:05+00:00", "iso") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("2024-01-02T03:04:05Z", "iso") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("nope", "iso") is None
    assert normalize_datetime("", "iso") is None
    # Naive ISO keeps the original channel semantics (astimezone on a naive
    # value assumes local time), so only pin the shape, not the offset.
    assert normalize_datetime("2024-01-02T03:04:05", "iso").endswith("Z")


def test_normalize_datetime_rfc2822():
    assert normalize_datetime("Tue, 02 Jan 2024 03:04:05 GMT", "rfc2822") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("2024-01-02T03:04:05Z", "rfc2822") == "2024-01-02T03:04:05Z"
    # rss/x_timeline semantics: a naive value is assumed UTC.
    assert normalize_datetime("2024-01-02T03:04:05", "rfc2822") == "2024-01-02T03:04:05Z"
    assert normalize_datetime("bogus", "rfc2822") is None
    assert normalize_datetime("bogus", "rfc2822", unparsed="raw") == "bogus"
    assert normalize_datetime("", "rfc2822", unparsed="raw") is None


def test_require_query_and_limit_wording_is_pinned():
    with pytest.raises(ValueError, match=r"^query is required$"):
        require_query_and_limit("", 5)
    with pytest.raises(ValueError, match=r"^query is required$"):
        require_query_and_limit("  ", 5, strip=True)
    with pytest.raises(ValueError, match=r"^feed is required$"):
        require_query_and_limit("", 5, required="feed is required")
    with pytest.raises(ValueError, match=r"^query must be non-empty$"):
        require_query_and_limit(" ", 5, required="query must be non-empty", strip=True)
    with pytest.raises(ValueError, match=r"^limit must be positive$"):
        require_query_and_limit("q", 0)
    # site_search's original order: limit before the blank check.
    with pytest.raises(ValueError, match=r"^limit must be positive$"):
        require_query_and_limit(" ", 0, required="query must be non-empty",
                                strip=True, limit_first=True)
    require_query_and_limit("q", 1)
    require_query_and_limit(None, 3, required=None)


@pytest.mark.parametrize("raw,default,lo,hi,expected", [
    ("5", 2, 1, 3, 3),
    ("0", 2, 1, 3, 1),
    ("2", 2, 1, 3, 2),
    (None, 2, 1, 3, 2),
    ("x", 2, 1, 3, 2),
    ([], 2, 1, 3, 2),
])
def test_clamp_int(raw, default, lo, hi, expected):
    assert clamp_int(raw, default, lo, hi) == expected


class _FakeStore:
    def __init__(self, new):
        self.new = list(new)
        self.filter_calls = []
        self.updates = []

    def filter_new(self, source_id, candidates):
        self.filter_calls.append((source_id, list(candidates)))
        return list(self.new)

    def update(self, source_id, candidate):
        self.updates.append((source_id, candidate))


def test_watch_tail_filters_slices_and_updates():
    store = _FakeStore(new=["b"])
    final = watch_tail(store, "src", ["x", "y"], 5, watch=True)
    assert final == ["b"]
    assert store.filter_calls == [("src", ["x", "y"])]
    assert store.updates == [("src", "b")]


def test_watch_tail_limit_slices_tail():
    store = _FakeStore(new=["b", "c"])
    final = watch_tail(store, "src", ["x", "y"], 1, watch=True)
    assert final == ["b"]
    assert store.updates == [("src", "b")]


def test_watch_tail_inactive_is_plain_slice():
    store = _FakeStore(new=["b"])
    assert watch_tail(store, "src", ["x", "y"], 1, watch=False) == ["x"]
    # Falsy source_id / missing store skip the watermark as well.
    assert watch_tail(store, "", ["x"], 5, watch=True) == ["x"]
    assert watch_tail(None, "src", ["x"], 5, watch=True) == ["x"]
    assert store.filter_calls == []
    assert store.updates == []


def test_htmltext_strips_tags_and_unescapes():
    assert htmltext("<p>hello</p> <b>world</b>") == "hello\n\nworld"
    assert htmltext("a &amp; b") == "a & b"
    assert htmltext("<script>ignore</script>ok") == "ok"
    assert htmltext(None) == ""
