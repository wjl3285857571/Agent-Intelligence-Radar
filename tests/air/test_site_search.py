import json
import shlex
import sys

import pytest

from air.errors import ErrorClass
from air.health import HealthStore
from air.registry import AllChannelsFailed, load_registry


SPEC = {
    "search_douyin": {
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
    },
    "search_xhs": {
        "platform": "xiaohongshu",
        "kind": "discover",
        "channels": [
            {"id": "xhs_browser", "probe": "browser_login",
             "params": {"command_env": "AIR_BROWSER_CMD_XHS",
                        "fallback_command_env": "AIR_BROWSER_CMD",
                        "min_interval_ms": 5000,
                        "login_platform": "xiaohongshu"}},
            {"id": "keenable_search", "probe": "keenable_search",
             "cooldown_hours": 0.5,
             "params": {"platform": "xiaohongshu", "max_results": 10, "timeout_s": 15}},
        ],
    },
}

CASES = [
    ("douyin", "air.discover.site_search:discover_douyin", "search_douyin", "douyin_ego"),
    ("xiaohongshu", "air.discover.site_search:discover_xhs", "search_xhs", "xhs_browser"),
]


@pytest.fixture(autouse=True)
def _reset_limiters():
    from air.discover import x_timeline
    x_timeline._limiters.clear()


def _driver(tmp_path, output, exit_code=0):
    driver = tmp_path / "site_search_driver.py"
    driver.write_text(
        "import sys\n"
        f"sys.stdout.write({str(output)!r})\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8",
    )
    return driver


def _discover(name):
    module_name, function_name = name.split(":")
    from importlib import import_module
    return getattr(import_module(module_name), function_name)


def test_registry_contract_for_new_actions_without_touching_existing_ones():
    registry = load_registry()
    for action_id, spec in SPEC.items():
        assert registry["actions"][action_id] == spec
    # Existing actions keep their exact shape.
    assert set(registry["actions"]) >= {
        "fetch_x_post", "fetch_subtitle", "transcribe_video", "read_web",
        "search_youtube", "search_bilibili", "fetch_feed", "search_x_timeline",
        "search_douyin", "search_xhs", "search_github",
    }
    # The keychain GraphQL direct-connect channel was retired (2026-12-02), so the
    # timeline action keeps only the DOM channel; the credential probe itself
    # stays, on its own probe-only action.
    x_channels = registry["actions"]["search_x_timeline"]["channels"]
    assert not any(channel["id"] == "x_graphql_session" for channel in x_channels)
    assert not any(channel["id"] == "x_graphql_timeline" for channel in x_channels)
    assert registry["actions"]["check_x_credential"]["channels"][0]["probe"] == "x_auth_probe"


