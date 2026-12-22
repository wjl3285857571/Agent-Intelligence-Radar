"""百度贴吧发现通道（search_tieba）的离线用例。

全部离线：HTTP 层用 ``_get_payload`` 注入顶替，不发任何真实请求。
真实样本实跑记录见 ``docs/evidence/tieba-runs-20261206.json`` 与
``docs/channel-status.md`` §L。
"""

import pytest

from air.errors import ErrorClass
from air.registry import AllChannelsFailed, load_registry

TID = "11253648576"


def _payload(rows=None):
    return {
        "no": 0,
        "error": "success",
        "data": {
            "has_more": 1,
            "current_page": 0,
            "post_list": rows if rows is not None else [{
                "tid": TID,
                "pid": 154208664785,
                "title": "求三千元左右手机推荐",
                "content": "我妈荣耀50Pro五年了，后置摄像坏了都舍不得换。",
                "create_time": 1796280763,
                "post_num": 36,
                "like_num": 2,
                "forum_name": "手机",
                "forum_id": 153,
                "user": {"user_name": "混饭吃v个22", "show_nickname": "混饭吃v个22"},
            }],
        },
    }


@pytest.fixture
def fake_payload(monkeypatch):
    """把 HTTP 层换成给定 payload（默认一条真实形状的搜索行）。"""
    from air.discover import tieba

    state = {"payload": _payload(), "urls": []}

    def _fake(url, timeout):
        state["urls"].append(url)
        payload = state["payload"]
        if isinstance(payload, Exception):
            raise payload
        return payload

    monkeypatch.setattr(tieba, "_get_payload", _fake)
    # 限流器真的会 sleep 3 秒；用例里换成不睡的实现，避免 11 条用例跑 20 秒。
    monkeypatch.setattr(tieba, "_sleep", lambda seconds: None)
    monkeypatch.setattr(tieba, "_limiter", None)
    return state


# ---------------------------------------------------------------- 注册表


def test_registry_declares_search_tieba():
    registry = load_registry()
    declared = registry["actions"]["search_tieba"]
    assert declared["platform"] == "tieba"
    assert declared["kind"] == "discover"
    assert [item["id"] for item in declared["channels"]] == ["tieba_search", "keenable_search"]
    assert declared["channels"][0]["probe"] == "tieba_search"


def test_tieba_is_a_fetchable_platform_in_the_registry():
    from air.fetchability import platform_fetchability

    assert platform_fetchability("tieba") == "ok"


# ---------------------------------------------------------------- 搜索


def test_search_builds_the_mobile_json_url(fake_payload):
    from air.discover.tieba import search_tieba

    search_tieba("手机 推荐", 3)
    assert fake_payload["urls"] == [
        "https://tieba.baidu.com/mo/q/search/thread?word=%E6%89%8B%E6%9C%BA+%E6%8E%A8%E8%8D%90&pn=0"]


def test_search_returns_structured_candidates(fake_payload):
    from air.discover.tieba import search_tieba

    candidates, dropped, channel = search_tieba("手机", 5)
    assert channel == "tieba_search"
    assert dropped == {}
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.platform == "tieba"
    assert candidate.title == "求三千元左右手机推荐"
    assert candidate.url == f"https://tieba.baidu.com/p/{TID}"
    assert candidate.canonical_url == f"https://tieba.baidu.com/p/{TID}"
    assert candidate.author == "混饭吃v个22"
    assert candidate.published_at == "2026-12-03T06:52:43Z"
    assert candidate.metrics == {"reply_count": 36, "like_count": 2}
    assert candidate.fetchability == "ok"
    assert candidate.source_channel == "tieba_search"
    assert candidate.query == "手机"


def test_search_dedupes_the_same_thread(fake_payload):
    from air.discover.tieba import search_tieba

    row = _payload()["data"]["post_list"][0]
    fake_payload["payload"] = _payload([row, dict(row, pid=1)])
    candidates, dropped, _ = search_tieba("手机", 5)
    assert len(candidates) == 1
    assert dropped == {"duplicate": 1}


def test_search_limits_the_result_count(fake_payload):
    from air.discover.tieba import search_tieba

    rows = [_payload()["data"]["post_list"][0] for _ in range(3)]
    rows = [dict(row, tid=str(index)) for index, row in enumerate(rows)]
    fake_payload["payload"] = _payload(rows)
    candidates, _, _ = search_tieba("手机", 2)
    assert [candidate.url for candidate in candidates] == [
        "https://tieba.baidu.com/p/0", "https://tieba.baidu.com/p/1"]


def test_empty_post_list_is_empty_result_not_a_blank_success(fake_payload):
    from air.discover.tieba import search_tieba

    fake_payload["payload"] = _payload([])
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_tieba("手机", 5)
    assert excinfo.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_param_error_is_upstream_broken(fake_payload):
    """``no=210009 / param error``：接口契约变了，不是「搜不到」。"""
    from air.discover.tieba import search_tieba

    fake_payload["payload"] = {"no": 210009, "error": "param error", "data": {}}
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_tieba("手机", 5)
    assert excinfo.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_risk_control_page_maps_to_platform_blocked(fake_payload):
    from air.discover.tieba import TiebaError, search_tieba

    fake_payload["payload"] = TiebaError(
        "tieba search blocked by risk control (HTTP 403, 百度安全验证)",
        ErrorClass.PLATFORM_BLOCKED)
    with pytest.raises(AllChannelsFailed) as excinfo:
        search_tieba("手机", 5)
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_non_json_risk_page_body_is_platform_blocked(monkeypatch):
    """HTTP 200 + HTML 风控页（不是 JSON）也要落 PLATFORM_BLOCKED。"""
    from air.discover import tieba

    monkeypatch.setattr(
        tieba, "http_json",
        lambda *args, **kwargs: "<html><title>百度安全验证</title></html>")
    with pytest.raises(tieba.TiebaError) as excinfo:
        tieba._get_payload("https://tieba.baidu.com/mo/q/search/thread?word=x", 10)
    assert excinfo.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_search_rejects_a_blank_query_before_any_request(fake_payload):
    from air.discover.tieba import search_tieba

    with pytest.raises(ValueError):
        search_tieba("   ", 5)
    assert fake_payload["urls"] == []
