"""B1：微博详情通道 fetch_weibo / weibo_detail — 补上列表 JSON 截断的长文。

离线：桥子进程被一个假 driver 换掉（与 test_weibo_guest / test_zhihu_guest
同一套做法），不触网、不读 cookie。
"""

import json
import shlex
import sys

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry

STATUS_URL = "https://m.weibo.cn/status/5369577099496172"

# 详情页实际会命中的两条响应里的字段（桥把最长文本挑出来交给 AIR）。
_FULL_TEXT = (
    "番禺一家咖啡小店，在一个没什么人气气的产业园二楼，七拐八绕才找到地方。"
    "进门时，坐吧台的几个客人一直问，你们怎么找到这里的？其实……只是离我们住的地方近罢了。"
    "老板自己烘豆，自己手冲，就用这么个电水壶，而且一次冲30克粉。"
)

_SUCCESS_PAYLOAD = {
    "kind": "status",
    "id": "5369577099496172",
    "url": "https://m.weibo.cn/detail/5369577099496172",
    "title": _FULL_TEXT[:200],
    "author": "陈晓卿",
    "text": _FULL_TEXT,
    "text_source": "detail_response",
    "published_at": "2026-11-26T10:53:25.000Z",
    "login_required": False,
    "blocked": False,
    "truncated": False,
    "complete": True,
    "captured": 2,
}


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _driver(tmp_path, output, exit_code=0):
    driver = tmp_path / "weibo_detail_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({json.dumps(output, ensure_ascii=False)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _fetch_with(monkeypatch, tmp_path, payload, exit_code=0, params=None):
    driver = _driver(tmp_path, payload, exit_code)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.fetch.weibo import fetch_weibo_detail
    return fetch_weibo_detail(STATUS_URL, params or {})


def test_registry_grows_a_weibo_fetch_action_with_detail_first():
    registry = load_registry()
    channels = registry["actions"]["fetch_weibo"]["channels"]
    assert [channel["id"] for channel in channels] == ["weibo_detail", "weibo_http"]
    assert channels[0]["params"]["command_env"] == "AIR_BROWSER_CMD_WEIBO_DETAIL"
    assert channels[0]["params"]["fallback_command_env"] == "AIR_BROWSER_CMD"
    # 纯 HTTP 只是兜底，必须排在详情通道之后。
    assert channels[1].get("probe") == "weibo_http_status"


@pytest.mark.parametrize("value,expected", [
    ("https://m.weibo.cn/status/5369577099496172", "status"),
    ("https://m.weibo.cn/detail/5369577099496172", "status"),
    ("https://m.weibo.cn/status/", None),
    ("https://weibo.com/1234567890/Nxyz", None),
    ("https://m.weibo.cn/u/1234567890", None),
    ("not a url", None),
])
def test_kind_for_input_accepts_only_mobile_status_pages(value, expected):
    from air.fetch.weibo import kind_for_input
    assert kind_for_input(value) == expected


def test_detail_fetch_returns_the_full_text(monkeypatch, tmp_path):
    result = _fetch_with(monkeypatch, tmp_path, _SUCCESS_PAYLOAD)
    assert result["kind"] == "status"
    assert result["text"] == _FULL_TEXT
    assert result["text_source"] == "detail_response"
    assert result["author"] == "陈晓卿"
    assert result["channel"] == "weibo_detail"
    # B6 口径：published_at 也统一成 UTC ISO。
    assert result["published_at"] == "2026-11-26T10:53:25Z"
    assert result["captured"] == 2
    assert result["fetched_at"].endswith("Z")


def test_a_login_wall_maps_to_need_credential(monkeypatch, tmp_path):
    from air.fetch.weibo import WeiboError
    payload = {"error_class": "NEED_CREDENTIAL", "reason": "login_wall"}
    with pytest.raises(WeiboError) as caught:
        _fetch_with(monkeypatch, tmp_path, payload)
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value


def test_a_captured_free_page_maps_to_upstream_broken(monkeypatch, tmp_path):
    from air.fetch.weibo import WeiboError
    payload = {"error_class": "UPSTREAM_BROKEN", "reason": "no_detail_response_captured"}
    with pytest.raises(WeiboError) as caught:
        _fetch_with(monkeypatch, tmp_path, payload)
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value


def test_an_empty_body_is_empty_result_not_a_fabricated_text(monkeypatch, tmp_path):
    from air.fetch.weibo import WeiboError
    payload = dict(_SUCCESS_PAYLOAD, text="  ")
    with pytest.raises(WeiboError) as caught:
        _fetch_with(monkeypatch, tmp_path, payload)
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_the_http_fallback_reports_it_is_not_the_full_text(monkeypatch):
    from air.fetch import weibo

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def geturl(self):
            return STATUS_URL

        def read(self):
            return "<html><body><div>服务端渲染的壳文本</div></body></html>".encode("utf-8")

    monkeypatch.setattr(weibo.urllib.request, "urlopen", lambda request, timeout: _Response())
    result = weibo.fetch_weibo_http(STATUS_URL)
    assert result["text"] == "服务端渲染的壳文本"
    assert result["text_source"] == "http_fallback"
    assert result["channel"] == "weibo_http"


def test_the_http_fallback_reports_the_sina_visitor_wall_as_needing_a_credential(monkeypatch):
    """游客态被 Sina 访客系统挡住时是 NEED_CREDENTIAL，不能把墙当正文返回。"""
    from air.fetch import weibo

    class _Response:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def geturl(self):
            return "https://passport.weibo.com/visitor/visitor?entry=miniblog"

        def read(self):
            return ("<html><head><title>Sina Visitor System</title></head>"
                    "<body>visitor/visitor</body></html>").encode("utf-8")

    monkeypatch.setattr(weibo.urllib.request, "urlopen", lambda request, timeout: _Response())
    with pytest.raises(weibo.WeiboError) as excinfo:
        weibo.fetch_weibo_http(STATUS_URL)
    assert excinfo.value.error_class == "NEED_CREDENTIAL"
    assert "visitor" in str(excinfo.value)


def test_the_pipeline_routes_a_weibo_candidate_through_the_detail_channel(monkeypatch, tmp_path):
    from air import pipeline

    driver = _driver(tmp_path, _SUCCESS_PAYLOAD)
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setenv("AIR_HEALTH_PATH", str(tmp_path / "health.json"))

    candidates, _dropped, _channel = pipeline._url_direct_candidates("weibo", "", STATUS_URL)
    fetched = pipeline.fetch_candidate(candidates[0], health=HealthStore(tmp_path / "h.json"))

    assert fetched["channel"] == "weibo_detail"
    assert fetched["text"] == _FULL_TEXT
    assert fetched["title"] == _SUCCESS_PAYLOAD["title"]
    assert fetched["complete"] is True
