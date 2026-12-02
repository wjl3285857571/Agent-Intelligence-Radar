"""S2 contract tests: air/common.RateLimiter / http_json / url_kind skeletons.

These pin the shared skeletons added in S2 (audit patterns 1/2/10). Existing
channel tests keep monkeypatching each module's ``_clock``/``_sleep``; these
tests additionally pin the common-level behavior directly.
"""

import urllib.error

import pytest

from air.common import PlatformError, RateLimiter, http_json, url_kind


class FakeError(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


class _Response:
    def __init__(self, body):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


def _patch_urlopen(monkeypatch, behavior):
    def urlopen(request, timeout=None):
        return behavior(request, timeout)

    monkeypatch.setattr("air.common.urllib.request.urlopen", urlopen)


def _limiter(clock, sleep, **kwargs):
    return RateLimiter(clock=clock, sleep=sleep, **kwargs)


def test_rate_limiter_reject_policy_raises_on_limit_at_minute_cap():
    now = [10.0]
    limiter = _limiter(lambda: now[0], lambda s: None,
                       min_interval_ms=0, max_per_minute=2,
                       on_limit=lambda: FakeError("cap", "RATE_LIMITED"))
    limiter.reserve()
    limiter.reserve()
    with pytest.raises(FakeError) as caught:
        limiter.reserve()
    assert caught.value.error_class == "RATE_LIMITED"


def test_rate_limiter_reject_policy_sleeps_for_min_interval():
    now = [10.0]
    sleeps = []
    limiter = _limiter(lambda: now[0], lambda s: (sleeps.append(s), now.__setitem__(0, now[0] + s)),
                       min_interval_ms=1000, max_per_minute=100)
    limiter.reserve()
    limiter.reserve()
    assert sleeps == [1.0]


def test_rate_limiter_wait_policy_blocks_until_window_oldest_leaves():
    now = [10.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = _limiter(lambda: now[0], sleep,
                       min_interval_ms=0, max_per_minute=12,
                       per_minute_policy="wait")
    for _ in range(13):
        limiter.reserve()
    assert sleeps == [60.0]
    limiter.reserve()
    assert sleeps == [60.0]


def test_rate_limiter_wait_policy_never_raises():
    now = [10.0]
    limiter = _limiter(lambda: now[0], lambda s: now.__setitem__(0, now[0] + s),
                       min_interval_ms=0, max_per_minute=1,
                       per_minute_policy="wait")
    for _ in range(5):
        limiter.reserve()
    assert len(limiter.requests) >= 1


def test_rate_limiter_auto_lock_false_does_not_deadlock_under_caller_lock():
    now = [10.0]
    limiter = _limiter(lambda: now[0], lambda s: now.__setitem__(0, now[0] + s),
                       min_interval_ms=0, max_per_minute=None,
                       per_minute_policy="wait", auto_lock=False)
    with limiter.lock:
        limiter.reserve()
        limiter.reserve()


def test_rate_limiter_rejects_unknown_policy():
    with pytest.raises(ValueError):
        RateLimiter(per_minute_policy="explode")


def test_rate_limiter_module_late_binding_keeps_monkeypatch_effective():
    # Injection contract: the clock/sleep callables are resolved at reserve
    # time, so replacing them after construction still takes effect.
    now = [10.0]
    sleeps = []
    limiter = _limiter(lambda: now[0], lambda s: None, min_interval_ms=1000)
    clock = [lambda: now[0]]
    limiter._clock = lambda: clock[0]()
    limiter._sleep = lambda s: sleeps.append(s)
    now[0] = 10.0
    limiter.reserve()
    clock[0] = lambda: 10.5
    limiter.reserve()
    assert sleeps == [0.5]


def test_http_json_maps_dedicated_status_codes(monkeypatch):
    error = urllib.error.HTTPError("https://example.com", 429, "no", None, None)

    def raise_http(request, timeout=None):
        raise error

    _patch_urlopen(monkeypatch, raise_http)
    with pytest.raises(FakeError) as caught:
        http_json(object(), error_factory=FakeError,
                  http_error=lambda code: ("rate limited", "RATE_LIMITED") if code == 429 else None)
    assert caught.value.error_class == "RATE_LIMITED"
    assert str(caught.value) == "rate limited"


def test_http_json_falls_back_to_http_message(monkeypatch):
    error = urllib.error.HTTPError("https://example.com", 418, "teapot", None, None)

    def raise_http(request, timeout=None):
        raise error

    _patch_urlopen(monkeypatch, raise_http)
    with pytest.raises(FakeError) as caught:
        http_json(object(), error_factory=FakeError,
                  http_message="failed with HTTP {code}")
    assert str(caught.value) == "failed with HTTP 418"


def test_http_json_generic_catch_all_covers_network_and_json(monkeypatch):
    class URLErrorStub(Exception):
        pass

    def raise_network(request, timeout=None):
        raise URLErrorStub("boom")

    _patch_urlopen(monkeypatch, raise_network)
    with pytest.raises(FakeError) as caught:
        http_json(object(), error_factory=FakeError, generic_message="request failed: {exc}")
    assert str(caught.value) == "request failed: boom"

    _patch_urlopen(monkeypatch, lambda request, timeout=None: _Response(b"not-json{"))
    with pytest.raises(FakeError) as caught:
        http_json(object(), error_factory=FakeError, generic_message="request failed: {exc}")
    assert str(caught.value).startswith("request failed: ")


def test_http_json_decodes_text_and_json(monkeypatch):
    _patch_urlopen(monkeypatch, lambda request, timeout=None: _Response(b'{"ok": 1}'))
    assert http_json(object(), error_factory=FakeError) == {"ok": 1}
    _patch_urlopen(monkeypatch, lambda request, timeout=None: _Response("héllo".encode("utf-8")))
    assert http_json(object(), error_factory=FakeError, decode="text") == "héllo"


def test_http_json_platform_error_passes_through(monkeypatch):
    marker = FakeError("already classified")

    def raise_platform(request, timeout=None):
        raise marker

    _patch_urlopen(monkeypatch, raise_platform)
    with pytest.raises(FakeError) as caught:
        http_json(object(), error_factory=FakeError, generic_message="request failed: {exc}")
    assert caught.value is marker


def test_url_kind_gates_scheme_host_and_hands_path_to_platform():
    hosts = {"www.example.com"}
    kinds = url_kind("https://www.example.com/t/123", hosts, lambda path: f"path:{path}")
    assert kinds == "path:/t/123"
    assert url_kind("ftp://www.example.com/t/123", hosts, lambda path: "x") is None
    assert url_kind("https://other.example.com/t/123", hosts, lambda path: "x") is None
    assert url_kind("not a url", hosts, lambda path: "x") is None
    assert url_kind("https://www.example.com", hosts, lambda path: "x") == "x"


def test_url_kind_survives_urlparse_valueerror():
    # A port that is out of range makes urlparse raise ValueError in some
    # inputs; the skeleton must swallow it into None like the originals did.
    assert url_kind("https://www.example.com:99999/x", {"www.example.com"}, lambda path: "x") is None \
        or url_kind("https://[::1]:99999/x", {"www.example.com"}, lambda path: "x") is None
