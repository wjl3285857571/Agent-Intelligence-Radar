import json
import urllib.error

import pytest

from air.errors import ErrorClass
from air.fetch import v2ex
from air.fetch.v2ex import (V2exError, fetch_v2ex, fetch_v2ex_node,
                            fetch_v2ex_node_via_proxy, fetch_v2ex_via_proxy,
                            kind_for_input)


HOT_JSON = [{
    "title": "热门主题一",
    "url": "https://www.v2ex.com/t/100",
    "replies": 7,
    "created": 1796000000,
    "member": {"username": "alice"},
    "node": {"name": "python", "title": "Python"},
}]

TOPIC_JSON = [{
    "title": "测试主题标题",
    "url": "https://www.v2ex.com/t/100",
    "content": "正文内容",
    "replies": 2,
    "created": 1796000000,
    "member": {"username": "bob"},
}]

REPLIES_JSON = [
    {"content": "回复一", "created": 1796000100, "member": {"username": "carol"}},
    {"content": "回复二", "created": 1796000200, "member": {"username": "dave"}},
]


def _jina_page(payload):
    return ("Title: \n\nURL Source: https://www.v2ex.com/api/topics/hot.json\n\n"
            "Markdown Content:\n" + json.dumps(payload, ensure_ascii=False))


class _Response:
    def __init__(self, text):
        self._text = text.encode()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self):
        return self._text


def _stub_proxy(monkeypatch, pages):
    """Queue fake proxy responses; record the full proxied URL per request."""
    calls = []

    def fake_urlopen(request, timeout):
        calls.append(request.full_url)
        return _Response(pages.pop(0))

    monkeypatch.setattr(v2ex.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(v2ex, "_limiter_for", lambda params: v2ex._RateLimiter(0))
    return calls


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    monkeypatch.delenv("AIR_V2EX_PROXY", raising=False)


def test_kind_for_input_routes_hot_and_topic():
    assert kind_for_input("hot") == "hot"
    assert kind_for_input(" https://www.v2ex.com/api/topics/hot.json ") == "hot"
    assert kind_for_input("https://www.v2ex.com/t/123456") == "topic"
    assert kind_for_input("https://www.v2ex.com/go/life") == "node"
    assert kind_for_input("https://example.com/t/1") is None
    assert kind_for_input("") is None


def test_kind_for_input_routes_bare_node_names():
    assert kind_for_input("python") == "node"
    assert kind_for_input(" qna ") == "node"
    assert kind_for_input("https://www.v2ex.com/go/python/") == "node"
    assert kind_for_input("https://www.v2ex.com/member/alice") is None
    assert kind_for_input("not a node/name") is None


def test_fetch_v2ex_hot_parses_structured_fields(monkeypatch):
    calls = _stub_proxy(monkeypatch, [_jina_page(HOT_JSON)])
    result = fetch_v2ex_via_proxy("hot")
    assert result["kind"] == "hot"
    topic = result["topics"][0]
    assert topic["title"] == "热门主题一"
    assert topic["url"] == "https://www.v2ex.com/t/100"
    assert topic["node"] == "python"
    assert topic["replies"] == 7
    assert topic["author"] == "alice"
    assert topic["created_at"] == "2026-11-30T00:53:20+00:00"
    # 默认代理是 r.jina.ai，且目标 URL 原样拼在代理路径后
    assert calls[0] == "https://r.jina.ai/https://www.v2ex.com/api/topics/hot.json"


def test_fetch_v2ex_topic_includes_replies(monkeypatch):
    calls = _stub_proxy(monkeypatch, [
        _jina_page(TOPIC_JSON), _jina_page(REPLIES_JSON)])
    result = fetch_v2ex_via_proxy("https://www.v2ex.com/t/100", params={"max_replies": 20})
    assert result["kind"] == "topic"
    assert result["title"] == "测试主题标题"
    assert result["author"] == "bob"
    assert result["content"] == "正文内容"
    assert result["reply_count"] == 2
    assert result["replies"][0] == {"author": "carol", "content": "回复一",
                                    "created_at": "2026-11-30T00:55:00+00:00"}
    assert calls[0].endswith("/api/topics/show.json?id=100")
    assert calls[1].endswith("/api/replies/show.json?topic_id=100")


def test_fetch_v2ex_respects_proxy_env(monkeypatch):
    monkeypatch.setenv("AIR_V2EX_PROXY", "https://proxy.example/")
    calls = _stub_proxy(monkeypatch, [_jina_page(HOT_JSON)])
    fetch_v2ex_via_proxy("hot")
    assert calls[0].startswith("https://proxy.example/https://www.v2ex.com/")


def test_challenge_page_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, ["Just a moment... Enable JavaScript and cookies to continue"])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_via_proxy("hot")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_bad_json_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, ["<html>not json at all</html>"])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_via_proxy("hot")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_jina_envelope_without_json_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, ["Markdown Content:\nnot json either"])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_via_proxy("hot")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_empty_hot_list_is_empty_result(monkeypatch):
    _stub_proxy(monkeypatch, [_jina_page([])])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_via_proxy("hot")
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_empty_topic_payload_is_empty_result(monkeypatch):
    _stub_proxy(monkeypatch, [_jina_page([]), _jina_page([])])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_via_proxy("https://www.v2ex.com/t/100")
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_non_v2ex_input_is_input_error():
    with pytest.raises(ValueError):
        fetch_v2ex("https://example.com/t/1")
    with pytest.raises(ValueError):
        fetch_v2ex("https://www.v2ex.com/member/alice")


