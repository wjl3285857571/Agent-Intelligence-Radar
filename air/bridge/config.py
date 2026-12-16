"""浏览器桥的配置解析（仓库外 ``~/.config/air/config.toml`` 的 ``[browser]`` 段）。

两级解析，别混：

- **AIR 该跑什么桥**（:func:`resolve_bridge_command`）——三级优先：
  ``AIR_BRIDGE_CMD`` → ``AIR_BRIDGE_BIN`` → 配置文件 ``[browser]``（``custom-bridge``
  的 ``command``，或 ``playwright`` / ``cdp`` 指向内置实现）→ 默认 ``playwright``。
- **内置桥自己用哪个实现**（:func:`resolve_implementation`）——看 ``AIR_BROWSER_MODE``
  → ``[browser].mode`` → 默认 ``playwright``。刻意**不**读 ``AIR_BRIDGE_CMD``：那个变量
  的值可能就是 ``python -m air.bridge run`` 本身，读了会解析成自己（无限递归）。

配置文件只在仓库外；仓库里只有 ``examples/config.toml.example`` 占位模板。
"""

import os
import shlex
import sys
from pathlib import Path

from ..config import NeedConfigError, config_path, load_config

MODES = ("playwright", "cdp", "custom-bridge")
IMPLEMENTATIONS = ("playwright", "cdp")
DEFAULT_MODE = "playwright"
DEFAULT_PROFILE = "~/.air/browser-profile"
DEFAULT_CDP_URL = "http://127.0.0.1:9222"

MODE_ENV = "AIR_BROWSER_MODE"
PROFILE_ENV = "AIR_BROWSER_PROFILE"
CDP_URL_ENV = "AIR_BROWSER_CDP_URL"
CHANNEL_ENV = "AIR_BROWSER_CHANNEL"
IGNORE_HTTPS_ERRORS_ENV = "AIR_BROWSER_IGNORE_HTTPS_ERRORS"
PROXY_ENV = "AIR_BROWSER_PROXY"
BRIDGE_CMD_ENV = "AIR_BRIDGE_CMD"
BRIDGE_BIN_ENV = "AIR_BRIDGE_BIN"

# 内置实现被当成 AIR_BRIDGE_CMD 时的命令行（不含任何本机路径）。
BUILTIN_COMMAND = (sys.executable, "-m", "air.bridge", "run")


def _config_hint():
    return f"配置文件 {config_path()} 的 [browser] 段"


def _section():
    """``[browser]`` 段；缺失返回 ``{}``，类型不对抛 NEED_CONFIG。"""
    section = load_config().get("browser")
    if section is None:
        return {}
    if not isinstance(section, dict):
        raise NeedConfigError(
            f"{_config_hint()}必须是一个表（table），现在是 {type(section).__name__}。")
    return section


def _value(key):
    """``[browser].<key>`` 的字符串值；缺失返回 ``None``，类型不对抛 NEED_CONFIG。"""
    value = _section().get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise NeedConfigError(
            f"{_config_hint()}的 {key} 必须是字符串，现在是 {type(value).__name__}。")
    return value.strip() or None


def _bool_value(key):
    """``[browser].<key>`` 的布尔值；缺失返回 ``None``，类型不对抛 NEED_CONFIG。"""
    value = _section().get(key)
    if value is None:
        return None
    if not isinstance(value, bool):
        raise NeedConfigError(
            f"{_config_hint()}的 {key} 必须是布尔值（true / false），现在是 {type(value).__name__}。")
    return value


def _bool_env(name):
    raw = _env(name)
    if raw is None:
        return None
    lowered = raw.lower()
    if lowered in {"1", "true", "yes", "on"}:
        return True
    if lowered in {"0", "false", "no", "off"}:
        return False
    raise NeedConfigError(
        f"环境变量 {name} = {raw!r} 不是合法布尔值；可选 true / false / 1 / 0。")


def _env(name):
    return (os.environ.get(name) or "").strip() or None


