"""v0.2.0 卡 B：air/browser 共享登录层的离线契约。

全部离线：桥子进程换成临时脚本（打印一行 ``__AIR_JSON__``），不启浏览器、不触网、
不读 cookie。真实取数证据在 ``docs/channel-status.md``。
"""

import json
import sys
import threading
import time

import pytest

from air import adapters
from air.browser import platforms, profiles, session, throttle
from air.browser.session import LoginStatus, is_logged_in
from air.registry import load_registry


@pytest.fixture(autouse=True)
def _isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("AIR_BROWSER_PROFILES_DIR", str(tmp_path / "profiles"))
    monkeypatch.delenv("AIR_BRIDGE_CMD", raising=False)
    monkeypatch.delenv("AIR_BRIDGE_BIN", raising=False)
    monkeypatch.delenv("AIR_BROWSER_HEADLESS", raising=False)
    session._recent.clear()
    yield


def _bridge(tmp_path, payload, *, exit_code=0, sleep=0.0):
    """写一个「读 stdin 的 JS、打印一行标记 JSON」的假桥。"""
    text = payload if isinstance(payload, str) else json.dumps(payload)
    script = tmp_path / "stub_bridge.py"
    script.write_text(
        "import sys, time\n"
        "sys.stdin.read()\n"
        f"time.sleep({sleep!r})\n"
        f"sys.stdout.write('__AIR_JSON__' + {text!r} + chr(10))\n"
        f"sys.exit({exit_code})\n",
        encoding="utf-8")
    return [sys.executable, str(script)]


def _login_payload(**signals):
    return json.dumps({"ok": True, "result": {
        "final_url": "https://example.invalid/home", "signals": signals}})


# ------------------------------------------------------------------ profile 管理


def test_each_platform_gets_its_own_profile_directory(tmp_path):
    x_dir = profiles.profile_dir("x", create=True)
    xhs_dir = profiles.profile_dir("xiaohongshu", create=True)
    assert x_dir != xhs_dir
    assert x_dir.is_dir() and xhs_dir.is_dir()
    assert x_dir.parent == xhs_dir.parent == tmp_path / "profiles"


def test_platform_aliases_share_one_profile_directory():
    assert profiles.profile_dir("xhs") == profiles.profile_dir("xiaohongshu")
    assert profiles.profile_dir("twitter") == profiles.profile_dir("x")


def test_profile_directory_rejects_path_traversal():
    with pytest.raises(ValueError):
        profiles.profile_dir("../escape")


def test_login_state_round_trips_without_credentials(tmp_path):
    profiles.write_login_state("x", {"platform": "x", "logged_in": True,
                                     "checked_at": "2026-12-03T00:00:00Z",
                                     "signals": {"account_switcher": True}})
    state = profiles.read_login_state("x")
    assert state["logged_in"] is True
    text = (profiles.profile_dir("x") / profiles.STATE_FILE).read_text(encoding="utf-8")
    assert "cookie" not in text.lower() and "token" not in text.lower()


# ------------------------------------------------------------------ 无头开关


@pytest.mark.parametrize("value,expected", [
    (None, True), ("1", True), ("true", True), ("0", False),
    ("false", False), ("no", False), ("off", False),
])
def test_headless_switch_reads_the_environment(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv(session.HEADLESS_ENV, raising=False)
    else:
        monkeypatch.setenv(session.HEADLESS_ENV, value)
    assert session.headless() is expected


# ------------------------------------------------------------------ 登录检测


def test_a_logged_in_platform_is_detected_from_its_own_signals(tmp_path):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=True, compose=True))
    status = is_logged_in("x", bridge=bridge, timeout=30)
    assert status.logged_in is True
    assert "account_switcher" in status.detail
    assert status.error_class == ""


def test_a_logged_out_platform_is_reported_as_not_logged_in(tmp_path):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=False, login_form=True))
    status = is_logged_in("x", bridge=bridge, timeout=30)
    assert status.logged_in is False
    assert status.checked is True


def test_each_platform_judges_by_its_own_signals(tmp_path):
    # 抖音的 self_link 不能把小红书判成已登录：判据写在平台适配里。
    bridge = _bridge(tmp_path, _login_payload(self_link=True))
    assert is_logged_in("douyin", bridge=bridge, timeout=30).logged_in is True
    session._recent.clear()
    assert is_logged_in("xiaohongshu", bridge=bridge, timeout=30).logged_in is False


def test_bad_bridge_output_is_an_error_not_a_login_verdict(tmp_path):
    bridge = _bridge(tmp_path, "not json")
    status = is_logged_in("x", bridge=bridge, timeout=30)
    assert status.logged_in is False
    assert status.error_class == "UPSTREAM_BROKEN"