def test_rate_limiter_waits_for_min_interval(monkeypatch):
    limiter = v2ex._RateLimiter(min_interval_ms=3000)
    now = [10.0]
    sleeps = []
    monkeypatch.setattr(v2ex, "_clock", lambda: now[0])
    monkeypatch.setattr(v2ex, "_sleep", lambda seconds: sleeps.append(seconds))
    limiter.reserve()
    assert sleeps == []
    now[0] = 10.5
    limiter.reserve()
    assert sleeps == [2.5]


def test_registry_puts_the_direct_api_first_and_keeps_the_proxy_as_fallback():
    from air.registry import load_registry

    action = load_registry()["actions"]["fetch_v2ex"]
    assert action["platform"] == "v2ex"
    assert action["kind"] == "fetch"
    channels = action["channels"]
    assert [channel["id"] for channel in channels] == ["v2ex_direct", "v2ex_proxy"]
    assert channels[0]["probe"] == "v2ex_hot"
    assert channels[0]["params"]["min_interval_ms"] == 3000
    assert channels[1]["params"]["proxy_env"] == "AIR_V2EX_PROXY"


# ------------------------------------------------- B7 直连主路（2026-12-02 实测）

def test_direct_fetch_reads_the_official_api(monkeypatch):
    """直连主路：目标是 v2ex.com 官方 API 本身，不再经过 r.jina.ai。"""
    calls = _stub_proxy(monkeypatch, [json.dumps(HOT_JSON, ensure_ascii=False)])
    result = fetch_v2ex("hot")

    assert result["kind"] == "hot"
    assert result["topics"][0]["title"] == "热门主题一"
    assert calls[0] == "https://www.v2ex.com/api/topics/hot.json"
    assert "r.jina.ai" not in calls[0]


def test_direct_topic_fetch_hits_both_official_endpoints(monkeypatch):
    calls = _stub_proxy(monkeypatch, [
        json.dumps(TOPIC_JSON, ensure_ascii=False),
        json.dumps(REPLIES_JSON, ensure_ascii=False),
    ])
    result = fetch_v2ex("https://www.v2ex.com/t/100")

    assert result["kind"] == "topic"
    assert result["title"] == "测试主题标题"
    assert calls == ["https://www.v2ex.com/api/topics/show.json?id=100",
                     "https://www.v2ex.com/api/replies/show.json?topic_id=100"]


