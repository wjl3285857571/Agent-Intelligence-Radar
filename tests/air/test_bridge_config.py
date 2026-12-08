"""浏览器桥配置：三级优先（环境变量 → [browser] → 默认）逐级验收（离线）。

conftest 已把 ``AIR_CONFIG`` 指向一个不存在的文件，每个用例自己写临时配置。
"""

import pytest

from air.bridge import config
from air.config import NeedConfigError

ENV_KEYS = (config.BRIDGE_CMD_ENV, config.BRIDGE_BIN_ENV, config.MODE_ENV,
            config.PROFILE_ENV, config.CDP_URL_ENV, config.CHANNEL_ENV)


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)


def _write_config(tmp_path, monkeypatch, body):
    path = tmp_path / "config.toml"
    path.write_text(body, encoding="utf-8")
    monkeypatch.setenv("AIR_CONFIG", str(path))
    return path


# --- AIR 该跑什么桥：三级优先 ------------------------------------------------


def test_default_is_the_builtin_playwright_cli(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, "")
    assert config.resolve_bridge_command() == list(config.BUILTIN_COMMAND)
    assert config.BUILTIN_COMMAND[-2:] == ("air.bridge", "run")


def test_air_bridge_cmd_wins_over_everything(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "custom-bridge"\n'
                                         'command = "/config/bridge"\n')
    monkeypatch.setenv("AIR_BRIDGE_CMD", "python /tmp/my_bridge.py --flag")
    monkeypatch.setenv("AIR_BRIDGE_BIN", "other-bridge")

    assert config.resolve_bridge_command() == ["python", "/tmp/my_bridge.py", "--flag"]


def test_air_bridge_bin_comes_second_and_keeps_the_nodejs_convention(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "custom-bridge"\n'
                                         'command = "/config/bridge"\n')
    monkeypatch.setenv("AIR_BRIDGE_BIN", "my-bridge")

    assert config.resolve_bridge_command() == ["my-bridge", "nodejs"]


def test_config_custom_bridge_command_is_used_when_no_env(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "custom-bridge"\n'
                                         'command = "node /opt/bridge.mjs --port 1"\n')

    assert config.resolve_bridge_command() == ["node", "/opt/bridge.mjs", "--port", "1"]


def test_custom_bridge_without_command_is_need_config(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "custom-bridge"\n')

    with pytest.raises(NeedConfigError) as caught:
        config.resolve_bridge_command()
    assert caught.value.error_class == "NEED_CONFIG"
    assert "[browser].command" in str(caught.value)


def test_config_playwright_and_cdp_modes_both_point_at_the_builtin_cli(tmp_path, monkeypatch):
    for mode in ("playwright", "cdp"):
        _write_config(tmp_path, monkeypatch, f'[browser]\nmode = "{mode}"\n')
        assert config.resolve_bridge_command() == list(config.BUILTIN_COMMAND)


def test_unknown_mode_is_need_config_listing_the_choices(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "selenium"\n')

    with pytest.raises(NeedConfigError) as caught:
        config.resolve_bridge_command()
    detail = str(caught.value)
    assert "selenium" in detail
    for mode in config.MODES:
        assert mode in detail


# --- 内置实现自己选模式：不看 AIR_BRIDGE_CMD（否则解析成自己） ----------------


def test_implementation_defaults_are_playwright_profile_and_local_cdp(tmp_path, monkeypatch):
    impl = config.resolve_implementation()

    assert impl["mode"] == "playwright"
    assert impl["profile"].endswith("/.air/browser-profile")
    assert impl["cdp_url"] == "http://127.0.0.1:9222"
    assert impl["channel"] is None


def test_implementation_ignores_air_bridge_cmd(tmp_path, monkeypatch):
    """AIR_BRIDGE_CMD 可能就是这个 CLI 自己：读了会递归，所以只看 mode。"""
    monkeypatch.setenv("AIR_BRIDGE_CMD", "python -m air.bridge run")
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "cdp"\n')

    assert config.resolve_implementation()["mode"] == "cdp"


def test_implementation_reads_the_browser_section(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch,
                  '[browser]\nmode = "cdp"\nprofile = "~/tmp/air-profile"\n'
                  'cdp_url = "http://127.0.0.1:9555"\nchannel = "chrome"\n')

    impl = config.resolve_implementation()

    assert impl["mode"] == "cdp"
    assert impl["profile"].endswith("/tmp/air-profile")
    assert impl["cdp_url"] == "http://127.0.0.1:9555"
    assert impl["channel"] == "chrome"


def test_environment_overrides_the_browser_section(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch,
                  '[browser]\nmode = "playwright"\nprofile = "~/from-config"\n'
                  'cdp_url = "http://127.0.0.1:9222"\nchannel = "chrome"\n')
    monkeypatch.setenv("AIR_BROWSER_MODE", "cdp")
    monkeypatch.setenv("AIR_BROWSER_PROFILE", "~/from-env")
    monkeypatch.setenv("AIR_BROWSER_CDP_URL", "http://127.0.0.1:9333")
    monkeypatch.setenv("AIR_BROWSER_CHANNEL", "msedge")

    impl = config.resolve_implementation()

    assert impl["mode"] == "cdp"
    assert impl["profile"].endswith("/from-env")
    assert impl["cdp_url"] == "http://127.0.0.1:9333"
    assert impl["channel"] == "msedge"


def test_custom_bridge_mode_is_rejected_by_the_builtin_cli(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nmode = "custom-bridge"\n'
                                         'command = "node bridge.mjs"\n')

    with pytest.raises(NeedConfigError) as caught:
        config.resolve_implementation()
    assert "AIR_BRIDGE_CMD" in str(caught.value)


def test_a_non_table_browser_section_is_need_config(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, 'browser = "playwright"\n')

    with pytest.raises(NeedConfigError) as caught:
        config.resolve_bridge_command()
    assert "[browser]" in str(caught.value)


def test_a_non_string_browser_value_is_need_config(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nprofile = 3\n')

    with pytest.raises(NeedConfigError) as caught:
        config.resolve_implementation()
    assert "profile" in str(caught.value)


def test_ignore_https_errors_defaults_false_and_supports_config_and_env(tmp_path, monkeypatch):
    assert config.resolve_implementation()["ignore_https_errors"] is False

    _write_config(tmp_path, monkeypatch, '[browser]\nignore_https_errors = true\n')
    assert config.resolve_implementation()["ignore_https_errors"] is True

    monkeypatch.setenv("AIR_BROWSER_IGNORE_HTTPS_ERRORS", "0")
    assert config.resolve_implementation()["ignore_https_errors"] is False

    monkeypatch.setenv("AIR_BROWSER_IGNORE_HTTPS_ERRORS", "true")
    assert config.resolve_implementation()["ignore_https_errors"] is True


def test_invalid_ignore_https_errors_raises_need_config(tmp_path, monkeypatch):
    _write_config(tmp_path, monkeypatch, '[browser]\nignore_https_errors = "yes"\n')
    with pytest.raises(NeedConfigError) as caught:
        config.resolve_implementation()
    assert "ignore_https_errors" in str(caught.value)

    _write_config(tmp_path, monkeypatch, '[browser]\nignore_https_errors = false\n')
    monkeypatch.setenv("AIR_BROWSER_IGNORE_HTTPS_ERRORS", "maybe")
    with pytest.raises(NeedConfigError) as caught:
        config.resolve_implementation()
    assert "AIR_BROWSER_IGNORE_HTTPS_ERRORS" in str(caught.value)

