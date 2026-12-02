"""``air login`` 首次引导：目标解析、浏览器探测、TTY 约束、三条分支（离线）。"""

import argparse
import json
import sys

import pytest

from air.bridge import config, login
from air.bridge.errors import BridgeError


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in (config.MODE_ENV, config.PROFILE_ENV, config.CDP_URL_ENV,
                config.CHANNEL_ENV, config.BRIDGE_CMD_ENV):
        monkeypatch.delenv(key, raising=False)


def _args(target="zhihu", mode=None, profile=None, cdp_url=None):
    return argparse.Namespace(target=target, mode=mode, profile=profile, cdp_url=cdp_url)


# --- 目标解析 ----------------------------------------------------------------


@pytest.mark.parametrize("name,url", [
    ("zhihu", "https://www.zhihu.com/signin"),
    ("WEIBO", "https://weibo.com/login.php"),
    ("x", "https://x.com/login"),
    ("douyin", "https://www.douyin.com/"),
    ("xiaohongshu", "https://www.xiaohongshu.com/"),
])
def test_platform_names_map_to_login_pages(name, url):
    assert login.login_target(name) == url


def test_a_url_is_used_as_is():
    assert login.login_target("https://example.com/signin?next=/a") == \
        "https://example.com/signin?next=/a"


@pytest.mark.parametrize("value", ["", "   "])
def test_empty_target_is_input_error(value):
    with pytest.raises(BridgeError) as caught:
        login.login_target(value)
    assert caught.value.error_class == "INPUT_ERROR"
    assert caught.value.reason == "missing_target"


def test_unknown_platform_lists_the_known_ones():
    with pytest.raises(BridgeError) as caught:
        login.login_target("myspace")
    detail = str(caught.value)
    assert caught.value.reason == "unknown_platform"
    assert "zhihu" in detail and "weibo" in detail


# --- 浏览器探测 --------------------------------------------------------------


def test_macos_detection_lists_only_installed_browsers():
    installed = {"/Applications/Google Chrome.app", "/Applications/Safari.app"}

    def exists(path):
        return str(path) in installed

    found = login.detect_browsers(system="Darwin", exists=exists, which=lambda name: None)

    assert found == ["Chrome", "Safari"]


def test_macos_detection_can_find_nothing():
    found = login.detect_browsers(system="Darwin", exists=lambda path: False,
                                  which=lambda name: None)
    assert found == []


def test_linux_detection_uses_path_binaries():
    binaries = {"google-chrome", "firefox"}

    found = login.detect_browsers(system="Linux", exists=lambda path: False,
                                  which=lambda name: f"/usr/bin/{name}" if name in binaries else None)

    assert found == ["Chrome", "Firefox"]


# --- CDP 重启命令 ------------------------------------------------------------


def test_cdp_commands_cover_three_platforms_and_the_configured_port():
    commands = login.cdp_relaunch_commands("http://127.0.0.1:9555")

    assert set(commands) == {"macOS", "Linux", "Windows"}
    for command in commands.values():
        assert "--remote-debugging-port=9555" in command
    assert commands["macOS"].startswith("open -na")
    assert commands["Linux"].startswith("google-chrome")
    assert "chrome.exe" in commands["Windows"]


# --- 非 TTY ---------------------------------------------------------------


def test_non_tty_errors_and_names_the_noninteractive_flags(monkeypatch):
    monkeypatch.setattr(login, "is_interactive", lambda: False)

    with pytest.raises(BridgeError) as caught:
        login.run_login(_args())

    assert caught.value.error_class == "INPUT_ERROR"
    assert caught.value.reason == "login_needs_tty"
    detail = str(caught.value)
    assert "--mode playwright" in detail
    assert "--mode cdp" in detail
    assert "--mode import" in detail


# --- 分支 1：AIR 专属浏览器 --------------------------------------------------


def test_mode_playwright_opens_the_profile_and_keeps_it(monkeypatch, tmp_path, capsys):
    seen = {}

    def fake_launch(url, *, profile, channel=None):
        seen.update(url=url, profile=profile)
        return url

    from air.bridge import playwright
    monkeypatch.setattr(playwright, "launch_login", fake_launch)
    profile = tmp_path / "profile"

    message = login.run_login(_args(mode="playwright", profile=str(profile)))

    assert seen["url"] == "https://www.zhihu.com/signin"
    assert seen["profile"] == str(profile)
    out = capsys.readouterr().out
    assert str(profile) in out
    assert "登录态" in out
    assert "playwright" in message
    assert "export AIR_BRIDGE_CMD=" in message
    assert "air.bridge run" in message