def test_a_direct_challenge_page_fails_so_the_chain_can_fall_back(monkeypatch):
    _stub_proxy(monkeypatch, ["Just a moment... challenge-platform"])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex("hot")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_the_chain_falls_back_to_the_proxy_when_direct_is_challenged(monkeypatch, tmp_path):
    """直连被挑战 → 注册表链自动落回代理通道（不需要调用方写兜底逻辑）。"""
    from air import pipeline
    from air.health import HealthStore
    from air.registry import run_chain

    def challenged(url, timeout):
        raise V2exError("proxy returned a Cloudflare challenge page", "UPSTREAM_BROKEN")

    monkeypatch.setattr(v2ex, "_direct_get", challenged)
    monkeypatch.setattr(v2ex.urllib.request, "urlopen",
                        lambda request, timeout: _Response(_jina_page(HOT_JSON)))
    monkeypatch.setattr(v2ex, "_limiter_for", lambda params: v2ex._RateLimiter(0))

    outcome = run_chain("fetch_v2ex", pipeline._v2ex_channels("hot"),
                        health=HealthStore(tmp_path / "health.json"))

    assert outcome.used_channel == "v2ex_proxy"
    assert outcome.value["kind"] == "hot"


# ------------------------------------------------- 节点浏览（2026-12-06 卡 A-4）

NODE_JSON = {
    "id": 90,
    "name": "python",
    "title": "Python",
    "url": "https://www.v2ex.com/go/python",
    "topics": 16297,
    "header": "这里讨论各种 Python 语言编程话题",
    "avatar_normal": "https://cdn.v2ex.com/navatar/8613/985e/90_normal.png",
}

NODE_TOPICS_JSON = [{
    "title": "节点主题一",
    "url": "https://www.v2ex.com/t/900",
    "replies": 3,
    "created": 1796000000,
    "member": {"username": "erin"},
    "node": {"name": "python", "title": "Python"},
}]


def test_node_fetch_hits_the_two_official_endpoints(monkeypatch):
    calls = _stub_proxy(monkeypatch, [
        json.dumps(NODE_JSON, ensure_ascii=False),
        json.dumps(NODE_TOPICS_JSON, ensure_ascii=False),
    ])
    result = fetch_v2ex_node("https://www.v2ex.com/go/python")

    assert result["kind"] == "node"
    assert result["node"] == {
        "name": "python",
        "title": "Python",
        "url": "https://www.v2ex.com/go/python",
        "header": "这里讨论各种 Python 语言编程话题",
        "topics_count": 16297,
        "avatar": "https://cdn.v2ex.com/navatar/8613/985e/90_normal.png",
    }
    assert result["topics_url"] == (
        "https://www.v2ex.com/api/topics/show.json?node_name=python")
    topic = result["topics"][0]
    assert topic["title"] == "节点主题一"
    assert topic["url"] == "https://www.v2ex.com/t/900"
    assert topic["node"] == "python"
    assert topic["replies"] == 3
    assert topic["author"] == "erin"
    assert topic["created_at"] == "2026-11-30T00:53:20+00:00"
    assert calls == [
        "https://www.v2ex.com/api/nodes/show.json?name=python",
        "https://www.v2ex.com/api/topics/show.json?node_name=python",
    ]


def test_node_fetch_accepts_a_bare_node_name(monkeypatch):
    calls = _stub_proxy(monkeypatch, [
        json.dumps(NODE_JSON, ensure_ascii=False),
        json.dumps(NODE_TOPICS_JSON, ensure_ascii=False),
    ])
    result = fetch_v2ex_node("python")
    assert result["node"]["name"] == "python"
    assert calls[0].endswith("nodes/show.json?name=python")


