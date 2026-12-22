"""卡E · X 关键词搜索 cookie 通道（直连 SearchTimeline GraphQL）。

全部离线：不触网、不读钥匙串真实值（凭据用 MemoryBackend / 直接注入 params）。
"""

import json
import urllib.error
from email.message import Message
from pathlib import Path

import pytest

from air.credentials import MemoryBackend
from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import AllChannelsFailed, load_registry

FIXTURES = Path(__file__).with_name("fixtures")
SESSION_COOKIE = "auth" + "_token"
CSRF_COOKIE = "ct" + "0"
QUERY_ID = "fixtureQueryId0000000000"


def _record(**cookies):
    base = {SESSION_COOKIE: "FULL-COOKIE-SESSION", CSRF_COOKIE: "FULL-COOKIE-CSRF"}
    base.update(cookies)
    return {"label": "fake", "cookies": base, "captured_at": "2026-11-30T00:00:00+00:00"}


def _fixture(name):
    return json.loads((FIXTURES / name).read_text())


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
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _store(monkeypatch, record):
    store = MemoryBackend()
    if record is not None:
        store.put("x", record)
    monkeypatch.setattr("air.registry.get_credential_store", lambda: store)
    return store


def _http(monkeypatch, payload=None, error=None):
    from air.discover import x_graphql_search as channel

    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request)
        if error is not None:
            raise error
        return _Response(payload)

    monkeypatch.setattr(channel.urllib.request, "urlopen", fake_urlopen)
    return calls


def _params(record=None, **extra):
    params = {"query_ids": {"SearchTimeline": QUERY_ID}, "min_interval_ms": 0,
              "max_per_minute": 60, "timeout_s": 5}
    if record is not None:
        params["credential"] = record
    params.update(extra)
    return params


# ------------------------------------------------------------------ registry

def test_registry_registers_the_cookie_channel_as_its_own_discover_action():
    registry = load_registry()
    spec = registry["actions"]["search_x_keyword_cookie"]
    assert spec["platform"] == "x"
    assert spec["kind"] == "discover"
    assert spec["channels"] == [{
        "id": "x_graphql_search",
        "probe": "x_auth_probe",
        "needs": "AIR_CRED_X",
        "params": {"endpoint": "https://x.com/i/api/graphql", "count": 20,
                   "min_interval_ms": 3000, "max_per_minute": 6, "timeout_s": 20},
    }]


def test_existing_x_chains_keep_their_exact_shape():
    """只做加法：既有 X 通道链一条都没被改动。"""
    registry = load_registry()
    assert [c["id"] for c in registry["actions"]["search_x_topic"]["channels"]] == [
        "x_topic_ego", "x_public_search"
    ]
    assert [c["id"] for c in registry["actions"]["search_x_timeline"]["channels"]] == ["x_timeline_browser"]
    assert registry["actions"]["check_x_credential"]["channels"][0]["id"] == "x_credential_probe"


# ------------------------------------------------------- credential absence

def test_missing_credential_record_is_need_credential_and_sends_nothing(monkeypatch, tmp_path):
    from air.discover.x_graphql_search import discover_x_keyword_cookie

    _store(monkeypatch, None)
    calls = _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    with pytest.raises(AllChannelsFailed) as caught:
        discover_x_keyword_cookie("AI agents", 5, health=HealthStore(tmp_path / "h.json"))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].channel_id == "x_graphql_search"
    assert calls == []          # 没凭据就不发请求，更不假空


def test_record_without_the_session_cookie_is_need_credential(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    record = {"label": "fake", "cookies": {CSRF_COOKIE: "CSRF-ONLY"},
              "captured_at": "2026-11-30T00:00:00+00:00"}
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(record), "AI agents")

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert str(caught.value) == "credential_incomplete"


def test_direct_call_without_an_injected_credential_is_need_credential(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(), "AI agents")

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert str(caught.value) == "credential_missing"


# --------------------------------------------------- upstream auth rejection

def _http_error(code):
    return urllib.error.HTTPError("https://x.com/i/api/graphql/x/SearchTimeline",
                                  code, "rejected", Message(), None)


@pytest.mark.parametrize("code,detail", [(401, "credential_expired"),
                                        (403, "credential_rejected")])