def test_mode_playwright_uses_the_configured_profile_when_not_passed(monkeypatch, tmp_path):
    from air.bridge import playwright
    monkeypatch.setenv("AIR_BROWSER_PROFILE", str(tmp_path / "from-env"))
    seen = {}
    monkeypatch.setattr(playwright, "launch_login",
                        lambda url, *, profile, channel=None: seen.update(profile=profile) or url)

    login.run_login(_args(mode="playwright"))

    assert seen["profile"] == str(tmp_path / "from-env")


# --- 分支 2：接管已登录的浏览器 ----------------------------------------------


def test_cdp_unreachable_fails_with_one_command_per_platform(monkeypatch):
    """端口不通 = 没接管成功：非零退出，附带三个平台的具体启动命令。"""
    from air.bridge import cdp
    monkeypatch.setattr(cdp, "probe", lambda url, **kwargs: None)

    with pytest.raises(BridgeError) as caught:
        login.run_login(_args(mode="cdp", cdp_url="http://127.0.0.1:9222"))

    detail = str(caught.value)
    assert caught.value.error_class == "UPSTREAM_BROKEN"
    assert caught.value.reason == "cdp_unreachable"
    assert "127.0.0.1:9222" in detail
    assert "macOS" in detail and "Linux" in detail and "Windows" in detail
    assert "--remote-debugging-port=9222" in detail
    assert "user-data-dir" in detail
    assert "https://www.zhihu.com/signin" in detail


def test_cdp_reachable_reports_the_browser_and_the_config_snippet(monkeypatch, capsys):
    from air.bridge import cdp
    monkeypatch.setattr(cdp, "probe",
                        lambda url, **kwargs: {"Browser": "Chrome/140.0.0.0"})

    message = login.run_login(_args(mode="cdp", cdp_url="http://127.0.0.1:9222"))

    out = capsys.readouterr().out
    assert "调试端口可达" in out
    assert "Chrome/140" in out
    assert 'mode = "cdp"' in message
    assert 'cdp_url = "http://127.0.0.1:9222"' in message


def test_probe_returns_none_for_a_dead_port(monkeypatch):
    from air.bridge import cdp

    def refuse(*args, **kwargs):
        raise OSError("connection refused")

    monkeypatch.setattr("urllib.request.urlopen", refuse)

    assert cdp.probe("http://127.0.0.1:9") is None


def test_probe_parses_the_version_payload(monkeypatch):
    from air.bridge import cdp

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return json.dumps({"Browser": "Chrome/140"}).encode("utf-8")

    monkeypatch.setattr("urllib.request.urlopen", lambda url, timeout: Response())

    assert cdp.probe("http://127.0.0.1:9222") == {"Browser": "Chrome/140"}


# --- 分支 3：不实现 cookie 导入 ----------------------------------------------


def test_mode_import_only_explains_the_boundary(monkeypatch, capsys):
    message = login.run_login(_args(target="github", mode="import"))

    out = capsys.readouterr().out
    assert "本版不实现" in out
    assert "cookie" in out
    assert "Keychain" in out
    assert "没有实现导入" in message


# --- 接线：air login 真的在 CLI 上 -------------------------------------------


def test_cli_login_cdp_unreachable_exits_nonzero(monkeypatch, capsys):
    from air.bridge import cdp
    monkeypatch.setattr(cdp, "probe", lambda url, **kwargs: None)
    monkeypatch.setattr(sys, "argv", ["air", "login", "zhihu", "--mode", "cdp"])

    from air.__main__ import main
    with pytest.raises(SystemExit) as caught:
        main()

    assert caught.value.code == 1
    err = capsys.readouterr().err
    assert err.startswith("UPSTREAM_BROKEN")
    assert "remote-debugging-port=9222" in err


def test_cli_login_import_mode_prints_the_explanation(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["air", "login", "github", "--mode", "import"])

    from air.__main__ import main
    main()

    out = capsys.readouterr().out
    assert "本版不实现" in out
    assert "没有实现导入" in out