def _mode_or_error(raw, *, source):
    if raw not in MODES:
        raise NeedConfigError(
            f"{source}：mode = {raw!r} 不认识；可选值：{' | '.join(MODES)}。")
    return raw


def resolve_bridge_command():
    """AIR 该执行的桥命令（list[str]）：环境变量 → 配置 → 默认内置 playwright。

    ``AIR_BRIDGE_CMD`` 是整条命令（按 shell 语义切分）；``AIR_BRIDGE_BIN`` 只换可执行
    文件名，沿用 ``$BIN nodejs`` 的约定（与 ``examples/browser_bridge/bridge_common.sh``
    的 ``air_bridge_run`` 一致）。
    """
    command = _env(BRIDGE_CMD_ENV)
    if command:
        parsed = shlex.split(command)
        if not parsed:
            raise NeedConfigError(f"{BRIDGE_CMD_ENV} 是空的，没法执行。")
        return parsed
    binary = _env(BRIDGE_BIN_ENV)
    if binary:
        return [binary, "nodejs"]
    mode = _mode_or_error(_value("mode") or DEFAULT_MODE, source=_config_hint())
    if mode == "custom-bridge":
        configured = _value("command")
        if not configured:
            raise NeedConfigError(
                f"{_config_hint()}写了 mode = \"custom-bridge\"，但没有 command。\n"
                f"把自定义桥的整条命令写进 [browser].command，或改用 mode = \"playwright\"。")
        return shlex.split(configured)
    # playwright / cdp 都由内置 CLI 承担，换实现靠 AIR_BROWSER_MODE 或配置决定。
    return list(BUILTIN_COMMAND)


def resolve_browser_proxy():
    """浏览器可选代理：``AIR_BROWSER_PROXY`` → ``[browser].proxy`` → ``None``。"""
    return _env(PROXY_ENV) or _value("proxy")


def resolve_ignore_https_errors():
    """是否忽略 HTTPS 证书错误：``AIR_BROWSER_IGNORE_HTTPS_ERRORS`` → ``[browser].ignore_https_errors`` → ``False``。"""
    env_ignore = _bool_env(IGNORE_HTTPS_ERRORS_ENV)
    cfg_ignore = _bool_value("ignore_https_errors")
    return env_ignore if env_ignore is not None else bool(cfg_ignore)


def resolve_implementation():
    """内置桥用哪个实现，返回 ``{"mode", "profile", "cdp_url", "channel"}``。

    环境变量 ``AIR_BROWSER_MODE`` / ``AIR_BROWSER_PROFILE`` / ``AIR_BROWSER_CDP_URL`` /
    ``AIR_BROWSER_CHANNEL`` 逐项覆盖 ``[browser]`` 段；都没有就用默认值。
    """
    mode = _mode_or_error(
        _env(MODE_ENV) or _value("mode") or DEFAULT_MODE, source="浏览器桥 mode")
    if mode == "custom-bridge":
        raise NeedConfigError(
            "mode = \"custom-bridge\" 时不走内置桥：请把自定义命令配成 AIR_BRIDGE_CMD，"
            "或改用 mode = \"playwright\" / \"cdp\"。")
    profile = _env(PROFILE_ENV) or _value("profile") or DEFAULT_PROFILE
    cdp_url = _env(CDP_URL_ENV) or _value("cdp_url") or DEFAULT_CDP_URL
    channel = _env(CHANNEL_ENV) or _value("channel")
    env_ignore = _bool_env(IGNORE_HTTPS_ERRORS_ENV)
    cfg_ignore = _bool_value("ignore_https_errors")
    ignore_https_errors = (
        env_ignore if env_ignore is not None else bool(cfg_ignore)
    )
    return {
        "mode": mode,
        "profile": str(Path(profile).expanduser()),
        "cdp_url": cdp_url,
        "channel": channel,
        "ignore_https_errors": ignore_https_errors,
    }