def test_a_declared_bridge_error_is_kept_as_its_own_class(tmp_path):
    bridge = _bridge(tmp_path, {"error_class": "NEED_CONFIG", "reason": "playwright_not_installed"})
    status = is_logged_in("x", bridge=bridge, timeout=30)
    assert status.error_class == "NEED_CONFIG"
    assert "playwright_not_installed" in status.detail


def test_a_hung_bridge_times_out_instead_of_hanging(tmp_path):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=True), sleep=5)
    status = is_logged_in("x", bridge=bridge, timeout=1)
    assert status.error_class == "TIMEOUT"


def test_no_bridge_at_all_is_need_config(monkeypatch):
    from air.bridge.config import NeedConfigError

    monkeypatch.setattr(session, "bridge_command",
                        lambda: (_ for _ in ()).throw(NeedConfigError("没有桥")))
    status = is_logged_in("x", timeout=5)
    assert status.error_class == "NEED_CONFIG"
    assert status.logged_in is False


def test_unknown_platform_has_no_detection_adapter():
    from air.bridge.errors import BridgeError

    with pytest.raises(BridgeError) as caught:
        is_logged_in("myspace", timeout=5)
    assert caught.value.error_class == "INPUT_ERROR"


def test_a_successful_check_is_cached_and_reused_within_the_run(tmp_path, monkeypatch):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=True))
    monkeypatch.setenv("AIR_BRIDGE_CMD", " ".join(bridge))
    first = session.checked_or_cached("x", timeout=30)
    assert first.logged_in is True
    # 本进程内复用上一次结论（doctor 一次跑 4 条 x 通道只开一页）：把真检测换成
    # 会炸的函数，第二次仍必须直接返回缓存。
    monkeypatch.setattr(session, "is_logged_in",
                        lambda *a, **k: pytest.fail("cached result should be reused"))
    status = session.checked_or_cached("x", timeout=30)
    assert status.logged_in is True
    assert profiles.read_login_state("x")["logged_in"] is True


def test_a_stale_cache_is_not_reused(tmp_path, monkeypatch):
    profiles.write_login_state("x", {"platform": "x", "logged_in": True,
                                     "checked_at": "2020-01-01T00:00:00Z",
                                     "signals": {}, "detail": ""})
    assert session.cached_login_state("x") is None


# ------------------------------------------------------------------ 节流与并发


def test_default_limits_match_the_agent_reach_policy():
    assert throttle.limits() == (2, 4)


def test_per_platform_limit_caps_concurrent_browser_calls(monkeypatch):
    monkeypatch.setenv(throttle.PLATFORM_LIMIT_ENV, "2")
    monkeypatch.setenv(throttle.GLOBAL_LIMIT_ENV, "4")
    peak = {"now": 0, "max": 0}
    lock = threading.Lock()

    def worker():
        with throttle.slot("x"):
            with lock:
                peak["now"] += 1
                peak["max"] = max(peak["max"], peak["now"])
            time.sleep(0.1)
            with lock:
                peak["now"] -= 1

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak["max"] == 2


def test_global_limit_caps_concurrent_calls_across_platforms(monkeypatch):
    monkeypatch.setenv(throttle.PLATFORM_LIMIT_ENV, "2")
    monkeypatch.setenv(throttle.GLOBAL_LIMIT_ENV, "4")
    peak = {"now": 0, "max": 0}
    lock = threading.Lock()

    def worker(name):
        with throttle.slot(name):
            with lock:
                peak["now"] += 1
                peak["max"] = max(peak["max"], peak["now"])
            time.sleep(0.1)
            with lock:
                peak["now"] -= 1

    threads = [threading.Thread(target=worker, args=(name,))
               for name in ("x", "xiaohongshu", "douyin") * 3]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert peak["max"] == 4


@pytest.mark.parametrize("url,platform", [
    ("https://x.com/user/status/1", "x"),
    ("https://twitter.com/user/status/1", "x"),
    ("https://www.xiaohongshu.com/explore", "xiaohongshu"),
    ("https://www.douyin.com/video/1", "douyin"),
    ("https://m.weibo.cn/status/1", "weibo"),
    ("https://example.com/page", "web"),
])
def test_platform_of_url_picks_the_throttle_bucket(url, platform):
    assert throttle.platform_of_url(url) == platform


# ------------------------------------------------------------------ 探针


