"""错误分类统一（E1 / E3 / E5）：默认映射只写一次、风控先于截断、全败带逐通道摘要。

全部离线：urlopen / 桥命令都被换掉。
"""

import json
import socket
import urllib.error

import pytest

from air.bridge import BridgeResult
from air.common import PlatformError, http_json
from air.errors import ErrorClass


class _Err(PlatformError):
    def __init__(self, detail, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(detail)


def _http_error(code):
    def raise_(request, timeout=None):
        raise urllib.error.HTTPError("https://example.com", code, "boom", {}, None)

    return raise_


def _http_json(monkeypatch, exc, **kwargs):
    monkeypatch.setattr("air.common.urllib.request.urlopen", _http_error_with(exc))
    return http_json("https://example.com", 5, error_factory=_Err, **kwargs)


def _http_error_with(exc):
    def raise_(request, timeout=None):
        raise exc

    return raise_


# ---------------------------------------------------------------- E1 默认映射


@pytest.mark.parametrize(("code", "expected"), [
    (429, "RATE_LIMITED"),
    (500, "UPSTREAM_BROKEN"),
    (503, "UPSTREAM_BROKEN"),
    (404, "UPSTREAM_BROKEN"),
    (400, "UPSTREAM_BROKEN"),
])
def test_http_json_maps_status_codes_once_for_every_channel(monkeypatch, code, expected):
    with pytest.raises(_Err) as caught:
        _http_json(monkeypatch, urllib.error.HTTPError("https://example.com", code, "boom", {}, None))
    assert caught.value.error_class == expected
    assert str(code) in str(caught.value)


@pytest.mark.parametrize("exc", [socket.timeout("timed out"), TimeoutError("timed out")])
def test_http_json_maps_timeouts_to_timeout(monkeypatch, exc):
    with pytest.raises(_Err) as caught:
        _http_json(monkeypatch, exc)
    assert caught.value.error_class == "TIMEOUT"


def test_a_platform_special_case_still_wins_over_the_default(monkeypatch):
    def http_error(code):
        return ("custom detail", "PLATFORM_BLOCKED") if code == 412 else None

    with pytest.raises(_Err) as caught:
        _http_json(monkeypatch, urllib.error.HTTPError("https://example.com", 412, "x", {}, None),
                   http_error=http_error)
    assert caught.value.error_class == "PLATFORM_BLOCKED"
    assert str(caught.value) == "custom detail"


def test_bilibili_412_and_github_403_keep_their_platform_classes(monkeypatch):
    import air.discover.bilibili as bilibili
    import air.discover.github as github

    monkeypatch.setattr("air.common.urllib.request.urlopen",
                        _http_error(412))
    with pytest.raises(bilibili.BilibiliError) as caught:
        bilibili._request_json("https://api.bilibili.com/x")
    assert caught.value.error_class == "PLATFORM_BLOCKED"

    monkeypatch.setattr("air.common.urllib.request.urlopen", _http_error(403))
    with pytest.raises(github.GitHubError) as caught:
        github._request_json("https://api.github.com/search/issues")
    assert caught.value.error_class == "RATE_LIMITED"

    # 429 / 5xx 不再由通道各自映射，走 http_json 的默认。
    monkeypatch.setattr("air.common.urllib.request.urlopen", _http_error(429))
    with pytest.raises(bilibili.BilibiliError) as caught:
        bilibili._request_json("https://api.bilibili.com/x")
    assert caught.value.error_class == "RATE_LIMITED"

    monkeypatch.setattr("air.common.urllib.request.urlopen", _http_error(503))
    with pytest.raises(github.GitHubError) as caught:
        github._request_json("https://api.github.com/search/issues")
    assert caught.value.error_class == "UPSTREAM_BROKEN"


# ---------------------------------------------------------------- E3 风控先于截断


def _payload(**overrides):
    payload = {"complete": True, "truncated": False, "blocked": False,
               "login_required": False, "tweets": []}
    payload.update(overrides)
    return payload


def test_x_timeline_treats_a_blocked_page_as_platform_blocked_not_truncated(monkeypatch, tmp_path):
    import air.discover.x_timeline as x_timeline

    class _Completed:
        returncode = 0
        stdout = json.dumps(_payload(blocked=True, truncated=True))
        stderr = ""

    monkeypatch.setenv("AIR_BROWSER_CMD", "true")
    monkeypatch.setattr(x_timeline.subprocess, "run", lambda *a, **k: _Completed())

    with pytest.raises(x_timeline.XTimelineError) as caught:
        x_timeline._browser("ai_jacksaku", {})

    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_single_post_fetch_treats_a_blocked_page_as_platform_blocked(monkeypatch):
    import air.fetch.browser as browser

    monkeypatch.setattr(browser, "run_bridge", lambda *a, **k: BridgeResult(
        payload=_payload(blocked=True, truncated=True, text=""), elapsed_ms=1.0,
        returncode=0, stderr="",
    ))

    with pytest.raises(browser.BrowserFetchError) as caught:
        browser.browser_fetch("https://x.com/a/status/1", {"command": ["true"]})

    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_the_blocked_flag_still_loses_to_an_explicit_login_wall(monkeypatch):
    """登录墙更具体：两层信号同时出现时先报 NEED_CREDENTIAL。"""
    import air.fetch.browser as browser

    monkeypatch.setattr(browser, "run_bridge", lambda *a, **k: BridgeResult(
        payload=_payload(blocked=True, login_required=True, text=""), elapsed_ms=1.0,
        returncode=0, stderr="",
    ))

    with pytest.raises(browser.BrowserFetchError) as caught:
        browser.browser_fetch("https://x.com/a/status/1", {"command": ["true"]})
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


# ---------------------------------------------------------------- E5 全败带摘要


def test_all_channels_failed_carries_a_per_channel_summary(tmp_path):
    from datetime import datetime, timezone

    from air.health import HealthStore
    from air.registry import AllChannelsFailed, run_chain

    class _Boom(PlatformError):
        def __init__(self, error_class):
            self.error_class = error_class
            super().__init__(error_class)

    def needs_credential(params):
        raise _Boom("NEED_CREDENTIAL")

    def broken(params):
        raise _Boom("UPSTREAM_BROKEN")

    now = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
    with pytest.raises(AllChannelsFailed) as caught:
        run_chain("fetch_x_post", {"x_thread": broken, "x_syndication": needs_credential},
                  health=HealthStore(tmp_path / "h.json"), now=now,
                  channel_ids=["x_thread", "x_syndication"])

    message = str(caught.value)
    assert "x_thread=UPSTREAM_BROKEN" in message
    assert "x_syndication=NEED_CREDENTIAL" in message
    # 最后一个错误类仍然保留（不因为附加摘要就被改写）。
    assert caught.value.error_class == "NEED_CREDENTIAL"