def test_empty_query_is_input_error():
    from air.discover.site_search import discover_douyin
    with pytest.raises(ValueError):
        discover_douyin("   ")
    with pytest.raises(ValueError):
        discover_douyin("", health=HealthStore())


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_normal_results_pass_quality_gate(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, json.dumps({
            "results": [
                {"title": "第一条结果", "url": f"https://{platform}.example/item/1",
                 "author": "作者甲", "published_at": "2026-11-29T10:00:00Z"},
                {"title": "", "url": f"https://{platform}.example/item/2", "author": ""},
                {"title": "第一条结果", "url": f"https://{platform}.example/item/1?utm_source=x",
                 "author": "作者甲"},
            ],
            "final_url": f"https://{platform}.example/search", "complete": True,
        })))]))

    candidates, dropped, channel = _discover(discover_ref)(
        "测试关键词", 5, health=HealthStore(tmp_path / "health.json"))

    assert channel == channel_id
    assert dropped == {"missing_field": 1, "duplicate": 1}
    assert len(candidates) == 1
    item = candidates[0]
    assert item.platform == platform
    assert item.title == "第一条结果"
    assert item.url == f"https://{platform}.example/item/1"
    assert item.canonical_url == item.url
    assert item.author == "作者甲"
    assert item.published_at == "2026-11-29T10:00:00Z"
    assert item.query == "测试关键词"
    assert item.source_channel == channel_id


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_login_wall_maps_to_need_credential(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, json.dumps({
            "results": [], "login_required": True, "complete": True})))]))
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.NEED_CREDENTIAL.value
    assert caught.value.attempts[0].error_class is ErrorClass.NEED_CREDENTIAL


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_risk_control_page_maps_to_platform_blocked(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, json.dumps({
            "results": [], "blocked": True, "complete": True})))]))
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.PLATFORM_BLOCKED.value
    assert caught.value.attempts[0].error_class is ErrorClass.PLATFORM_BLOCKED


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_empty_result_page_is_empty_result(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, json.dumps({
            "results": [], "complete": True})))]))
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("无结果关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.EMPTY_RESULT.value
    assert caught.value.attempts[0].error_class is ErrorClass.EMPTY_RESULT


@pytest.mark.parametrize("payload", [
    {"results": [{"title": "片段", "url": "https://x.example/1"}]},
    {"results": [{"title": "片段", "url": "https://x.example/1"}], "complete": False},
    {"results": [{"title": "片段", "url": "https://x.example/1"}], "complete": True, "truncated": True},
])
@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_missing_or_false_complete_is_rejected_as_truncated(
        monkeypatch, tmp_path, platform, discover_ref, action, channel_id, payload):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, json.dumps(payload)))]))
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == ErrorClass.UPSTREAM_BROKEN.value
    assert caught.value.attempts[0].detail == "truncated_text"


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_missing_bridge_command_is_need_config(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    # 没配桥 = 缺配置，不是通道坏了；detail 点名变量名。
    assert caught.value.error_class == ErrorClass.NEED_CONFIG.value
    assert "AIR_BROWSER_CMD" in caught.value.attempts[0].detail


@pytest.mark.parametrize("output,exit_code,expected", [
    ("not json at all", 0, ErrorClass.UPSTREAM_BROKEN),
    (json.dumps({"results": [{"title": "a", "url": "https://x.example/1"}],
                 "complete": True}) + "\nsecond line", 0, ErrorClass.UPSTREAM_BROKEN),
    (json.dumps({"error_class": "INPUT_ERROR", "reason": "unsupported_search_url"}), 2,
     ErrorClass.INPUT_ERROR),
])
@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_broken_bridge_output_maps_to_declared_class(
        monkeypatch, tmp_path, platform, discover_ref, action, channel_id, output, exit_code, expected):
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join(
        [sys.executable, str(_driver(tmp_path, output, exit_code=exit_code))]))
    with pytest.raises(AllChannelsFailed) as caught:
        _discover(discover_ref)("关键词", 5, health=HealthStore(tmp_path / "health.json"))
    assert caught.value.error_class == expected.value


def test_doctor_reports_need_config_when_no_bridge_is_configured(monkeypatch, tmp_path):
    """没有桥时三行都报 NEED_CONFIG（不是 no_probe）：探针要真的回答「配好了没」。"""
    from air.doctor import doctor
    monkeypatch.setenv("AIR_BROWSER_PROFILES_DIR", str(tmp_path / "profiles"))
    for name in ("AIR_BROWSER_CMD", "AIR_BROWSER_CMD_DOUYIN",
                 "AIR_BROWSER_CMD_DOUYIN_BROWSER", "AIR_BROWSER_CMD_XHS"):
        monkeypatch.delenv(name, raising=False)
    rows = doctor(action="search_douyin", health=HealthStore(tmp_path / "health.json"))
    assert [(row["channel_id"], row["status"], row["error_class"]) for row in rows] == [
        ("douyin_ego", "failed", "NEED_CONFIG"),
        ("douyin_browser", "failed", "NEED_CONFIG"),
        ("keenable_search", "failed", "NEED_CONFIG"),
    ]
    rows = doctor(action="search_xhs", health=HealthStore(tmp_path / "health.json"))
    assert len(rows) == 2
    assert rows[0]["action"] == "search_xhs"
    assert rows[0]["channel_id"] == "xhs_browser"
    assert rows[0]["status"] == "failed"
    assert rows[0]["error_class"] == "NEED_CONFIG"
    assert rows[1]["channel_id"] == "keenable_search"
    assert rows[1]["error_class"] == "NEED_CONFIG"


@pytest.mark.parametrize("platform,discover_ref,action,channel_id", CASES)
def test_min_interval_ms_is_enforced_between_calls(monkeypatch, tmp_path, platform, discover_ref, action, channel_id):
    from air.discover import x_timeline
    payload = json.dumps({"results": [{"title": "条目", "url": f"https://{platform}.example/1"}],
                          "complete": True})
    monkeypatch.setenv("AIR_BROWSER_CMD", shlex.join([sys.executable, str(_driver(tmp_path, payload))]))
    now = [1000.0]
    sleeps = []
    monkeypatch.setattr(x_timeline, "_clock", lambda: now[0])
    monkeypatch.setattr(x_timeline, "_sleep", lambda seconds: sleeps.append(seconds) or now.__setitem__(0, now[0] + seconds))

    health = HealthStore(tmp_path / "health.json")
    _discover(discover_ref)("关键词", 5, health=health)
    _discover(discover_ref)("关键词", 5, health=health)

    assert sleeps == [5.0]