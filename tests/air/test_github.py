import json
import urllib.error
from email.message import Message

import pytest

from air.registry import AllChannelsFailed


class URLErrorStub(Exception):
    pass


def _repo(index):
    return {
        "full_name": f"owner{index}/repo{index}",
        "html_url": f"https://github.com/owner{index}/repo{index}",
        "owner": {"login": f"owner{index}"},
        "pushed_at": "2026-11-28T21:20:00Z",
        "stargazers_count": 100 + index,
        "forks_count": 10 + index,
        "open_issues_count": 5 + index,
        "description": "an AI agent framework",
    }


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return json.dumps(self.payload).encode()


@pytest.fixture(autouse=True)
def _reset_limiter():
    from air.discover import github

    github._limiter = None


def test_search_github_maps_fields_and_stays_anonymous(monkeypatch):
    from air.discover import github

    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request)
        return _Response({"total_count": 2, "items": [_repo(1), _repo(2)]})

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    rows, dropped, channel = github.search_github("AI agent", limit=2)

    assert channel == "github_rest"
    assert dropped == {}
    assert rows[0].platform == "github"
    assert rows[0].title == "owner1/repo1"
    assert rows[0].url == "https://github.com/owner1/repo1"
    assert rows[0].author == "owner1"
    assert rows[0].published_at == "2026-11-28T21:20:00Z"
    # metrics 落盘：stars / forks / open_issues
    assert rows[0].metrics == {"stars": 101, "forks": 11, "open_issues": 6}
    assert rows[1].metrics == {"stars": 102, "forks": 12, "open_issues": 7}
    # 匿名路径：请求头只有 Accept 与 User-Agent，无任何 token
    sent = calls[0].headers
    assert sent["Accept"] == "application/vnd.github+json"
    assert "User-agent" in sent
    assert "Authorization" not in sent
    assert "Cookie" not in sent


def test_search_github_limit_and_quality_gate(monkeypatch):
    from air.discover import github

    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: _Response(
                            {"total_count": 3, "items": [_repo(1), _repo(1), _repo(2)]}))
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    rows, dropped, _ = github.search_github("AI agent", limit=5)
    assert len(rows) == 2
    assert dropped == {"duplicate": 1}


def test_github_http_401_and_403_map_to_rate_limited(monkeypatch):
    from air.discover import github
    from air.errors import ErrorClass

    for code in (401, 403):
        error = urllib.error.HTTPError("https://api.github.com", code, "no", Message(), None)
        monkeypatch.setattr(github.urllib.request, "urlopen",
                            lambda request, timeout, _error=error: (_ for _ in ()).throw(_error))
        with pytest.raises(github.GitHubError) as caught:
            github._request_json(object())
        assert caught.value.error_class == ErrorClass.RATE_LIMITED.value


def test_github_http_404_maps_to_empty_result(monkeypatch):
    from air.discover import github
    from air.errors import ErrorClass

    error = urllib.error.HTTPError("https://api.github.com", 404, "no", Message(), None)
    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(error))
    with pytest.raises(github.GitHubError) as caught:
        github._request_json(object())
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_github_5xx_and_network_map_to_upstream_broken(monkeypatch):
    from air.discover import github

    error = urllib.error.HTTPError("https://api.github.com", 502, "bad", Message(), None)
    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(error))
    with pytest.raises(github.GitHubError) as caught:
        github._request_json(object())
    assert caught.value.error_class == "UPSTREAM_BROKEN"

    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: (_ for _ in ()).throw(URLErrorStub()))
    with pytest.raises(github.GitHubError) as caught:
        github._request_json(object())
    assert caught.value.error_class == "UPSTREAM_BROKEN"


class URLErrorStub(Exception):
    pass


def test_github_missing_or_empty_items_maps_to_empty_result(monkeypatch):
    from air.discover import github
    from air.errors import ErrorClass

    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: _Response({"total_count": 0}))
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    # 假 sleep：同一次 search 内第二次 reserve 会算出 6s min_interval 等待，
    # 不打桩会真睡 6 秒（2026-11-30 批一-2 修）。
    monkeypatch.setattr(github, "_sleep", lambda seconds: None)
    with pytest.raises(AllChannelsFailed) as caught:
        github.search_github("nope", limit=5)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value

    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: _Response({"items": []}))
    # items 为空列表时链成功返回，映射层无有效候选，直接抛 GitHubError
    with pytest.raises(github.GitHubError) as caught:
        github.search_github("nope", limit=5)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_github_search_runs_through_registry_chain(monkeypatch):
    from air.discover import github
    from air.health import HealthStore

    health = HealthStore()
    monkeypatch.setattr(health, "save", lambda *args, **kwargs: None, raising=False)
    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: _Response({"items": [_repo(1)]}))
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    rows, dropped, channel = github.search_github("AI agent", limit=1, health=health)
    assert channel == "github_rest"
    assert rows[0].source_channel == "github_rest"


def test_github_rate_limiter_enforces_min_interval_and_minute_cap(monkeypatch):
    from air.discover import github
    from air.errors import ErrorClass

    limiter = github._RateLimiter(min_interval_ms=6000, max_per_minute=10)
    now = [10.0]
    sleeps = []
    monkeypatch.setattr(github, "_clock", lambda: now[0])
    monkeypatch.setattr(github, "_sleep", lambda seconds: sleeps.append(seconds))

    limiter.reserve()
    limiter.reserve()
    assert sleeps == [6.0]
    # 快进超过一分钟：窗口内累计 10 次后，窗口内第 11 次必须本地拒绝
    now[0] += 70
    for _ in range(10):
        now[0] += 6.1
        limiter.reserve()
    with pytest.raises(github.GitHubError) as caught:
        limiter.reserve()
    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value


def test_registry_declares_search_github_channel():
    from air.registry import load_registry

    registry = load_registry()
    action = registry["actions"]["search_github"]
    assert action["platform"] == "github"
    assert action["kind"] == "discover"
    channel = action["channels"][0]
    assert channel["id"] == "github_rest"
    assert channel["probe"] == "none"
    # PAT 是可选凭据：缺了也能匿名跑，doctor 不判 missing_credential。
    assert channel["optional_needs"] == "GITHUB_TOKEN"
    assert "needs" not in channel
    assert channel["params"]["min_interval_ms"] == 6000
    assert channel["params"]["search_per_minute"] == 10
    assert channel["params"]["core_hourly"] == 60
    assert channel["params"]["api_base"] == "https://api.github.com"


def test_search_github_empty_query_is_input_error():
    from air.discover import github

    with pytest.raises(ValueError):
        github.search_github("   ")
    with pytest.raises(ValueError):
        github.search_github("", health=None)
