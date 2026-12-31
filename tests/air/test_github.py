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
    # 不打桩会真睡 6 秒。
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
    assert channel["probe"] == "github_rate_limit"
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


# ---------------------------------------------------------------- GitHub Issues

def _issue(number, *, is_pr=False, created="2026-12-29T10:00:00Z", updated="2026-12-30T12:00:00Z",
           comments=3, body="issue body text", login="dev1"):
    row = {
        "number": number,
        "title": f"Issue {number}",
        "html_url": f"https://github.com/acme/tool/issues/{number}",
        "user": {"login": login, "type": "User"},
        "created_at": created,
        "updated_at": updated,
        "comments": comments,
        "state": "open",
        "labels": [{"name": "bug"}],
        "body": body,
    }
    if is_pr:
        row["pull_request"] = {"url": "https://api.github.com/repos/acme/tool/pulls/9"}
    return row


def test_search_github_issues_excludes_prs_and_keeps_issue_identity(monkeypatch):
    from air.discover import github

    seen = {}

    def fake_urlopen(request, timeout):
        seen["url"] = request.full_url
        return _Response({"items": [
            _issue(11),
            _issue(12, is_pr=True),
            _issue(13, body="" , comments=0),
        ]})

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    rows, dropped, channel = github.search_github_issues("workflow repo:acme/tool", limit=5)

    assert channel == github.GITHUB_ISSUES_CHANNEL == "github_rest_issues"
    assert dropped == {"pull_request_excluded": 1}
    assert [r.metrics["number"] for r in rows] == [11, 13]
    first = rows[0]
    assert first.platform == "github"
    assert first.title == "Issue 11"
    assert first.url == "https://github.com/acme/tool/issues/11"
    assert first.author == "dev1"
    # discussion time comes from issue created_at, never pushed_at
    assert first.published_at == "2026-12-29T10:00:00Z"
    assert first.metrics["repo"] == "acme/tool"
    assert first.metrics["created_at"] == "2026-12-29T10:00:00Z"
    assert first.metrics["updated_at"] == "2026-12-30T12:00:00Z"
    assert first.metrics["comments"] == 3
    assert first.metrics["labels"] == ["bug"]
    assert first.metrics["is_pr"] is False
    assert first.metrics["body"] == "issue body text"
    assert first.source_channel == "github_rest_issues"
    assert "/search/issues" in seen["url"] and "per_page=30" in seen["url"]


def test_search_github_issues_only_prs_is_empty_result(monkeypatch):
    from air.discover import github
    from air.errors import ErrorClass

    monkeypatch.setattr(github.urllib.request, "urlopen",
                        lambda request, timeout: _Response({"items": [_issue(12, is_pr=True)]}))
    monkeypatch.setattr(github, "_clock", lambda: 100.0)
    with pytest.raises(github.GitHubError) as caught:
        github.search_github_issues("q", limit=5)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_get_github_repo_reports_identity_and_has_issues(monkeypatch):
    from air.discover import github

    def fake_urlopen(request, timeout):
        assert request.full_url.endswith("/repos/cursor/cursor")
        return _Response({"full_name": "cursor/cursor", "has_issues": False,
                          "archived": False, "open_issues_count": 4,
                          "description": "issue tracker", "pushed_at": "2026-12-30T00:00:00Z"})

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
    repo = github.get_github_repo("cursor/cursor")
    assert repo["full_name"] == "cursor/cursor"
    assert repo["has_issues"] is False
    assert repo["open_issues_count"] == 4

    with pytest.raises(github.GitHubError) as caught:
        github.get_github_repo("not a repo")
    assert caught.value.error_class == "INPUT_ERROR"


def test_fetch_github_issue_and_comments_map_real_timestamps(monkeypatch):
    from air.discover import github

    issue_payload = _issue(21, body="Detailed body", created="2026-12-28T08:00:00Z",
                           updated="2026-12-30T09:00:00Z", comments=2)
    comments_payload = [
        {"id": 9001, "user": {"login": "human", "type": "User"},
         "body": "still broken", "created_at": "2026-12-29T01:02:03Z",
         "updated_at": "2026-12-29T02:00:00Z",
         "html_url": "https://github.com/acme/tool/issues/21#issuecomment-9001"},
        {"id": 9002, "user": {"login": "dependabot[bot]", "type": "Bot"},
         "body": "bump", "created_at": "2026-12-30T00:00:00Z",
         "updated_at": "2026-12-30T00:00:00Z", "html_url": ""},
    ]
    urls = []

    def fake_urlopen(request, timeout):
        urls.append(request.full_url)
        if request.full_url.endswith("/issues/21"):
            return _Response(issue_payload)
        return _Response(comments_payload)

    monkeypatch.setattr(github.urllib.request, "urlopen", fake_urlopen)
    issue = github.fetch_github_issue("acme/tool", 21)
    assert issue["repo"] == "acme/tool" and issue["number"] == 21
    assert issue["body"] == "Detailed body"
    assert issue["created_at"] == "2026-12-28T08:00:00Z"
    assert issue["updated_at"] == "2026-12-30T09:00:00Z"
    assert issue["comments_total"] == 2
    assert issue["is_bot"] is False

    comments = github.fetch_github_issue_comments("acme/tool", 21, per_page=20)
    assert [c["id"] for c in comments] == ["9001", "9002"]
    assert comments[0]["created_at"] == "2026-12-29T01:02:03Z"
    assert comments[0]["is_bot"] is False
    assert comments[1]["is_bot"] is True
    assert comments[1]["html_url"].endswith("#issuecomment-9002")
    assert "per_page=20" in urls[-1]

    with pytest.raises(github.GitHubError):
        github.fetch_github_issue("acme/tool", 0)
    assert github.parse_github_issue_url("https://github.com/acme/tool/issues/21") == ("acme/tool", 21)
    assert github.parse_github_issue_url("https://github.com/acme/tool/pull/21") is None


def test_registry_declares_github_issues_action_without_touching_repo_search():
    from air.registry import load_registry

    actions = load_registry()["actions"]
    assert [c["id"] for c in actions["search_github"]["channels"]] == ["github_rest"]
    issues = actions["search_github_issues"]
    assert issues["platform"] == "github"
    assert [c["id"] for c in issues["channels"]] == ["github_rest_issues"]
    assert issues["channels"][0]["optional_needs"] == "GITHUB_TOKEN"