def _channel(action, channel_id):
    for channel in load_registry()["actions"][action]["channels"]:
        if channel["id"] == channel_id:
            return channel
    raise AssertionError(f"{action}/{channel_id} is not registered")


CARD_B_PROBES = {
    ("fetch_x_post", "x_thread"): "x_thread_syndication",
    ("fetch_x_post", "x_browser"): "browser_login",
    ("search_x_timeline", "x_timeline_browser"): "browser_login",
    ("search_x_topic", "x_topic_ego"): "browser_login",
    ("search_xhs", "xhs_browser"): "browser_login",
    ("search_douyin", "douyin_ego"): "browser_login",
    ("search_douyin", "douyin_browser"): "browser_login",
    ("fetch_douyin_detail", "douyin_detail"): "browser_login",
}


def test_every_card_b_channel_declares_a_registered_probe():
    for (action, channel_id), probe_name in CARD_B_PROBES.items():
        channel = _channel(action, channel_id)
        assert channel["probe"] == probe_name, (action, channel_id)
        assert probe_name in adapters.PROBES, probe_name


def test_no_channel_is_left_without_a_probe():
    """34 条里除「声明了 needs 的凭据通道」外，每条都要挂真探针。"""
    for action_id, action in load_registry()["actions"].items():
        for channel in action["channels"]:
            if channel.get("needs"):
                # 凭据通道由 doctor 直接判 missing_credential，探针不参与。
                continue
            assert channel["probe"] != "none", (action_id, channel["id"])
            assert channel["probe"] in adapters.PROBES, (action_id, channel["id"])


def test_browser_login_probe_is_need_config_without_a_bridge(monkeypatch):
    monkeypatch.delenv("AIR_BROWSER_CMD_X_TIMELINE", raising=False)
    monkeypatch.delenv("AIR_BROWSER_CMD", raising=False)
    channel = _channel("search_x_timeline", "x_timeline_browser")
    with pytest.raises(adapters.ProbeError) as caught:
        adapters.browser_login(5, channel)
    assert caught.value.error_class == "NEED_CONFIG"


def test_browser_login_probe_ok_when_the_platform_is_logged_in(monkeypatch, tmp_path):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=True))
    monkeypatch.setenv("AIR_BROWSER_CMD_X_TIMELINE", " ".join(bridge))
    monkeypatch.setenv("AIR_BRIDGE_CMD", " ".join(bridge))
    channel = _channel("search_x_timeline", "x_timeline_browser")
    ok, detail = adapters.browser_login(30, channel)
    assert ok is True
    assert "已登录" in detail and "x" in detail


def test_browser_login_probe_is_need_credential_when_logged_out(monkeypatch, tmp_path):
    bridge = _bridge(tmp_path, _login_payload(account_switcher=False))
    monkeypatch.setenv("AIR_BROWSER_CMD_XHS", " ".join(bridge))
    monkeypatch.setenv("AIR_BRIDGE_CMD", " ".join(bridge))
    channel = _channel("search_xhs", "xhs_browser")
    with pytest.raises(adapters.ProbeError) as caught:
        adapters.browser_login(30, channel)
    assert caught.value.error_class == "NEED_CREDENTIAL"
    assert "air login xiaohongshu" in str(caught.value)


def test_x_thread_probe_reports_the_syndication_payload(monkeypatch):
    from air.fetch import x_thread

    class FakeTransport:
        def __init__(self, timeout_s):
            self.timeout_s = timeout_s

        def get_json(self, post_id):
            return {"id_str": post_id, "text": "hello world"}

    monkeypatch.setattr(x_thread, "XThreadTransport", FakeTransport)
    ok, detail = adapters.x_thread_syndication(5, {})
    assert ok is True
    assert "11 characters" in detail


def test_x_thread_probe_fails_when_syndication_is_down(monkeypatch):
    from air.fetch import x_thread

    class FakeTransport:
        def __init__(self, timeout_s):
            pass

        def get_json(self, post_id):
            return {"__status": 404}

    monkeypatch.setattr(x_thread, "XThreadTransport", FakeTransport)
    with pytest.raises(adapters.ProbeError) as caught:
        adapters.x_thread_syndication(5, {})
    assert caught.value.error_class == "UPSTREAM_BROKEN"


# ------------------------------------------------------------------ 平台适配


def test_platform_specs_carry_login_url_check_url_and_signals():
    for name, spec in platforms.PLATFORMS.items():
        assert spec.name == name
        assert spec.login_url.startswith("https://")
        assert spec.check_url.startswith("https://")
        assert spec.login_signals
        assert "return" in spec.detect_js


