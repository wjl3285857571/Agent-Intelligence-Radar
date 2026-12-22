import json
import os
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


def test_registry_orders_session_channel_first_and_keeps_old_channel():
    registry = load_registry()
    spec = registry["actions"]["search_douyin"]
    assert spec == {
        "platform": "douyin",
        "kind": "discover",
        "channels": [
            {"id": "douyin_ego", "probe": "browser_login",
             "params": {"command_env": "AIR_BROWSER_CMD_DOUYIN",
                        "fallback_command_env": "AIR_BROWSER_CMD",
                        "min_interval_ms": 5000, "max_pages": 3,
                        "login_platform": "douyin"}},
            {"id": "douyin_browser", "probe": "browser_login",
             "params": {"command_env": "AIR_BROWSER_CMD_DOUYIN_BROWSER",
                        "fallback_command_env": "AIR_BROWSER_CMD_DOUYIN",
                        "min_interval_ms": 5000, "login_platform": "douyin"}},
            {"id": "keenable_search", "probe": "keenable_search",
             "cooldown_hours": 0.5,
             "params": {"platform": "douyin", "max_results": 10, "timeout_s": 15}},
        ],
    }
    # The sibling action keeps its exact shape plus keenable_search tail fallback.
    assert [c["id"] for c in registry["actions"]["search_xhs"]["channels"]] == ["xhs_browser", "keenable_search"]


@pytest.mark.parametrize("raw,expected", [
    ("3", 3), (3, 3), (10, 3), ("0", 1), (0, 1), ("abc", 2), (None, 2),
])
def test_max_pages_is_clamped_to_bridge_range(raw, expected):
    from air.discover.douyin_session import _max_pages
    assert _max_pages({"max_pages": raw}) == expected


def test_session_channel_forwards_clamped_max_pages_env(monkeypatch, tmp_path):
    env_file = tmp_path / "env_seen.txt"
    driver = tmp_path / "env_driver.py"
    driver.write_text(
        "import os, sys\n"
        "open(os.environ['AIR_DOUYIN_ENV_FILE'], 'w').write(os.environ.get('AIR_DOUYIN_MAX_PAGES', ''))\n"
        "import json\n"
        "sys.stdout.write(json.dumps({'results': [{'title': '条目', 'url': 'https://www.douyin.com/video/1'}], 'complete': True}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setenv("AIR_DOUYIN_ENV_FILE", str(env_file))

    from air.discover.site_search import discover_douyin
    candidates, dropped, channel = discover_douyin(
        "咖啡", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == "douyin_ego"
    assert len(candidates) == 1
    assert candidates[0].url == "https://www.douyin.com/video/1"
    assert env_file.read_text() == "3"  # clamped from the registry's max_pages


def test_session_failure_falls_back_to_douyin_browser(monkeypatch, tmp_path):
    state = tmp_path / "state.txt"
    state.write_text("0", encoding="utf-8")
    driver = tmp_path / "counting_driver.py"
    driver.write_text(
        "import json, os, sys, pathlib\n"
        "state = pathlib.Path(os.environ['AIR_DOUYIN_STATE'])\n"
        "n = int(state.read_text() or '0') + 1\n"
        "state.write_text(str(n))\n"
        "if n == 1:\n"
        "    sys.stdout.write(json.dumps({'error_class': 'UPSTREAM_BROKEN', 'reason': 'session_capture_empty'}))\n"
        "    sys.exit(2)\n"
        "sys.stdout.write(json.dumps({'results': [{'title': '兜底条目', 'url': 'https://www.douyin.com/video/2', 'author': '作者乙'}], 'complete': True}))\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    monkeypatch.setenv("AIR_DOUYIN_STATE", str(state))

    from air.discover.site_search import discover_douyin
    candidates, dropped, channel = discover_douyin(
        "咖啡", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == "douyin_browser"
    assert len(candidates) == 1
    assert candidates[0].title == "兜底条目"
    assert candidates[0].source_channel == "douyin_browser"


def test_session_channel_without_login_maps_to_need_credential(monkeypatch, tmp_path):
    driver = _driver(tmp_path, json.dumps(
        {"results": [], "login_required": True, "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].channel_id == "douyin_ego"


def test_session_channel_risk_control_maps_to_platform_blocked(monkeypatch, tmp_path):
    driver = _driver(tmp_path, json.dumps(
        {"results": [], "blocked": True, "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value


def test_session_channel_zero_captured_maps_to_empty_result(monkeypatch, tmp_path):
    driver = _driver(tmp_path, json.dumps({"results": [], "complete": True}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("无结果关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value


def test_bridge_zero_capture_error_maps_to_upstream_broken(monkeypatch, tmp_path):
    # The bridge reports a page load with zero captured search responses
    # (e.g. a CDN 502 page) as UPSTREAM_BROKEN, not as an empty result.
    driver = _driver(tmp_path, json.dumps(
        {"error_class": "UPSTREAM_BROKEN", "reason": "no_search_response_captured"}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].channel_id == "douyin_ego"


def test_session_channel_missing_complete_is_rejected(monkeypatch, tmp_path):
    driver = _driver(tmp_path, json.dumps(
        {"results": [{"title": "片段", "url": "https://www.douyin.com/video/1"}]}))
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(driver)]))
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].detail == "truncated_text"


def test_session_channel_without_bridge_is_need_config(monkeypatch, tmp_path):
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    from air.registry import AllChannelsFailed
    from air.discover.site_search import discover_douyin
    with pytest.raises(AllChannelsFailed) as caught:
        discover_douyin("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD" in caught.value.attempts[0].detail