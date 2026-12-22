import json
import shlex
import sys

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import load_registry


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _driver(tmp_path, output, exit_code=0):
    driver = tmp_path / "session_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({str(output)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def test_registry_adds_weibo_guest_channel_and_keeps_siblings():
    registry = load_registry()
    spec = registry["actions"]["search_weibo"]
    assert spec["platform"] == "weibo"
    assert spec["kind"] == "discover"
    assert [c["id"] for c in spec["channels"]] == ["weibo_visitor_http", "weibo_guest", "keenable_search"]
    assert spec["channels"][1] == {
        "id": "weibo_guest", "probe": "bridge_command",
        "params": {"command_env": "AIR_BROWSER_CMD_WEIBO_GUEST",
                   "fallback_command_env": "AIR_BROWSER_CMD",
                   "min_interval_ms": 5000, "max_pages": 2},
    }
    # Sibling discover actions added earlier keep their exact shape plus keenable_search tail fallback.
    assert [c["id"] for c in registry["actions"]["search_xhs"]["channels"]] == ["xhs_browser", "keenable_search"]
    assert [c["id"] for c in registry["actions"]["search_douyin"]["channels"]] == \
        ["douyin_ego", "douyin_browser", "keenable_search"]


def test_search_url_encodes_containerid_for_guest_search():
    from air.discover.weibo import _search_url
    url = _search_url("咖啡")
    assert url.startswith("https://m.weibo.cn/search?")
    assert "containerid=100103type%3D1%26q%3D%E5%92%96%E5%95%A1" in url
    assert "page_type=searchall" in url


@pytest.mark.parametrize("raw,expected", [
    ("3", 3), (3, 3), (10, 3), ("0", 1), (0, 1), ("abc", 2), (None, 2),
])
def test_max_pages_is_clamped_to_bridge_range(raw, expected):
    from air.discover.weibo import _max_pages
    assert _max_pages({"max_pages": raw}) == expected


def _disable_visitor(monkeypatch):
    from air.discover import weibo_visitor

    def _skip(query, params=None):
        raise weibo_visitor.WeiboVisitorError(ErrorClass.NEED_CONFIG, "visitor disabled in bridge test")

    monkeypatch.setattr(weibo_visitor, "search_weibo_visitor", _skip)


def test_guest_channel_forwards_clamped_max_pages_env(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    env_file = tmp_path / "env_seen.txt"
    driver = tmp_path / "env_driver.py"
    driver.write_text(
        "import os, sys\n"
        "open(os.environ['AIR_WEIBO_ENV_FILE'], 'w').write(os.environ.get('AIR_WEIBO_MAX_PAGES', ''))\n"
        "import json\n"
        "sys.stdout.write(json.dumps({'results': [{'title': '条目', 'url': 'https://m.weibo.cn/status/1'}], 'complete': True}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setenv("AIR_WEIBO_ENV_FILE", str(env_file))

    from air.discover.site_search import discover_weibo
    candidates, dropped, channel = discover_weibo(
        "咖啡", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == "weibo_guest"
    assert len(candidates) == 1
    assert candidates[0].url == "https://m.weibo.cn/status/1"
    assert env_file.read_text() == "2"  # clamped from the registry's max_pages


def test_guest_channel_without_login_wall_maps_to_need_credential(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    driver = _driver(tmp_path, json.dumps(
        {"results": [], "login_required": True, "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[-1].channel_id == "weibo_guest"


def test_guest_channel_risk_control_maps_to_platform_blocked(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    driver = _driver(tmp_path, json.dumps(
        {"results": [], "blocked": True, "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_guest_channel_zero_cards_maps_to_empty_result(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    # The bridge captured the search JSON but it parsed no mblog card and the
    # DOM fallback found nothing: a legitimate empty result page.
    driver = _driver(tmp_path, json.dumps({"results": [], "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("无结果关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_bridge_zero_capture_error_maps_to_upstream_broken(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    # The bridge reports a page load with zero captured search responses
    # (e.g. a CDN edge error) as UPSTREAM_BROKEN, not as an empty result.
    driver = _driver(tmp_path, json.dumps(
        {"error_class": "UPSTREAM_BROKEN", "reason": "no_search_response_captured"}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[-1].channel_id == "weibo_guest"


def test_guest_channel_missing_complete_is_rejected(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    driver = _driver(tmp_path, json.dumps(
        {"results": [{"title": "片段", "url": "https://m.weibo.cn/status/1"}]}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[-1].detail == "truncated_text"


def test_guest_channel_without_bridge_is_need_config(monkeypatch, tmp_path):
    _disable_visitor(monkeypatch)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_weibo
    with pytest.raises(AllChannelsFailed) as caught:
        discover_weibo("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    # 没配桥 = 缺配置，不是通道坏了；detail 点名变量名。
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD" in caught.value.attempts[-1].detail