def test_node_fetch_goes_through_the_proxy_transport(monkeypatch):
    calls = _stub_proxy(monkeypatch, [
        _jina_page(NODE_JSON), _jina_page(NODE_TOPICS_JSON)])
    result = fetch_v2ex_node_via_proxy("qna")
    assert result["kind"] == "node"
    assert calls == [
        "https://r.jina.ai/https://www.v2ex.com/api/nodes/show.json?name=qna",
        "https://r.jina.ai/https://www.v2ex.com/api/topics/show.json?node_name=qna",
    ]


def test_node_with_no_topics_is_empty_result(monkeypatch):
    _stub_proxy(monkeypatch, [json.dumps(NODE_JSON), json.dumps([])])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_node("python")
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_node_payload_without_a_name_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, [json.dumps({"title": "Python"}),
                              json.dumps(NODE_TOPICS_JSON)])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_node("python")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_node_topic_missing_title_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, [json.dumps(NODE_JSON),
                              json.dumps([{"url": "https://www.v2ex.com/t/1"}])])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_node("python")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_node_challenge_page_is_upstream_broken(monkeypatch):
    _stub_proxy(monkeypatch, ["Just a moment... challenge-platform"])
    with pytest.raises(V2exError) as caught:
        fetch_v2ex_node("python")
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_node_entry_points_reject_non_node_input():
    with pytest.raises(ValueError):
        fetch_v2ex_node("hot")
    with pytest.raises(ValueError):
        fetch_v2ex_node("https://www.v2ex.com/t/100")
    with pytest.raises(ValueError):
        fetch_v2ex_node_via_proxy("https://example.com/go/python")


def test_registry_registers_the_node_action_with_the_same_two_transports():
    from air.registry import load_registry

    action = load_registry()["actions"]["fetch_v2ex_node"]
    assert action["platform"] == "v2ex"
    assert action["kind"] == "fetch"
    channels = action["channels"]
    assert [channel["id"] for channel in channels] == ["v2ex_direct", "v2ex_proxy"]
    assert [channel["probe"] for channel in channels] == ["v2ex_node", "v2ex_proxy_node"]
    assert channels[0]["params"]["min_interval_ms"] == 3000
    assert channels[1]["params"]["proxy_env"] == "AIR_V2EX_PROXY"


def test_pipeline_route_sends_node_inputs_to_the_node_action():
    from air.pipeline import FETCH_ROUTES

    for value in ("https://www.v2ex.com/go/python", "python"):
        route = next(route for route in FETCH_ROUTES if route["matches"](value))
        assert route["kind"] == "v2ex_node"
        assert route["action"] == "fetch_v2ex_node"
    # 既有的 hot / topic 路由不变
    for value in ("hot", "https://www.v2ex.com/t/100"):
        assert next(route["kind"] for route in FETCH_ROUTES
                    if route["matches"](value)) == "v2ex"


def test_the_node_chain_falls_back_to_the_proxy(monkeypatch, tmp_path):
    from air import pipeline
    from air.health import HealthStore
    from air.registry import run_chain

    def challenged(url, timeout):
        raise V2exError("proxy returned a Cloudflare challenge page", "UPSTREAM_BROKEN")

    monkeypatch.setattr(v2ex, "_direct_get", challenged)
    monkeypatch.setattr(v2ex.urllib.request, "urlopen", lambda request, timeout: _Response(
        _jina_page(NODE_JSON if "nodes/show" in request.full_url else NODE_TOPICS_JSON)))
    monkeypatch.setattr(v2ex, "_limiter_for", lambda params: v2ex._RateLimiter(0))

    outcome = run_chain("fetch_v2ex_node", pipeline._v2ex_node_channels("python"),
                        health=HealthStore(tmp_path / "health.json"))

    assert outcome.used_channel == "v2ex_proxy"
    assert outcome.value["kind"] == "node"
    assert outcome.value["topics"][0]["title"] == "节点主题一"