def test_login_status_marks_unchecked_results():
    assert LoginStatus(platform="x", logged_in=False, detail="", error_class="TIMEOUT").checked is False
    assert LoginStatus(platform="x", logged_in=True, detail="").checked is True


def test_confirm_only_platforms_are_those_with_a_login_url_but_no_adapter():
    # 有登录页 URL 但没检测判据的七家：走「打开页面 + 等用户确认」模式。
    assert platforms.confirm_only_platforms() == (
        "bilibili", "douban", "github", "reddit", "weibo", "xueqiu", "zhihu")


# ------------------------------------------------------------------ air login


class _FakeArgs:
    def __init__(self, target, mode=None):
        self.target = target
        self.mode = mode
        self.profile = None
        self.cdp_url = None


def test_login_returns_early_when_the_platform_is_already_logged_in(monkeypatch, tmp_path):
    from air.browser import login as login_module

    monkeypatch.setattr(login_module, "is_logged_in", lambda platform, timeout=None: LoginStatus(
        platform=platform, logged_in=True, detail="已登录（信号：account_switcher）",
        checked_at="2026-12-03T00:00:00Z"))
    monkeypatch.setattr("air.bridge.playwright.launch_login",
                        lambda *a, **k: pytest.fail("已登录时不该再开浏览器"))
    message = login_module.run_platform_login(_FakeArgs("x"))
    assert "不需要重新登录" in message
    assert str(tmp_path / "profiles" / "x") in message


def test_login_opens_a_headed_window_and_waits_for_the_platform_signal(monkeypatch, tmp_path):
    from air.browser import login as login_module

    monkeypatch.setattr(login_module, "is_logged_in", lambda platform, timeout=None: LoginStatus(
        platform=platform, logged_in=False, detail="未登录：页面没有登录后才有的元素",
        checked_at="2026-12-03T00:00:00Z"))
    monkeypatch.setattr(login_module, "is_interactive", lambda: True)
    seen = {}

    def fake_launch(url, *, profile, channel=None, wait_for=None, timeout_s=0.0):
        seen.update(url=url, profile=profile, timeout_s=timeout_s)
        page = type("Page", (), {"evaluate": lambda self, js: {
            "signals": {"account_switcher": True, "compose": False}}})()
        assert wait_for(page) is True
        return url

    monkeypatch.setattr("air.bridge.playwright.launch_login", fake_launch)
    message = login_module.run_platform_login(_FakeArgs("x"))
    assert "已登录" in message
    assert seen["url"] == platforms.PLATFORMS["x"].login_url
    assert seen["profile"].endswith("/x")
    assert profiles.read_login_state("x")["logged_in"] is True


def test_login_needs_a_mode_when_not_interactive_and_not_logged_in(monkeypatch):
    from air.bridge.errors import BridgeError
    from air.browser import login as login_module

    monkeypatch.setattr(login_module, "is_logged_in", lambda platform, timeout=None: LoginStatus(
        platform=platform, logged_in=False, detail="未登录", checked_at="2026-12-03T00:00:00Z"))
    monkeypatch.setattr(login_module, "is_interactive", lambda: False)
    with pytest.raises(BridgeError) as caught:
        login_module.run_platform_login(_FakeArgs("douyin"))
    assert caught.value.error_class == "INPUT_ERROR"
    assert caught.value.reason == "login_needs_tty"


def test_login_surfaces_a_broken_bridge_instead_of_opening_a_useless_window(monkeypatch):
    from air.bridge.errors import BridgeError
    from air.browser import login as login_module

    monkeypatch.setattr(login_module, "is_logged_in", lambda platform, timeout=None: LoginStatus(
        platform=platform, logged_in=False, detail="playwright_not_installed",
        checked_at="2026-12-03T00:00:00Z", error_class="NEED_CONFIG"))
    monkeypatch.setattr("air.bridge.playwright.launch_login",
                        lambda *a, **k: pytest.fail("桥不可用时不该开窗口"))
    with pytest.raises(BridgeError) as caught:
        login_module.run_platform_login(_FakeArgs("x"))
    assert caught.value.error_class == "NEED_CONFIG"


def test_legacy_login_states_the_confirm_mode(monkeypatch, capsys):
    """无判据的平台名走确认模式：先讲清「不会自动判断」，再交给老引导。"""
    from air.browser import login as login_module

    monkeypatch.setattr(login_module, "run_login", lambda args: "opened")
    message = login_module.run_platform_login(_FakeArgs("zhihu"))
    out = capsys.readouterr().out
    assert "确认" in out
    assert "zhihu" in out
    assert "不会自动判断" in out
    assert message == "opened"