def test_expired_or_rejected_cookie_is_need_credential(monkeypatch, code, detail):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, error=_http_error(code))
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert str(caught.value) == detail


def test_chain_reports_need_credential_when_upstream_rejects_the_cookie(monkeypatch, tmp_path):
    from air.discover.x_graphql_search import discover_x_keyword_cookie

    _store(monkeypatch, _record())
    monkeypatch.setenv("AIR_X_QUERY_IDS", json.dumps({"SearchTimeline": QUERY_ID}))
    _http(monkeypatch, error=_http_error(403))
    with pytest.raises(AllChannelsFailed) as caught:
        discover_x_keyword_cookie("AI agents", 5, health=HealthStore(tmp_path / "h.json"))

    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_429_is_rate_limited_and_5xx_is_upstream_broken(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, error=_http_error(429))
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")
    assert caught.value.error_class == ErrorClass.RATE_LIMITED.value

    _http(monkeypatch, error=_http_error(503))
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


# ------------------------------------------------------------- query id gate

def test_missing_query_id_is_upstream_broken_and_sends_nothing(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    calls = _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    monkeypatch.delenv("AIR_X_QUERY_IDS", raising=False)
    params = _params(_record())
    params.pop("query_ids")
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(params, "AI agents")

    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert str(caught.value) == "query_id_unavailable"
    assert calls == []          # 没有 operationId 就不猜、不发请求


def test_query_id_falls_back_to_the_environment(monkeypatch):
    from air.discover.x_graphql_search import _search

    monkeypatch.setenv("AIR_X_QUERY_IDS", json.dumps({"SearchTimeline": QUERY_ID}))
    calls = _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    params = _params(_record())
    params.pop("query_ids")
    rows = _search(params, "AI agents")

    assert rows
    assert f"/graphql/{QUERY_ID}/SearchTimeline" in calls[0].full_url


# ------------------------------------------------------------- happy path

def test_normal_payload_parses_into_candidates(monkeypatch, tmp_path):
    from air.discover.x_graphql_search import discover_x_keyword_cookie

    _store(monkeypatch, _record(**{"a" + "1": "AAA"}))
    monkeypatch.setenv("AIR_X_QUERY_IDS", json.dumps({"SearchTimeline": QUERY_ID}))
    calls = _http(monkeypatch, payload=_fixture("x_search_page1.json"))
    candidates, dropped, channel = discover_x_keyword_cookie(
        "AI agents", 20, health=HealthStore(tmp_path / "h.json"))

    assert channel == "x_graphql_search"
    assert dropped == {}
    assert len(candidates) == 20
    first = candidates[0]
    assert first.platform == "x"
    assert first.source_channel == "x_graphql_search"
    assert first.query == "AI agents"
    assert first.url == "https://x.com/vectorstore/status/2127423205627646133"
    assert first.metrics["tweet_id"] == "2127423205627646133"

    request = calls[0]
    assert "/i/api/graphql/" + QUERY_ID + "/SearchTimeline" in request.full_url
    assert "variables=" in request.full_url and "rawQuery" in request.full_url
    # 整组 cookie 都带上，csrf 单列成头；不打印值，只验存在。
    assert "FULL-COOKIE-SESSION" in request.headers["Cookie"]
    assert "AAA" in request.headers["Cookie"]
    assert request.headers["X-csrf-token"] == "FULL-COOKIE-CSRF"


def test_graphql_errors_payload_is_upstream_broken(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, payload={"errors": [{"message": "nope"}]})
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert str(caught.value) == "graphql_error"


def test_unrecognised_payload_shape_is_upstream_broken(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    _http(monkeypatch, payload={"data": {"something_else": {}}})
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")
    assert str(caught.value) == "invalid_search_response"


def test_well_formed_payload_with_no_tweets_is_empty_result(monkeypatch):
    from air.discover.x_graphql_search import XGraphQLSearchError, _search

    empty = {"data": {"search_by_raw_query": {"search_timeline": {"timeline": {
        "instructions": [{"type": "TimelineAddEntries", "entries": []}]}}}}}
    _http(monkeypatch, payload=empty)
    with pytest.raises(XGraphQLSearchError) as caught:
        _search(_params(_record()), "AI agents")
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value
    assert str(caught.value) == "no_results"
