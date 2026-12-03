"""``air login <平台>``：每平台独立 profile + 登录后自动检测。

流程（不代登、不碰密码、不读 cookie）：

1. 平台有检测适配器（x / xiaohongshu / douyin）时，先 :func:`is_logged_in` 看一眼：
   **已经登录就直接返回**，不重开浏览器、不折腾账号。
2. 没登录（或没检测过）→ 用 AIR 专属浏览器打开该平台的登录页，profile 落在
   ``~/.air/browser-profiles/<平台>``；用户自己在窗口里完成登录。
3. 窗口里每 2 秒跑一次平台判据，命中即认为登录完成，关掉窗口并写下状态缓存。

没有检测适配器的平台名（zhihu / weibo / bilibili / reddit / xueqiu / github）与任意
URL 走「打开登录页 + 等用户确认」模式（不自动判断是否已登录），仍复用
:mod:`air.bridge.login` 的老引导，只是 profile 也按平台分目录。
"""

from pathlib import Path

from ..bridge.errors import BridgeError
from ..bridge.login import (
    PLATFORM_URLS, explain_cookie_import, is_interactive, login_with_cdp,
    non_interactive_hint, run_login,
)
from .platforms import normalize_platform, platform_spec
from .profiles import profile_dir, write_login_state
from .session import is_logged_in, now_iso

#: 登录窗口最多等多久（秒）。陌生人扫码 / 收验证码都够用，超时就判没登成。
LOGIN_WAIT_S = 600.0
#: 登录前的现场检测预算（秒）：桥要起浏览器，给宽一点，但不至于让用户干等。
LOGIN_CHECK_S = 90.0


def _channel():
    from ..bridge import config

    try:
        return config.resolve_implementation().get("channel")
    except Exception:  # noqa: BLE001 - 配置坏了也要能进登录流程
        return None


def _predicate(spec, hit):
    """登录窗口里的就地判据：平台判据命中即登录完成。"""

    def check(page):
        value = page.evaluate("(() => {" + spec.detect_js + "})()")
        signals = (value or {}).get("signals") if isinstance(value, dict) else {}
        signals = signals if isinstance(signals, dict) else {}
        hit["signals"] = signals
        hit["logged_in"] = any(signals.get(name) for name in spec.login_signals)
        return hit["logged_in"]

    return check


def _platform_login(args, platform):
    spec = platform_spec(platform)
    profile = profile_dir(platform, create=True)
    mode = getattr(args, "mode", None)

    if mode == "import":
        return explain_cookie_import()
    if mode == "cdp":
        return login_with_cdp(spec.login_url, args)

    status = is_logged_in(platform, timeout=LOGIN_CHECK_S)
    if status.logged_in:
        return (f"{platform}：{status.detail}；检测于 {status.checked_at}。\n"
                f"profile：{profile}\n"
                "不需要重新登录。要换账号请先在浏览器里退出，再跑一次 air login。")
    if status.error_class in {"NEED_CONFIG", "TIMEOUT"}:
        # 桥没配好 / 检测没跑成：这时候开窗口只会让用户白登一次。
        raise BridgeError(
            status.error_class, "login_check_failed",
            f"{platform}：登录检测没跑成 —— {status.detail}\n"
            "先让桥可用（AIR_BRIDGE_CMD / AIR_BRIDGE_BIN，或装 Playwright），再跑 air login。")

    if mode is None and not is_interactive():
        raise BridgeError("INPUT_ERROR", "login_needs_tty", non_interactive_hint())

    from ..bridge.playwright import launch_login

    print(f"{platform}：当前未登录。用 AIR 专属浏览器打开 {spec.login_url}")
    print(f"profile：{profile}（登录态留在这里，之后长期复用）")
    print("在窗口里自己完成登录；检测到登录态后窗口会自动关闭（最多等 "
          f"{int(LOGIN_WAIT_S)}s）。")
    hit = {"logged_in": False, "signals": {}}
    final_url = launch_login(
        spec.login_url, profile=str(profile), channel=_channel(),
        wait_for=_predicate(spec, hit), timeout_s=LOGIN_WAIT_S)
    if not hit["logged_in"]:
        raise BridgeError(
            "NEED_CREDENTIAL", "login_not_detected",
            f"{platform}：窗口里没检测到登录态（最后停在 {final_url}）。\n"
            "登录完成后重跑 air login 会再检测一次。")
    hit_names = ", ".join(name for name, value in hit["signals"].items() if value)
    write_login_state(platform, {
        "platform": platform, "logged_in": True,
        "detail": f"已登录（air login 检测：{hit_names}）",
        "signals": hit["signals"], "final_url": final_url,
        "checked_at": now_iso(), "error_class": "",
    })
    return f"{platform}：已登录，profile 保存在 {profile}。"


def _legacy_login(args, target):
    """没有检测适配器的平台名 / 任意 URL：走「打开页面 + 等用户确认」模式。

    这类平台（zhihu / weibo / bilibili / reddit / xueqiu / github）没有登录判据，
    ``air login`` 只打开登录页让用户自己登、自己关窗口确认，不自动判断「是否已
    登录」——与 x / xiaohongshu / douyin 的自动检测不同。profile 仍按平台分目录。
    """
    name = (target or "").strip().lower()
    if name in PLATFORM_URLS:
        if not getattr(args, "profile", None):
            args = _with_profile(args, profile_dir(name, create=True))
        print(f"{name}：没有登录检测判据，走「打开登录页 + 等你自己确认」模式"
              "（不会自动判断是否已登录）。")
    return run_login(args)


def _with_profile(args, profile):
    import argparse

    values = dict(vars(args))
    values["profile"] = str(Path(profile))
    return argparse.Namespace(**values)


def run_platform_login(args):
    """``air login`` 的入口：平台名走新流程，其它走老引导。"""
    target = (getattr(args, "target", "") or "").strip()
    platform = normalize_platform(target)
    if platform is None:
        return _legacy_login(args, target)
    return _platform_login(args, platform)