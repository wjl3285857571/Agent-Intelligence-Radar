"""``air login <platform|url>``：首次引导。

三件事，按用户的选择走：

1. **AIR 专属浏览器**（推荐）—— 有头浏览器打开登录页，用户自己登录；profile 留在
   ``~/.air/browser-profile``，之后每次运行都复用它，不碰日常浏览器。
2. **接管已登录的浏览器** —— 探测 CDP 调试端口；不通就打印 macOS / Linux / Windows
   各一条具体启动命令。
3. **从浏览器导入 cookie** —— **本版不实现**，只打印为什么默认不读 cookie 与安全边界。

非交互环境（stdin/stdout 不是 TTY）直接报错，并给出 ``--mode playground|cdp|import``
等价的非交互参数。
"""

import os
import platform as platform_module
import shlex
import shutil
import sys
from pathlib import Path

from . import config
from .errors import BridgeError

PLATFORM_URLS = {
    "zhihu": "https://www.zhihu.com/signin",
    "weibo": "https://weibo.com/login.php",
    "x": "https://x.com/login",
    "twitter": "https://x.com/login",
    "douyin": "https://www.douyin.com/",
    "xiaohongshu": "https://www.xiaohongshu.com/",
    "xhs": "https://www.xiaohongshu.com/",
    "bilibili": "https://passport.bilibili.com/login",
    "reddit": "https://www.reddit.com/login",
    "xueqiu": "https://xueqiu.com/",
    "github": "https://github.com/login",
    "linkedin": "https://www.linkedin.com/login",
    "facebook": "https://www.facebook.com/login",
    "instagram": "https://www.instagram.com/accounts/login/",
    "boss": "https://www.zhipin.com/web/user/?ka=header-login",
    "liepin": "https://www.liepin.com/",
    "douban": "https://accounts.douban.com/passport/login",
    "xianyu": "https://www.goofish.com/login",
    "goofish": "https://www.goofish.com/login",
    "maimai": "https://maimai.cn/platform/login",
    "zhipin": "https://www.zhipin.com/web/user/?ka=header-login",
}

COOKIE_EXPLANATION = """\
[3] 从浏览器导入 cookie —— 本版不实现，原因如下：

  1. 浏览器把 cookie 加密存在自己的 profile 里（macOS 用 Keychain 里的密钥），
     解密它等于绕过浏览器的安全边界；换机器/换浏览器版本就会失效。
  2. 把 cookie 复制到别处是一个长期有效的登录凭证副本：一旦落进日志、备份、
     同步盘，就等于账号被复制走了一份。
  3. 复制过程中的任何一次误写（明文文件、命令行参数、git）都难以挽回。

所以默认只走「给 AIR 一个专属 profile」或「CDP 接管你自己开着的浏览器」这两条：
登录态留在浏览器自己的沙盒里，AIR 只是驱动它。真要导入 cookie，需要单独立项，
并把「凭证不落盘、用完即弃、显式确认」写成硬约束。
"""


def login_target(value):
    """把 ``<平台名|URL>`` 归一成登录页 URL。"""
    raw = (value or "").strip()
    if not raw:
        raise BridgeError(
            "INPUT_ERROR", "missing_target",
            "用法：air login <平台名|登录页 URL>，平台名如 " + " / ".join(sorted(PLATFORM_URLS)))
    if raw.startswith(("http://", "https://")):
        return raw
    key = raw.lower()
    if key in PLATFORM_URLS:
        return PLATFORM_URLS[key]
    raise BridgeError(
        "INPUT_ERROR", "unknown_platform",
        f"不认识的平台 {raw!r}。可用平台：{', '.join(sorted(PLATFORM_URLS))}；"
        "也可以直接给一个登录页 URL。")


def _app_paths(system):
    if system == "Darwin":
        apps = {"Chrome": "Google Chrome", "Edge": "Microsoft Edge",
                "Brave": "Brave Browser", "Firefox": "Firefox", "Safari": "Safari"}
        roots = (Path("/Applications"), Path.home() / "Applications")
        return {name: [root / f"{app}.app" for root in roots] for name, app in apps.items()}
    if system == "Windows":
        roots = [Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")),
                 Path(os.environ.get("LOCALAPPDATA", r"C:\Users\User\AppData\Local"))]
        return {
            "Chrome": [root / "Google/Chrome/Application/chrome.exe" for root in roots],
            "Edge": [root / "Microsoft/Edge/Application/msedge.exe" for root in roots],
            "Brave": [root / "BraveSoftware/Brave-Browser/Application/brave.exe"
                      for root in roots],
            "Firefox": [root / "Mozilla Firefox/firefox.exe" for root in roots],
        }
    return {}


def detect_browsers(system=None, exists=os.path.exists, which=shutil.which):
    """探测本机装了哪些浏览器，返回名字列表（探测不到就不列，不猜）。"""
    system = system or platform_module.system()
    if system == "Linux":
        found = []
        for name, binaries in (
                ("Chrome", ("google-chrome", "google-chrome-stable", "chromium")),
                ("Edge", ("microsoft-edge",)),
                ("Brave", ("brave-browser",)),
                ("Firefox", ("firefox",))):
            if any(which(binary) for binary in binaries):
                found.append(name)
        return found
    return [name for name, paths in _app_paths(system).items()
            if any(exists(path) for path in paths)]


def is_interactive():
    """stdin / stdout 都是 TTY 才问 1/2/3；否则给非交互参数。"""
    try:
        return bool(sys.stdin.isatty() and sys.stdout.isatty())
    except (AttributeError, ValueError):
        return False


def non_interactive_hint():
    return (
        "air login 需要终端交互（在 1 / 2 / 3 里选一个）。非交互环境请直接给参数：\n"
        "  --mode playwright   用 AIR 专属浏览器 profile（推荐）\n"
        "  --mode cdp          接管已开调试端口的浏览器\n"
        "  --mode import       只打印 cookie 导入的安全说明（本版不实现导入）")


def cdp_relaunch_commands(cdp_url="http://127.0.0.1:9222"):
    """如何以调试模式重启浏览器：三个平台各一条具体命令。"""
    try:
        port = int(str(cdp_url).rstrip("/").rsplit(":", 1)[-1])
    except ValueError:
        port = 9222
    return {
        "macOS": 'open -na "Google Chrome" --args --remote-debugging-port={port}'.format(port=port),
        "Linux": "google-chrome --remote-debugging-port={port}".format(port=port),
        "Windows": ('"C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" '
                    '--remote-debugging-port={port}').format(port=port),
    }


def _prompt_mode(browsers):
    print("本机探测到的浏览器：" + ("、".join(browsers) if browsers else "没有探测到（不影响第 1 项）"))
    print()
    print("[1] 用 AIR 专属浏览器（推荐）—— 不影响你日常浏览器，登录一次长期复用")
    print("[2] 接管我已登录的浏览器（需以 --remote-debugging-port 启动）")
    print("[3] 从浏览器导入 cookie（高级，不推荐）—— 见 README 的安全说明")
    while True:
        try:
            choice = input("选一个 [1/2/3]（直接回车 = 1）：").strip() or "1"
        except EOFError as exc:
            raise BridgeError("INPUT_ERROR", "login_needs_tty", non_interactive_hint()) from exc
        if choice in {"1", "2", "3"}:
            return {"1": "playwright", "2": "cdp", "3": "import"}[choice]
        print("只认 1 / 2 / 3。")


def _implementation(args):
    try:
        resolved = config.resolve_implementation()
    except Exception:  # noqa: BLE001 - 配置坏了也要能进入引导
        resolved = {"profile": config.DEFAULT_PROFILE,
                    "cdp_url": config.DEFAULT_CDP_URL, "channel": None}
    return resolved


def login_with_profile(target, args):
    resolved = _implementation(args)
    profile = Path(args.profile or resolved["profile"]).expanduser()
    from .playwright import launch_login

    print(f"用 AIR 专属浏览器打开：{target}")
    print(f"profile：{profile}（登录态留在这里，之后长期复用）")
    print("在浏览器里完成登录后，关掉那个浏览器窗口即可。")
    launch_kwargs = {"profile": str(profile), "channel": resolved.get("channel")}
    if resolved.get("ignore_https_errors"):
        launch_kwargs["ignore_https_errors"] = True
    final_url = launch_login(target, **launch_kwargs)
    print(f"已关闭。登录态保存在 {profile}。")
    if final_url and final_url != target:
        print(f"（浏览器最后停在 {final_url}）")
    return ("无需额外配置：默认就是 mode = \"playwright\"。\n"
            "把桥指过去：export AIR_BRIDGE_CMD=\"" +
            shlex.join(config.resolve_bridge_command()) + "\"")


def login_with_cdp(target, args):
    from .cdp import probe

    resolved = _implementation(args)
    cdp_url = args.cdp_url or resolved["cdp_url"]
    info = probe(cdp_url)
    if info is None:
        commands = cdp_relaunch_commands(cdp_url)
        lines = [f"调试端口 {cdp_url} 连不上。先完全退出浏览器，再这样启动："]
        lines += [f"  {name}: {command}" for name, command in commands.items()]
        lines.append("Chrome 136 起默认 profile 不允许开调试端口："
                     "加 --user-data-dir=/tmp/air-cdp-profile 用干净 profile"
                     "（那里没有你日常的登录态，得重新登录一次）。")
        raise BridgeError("UPSTREAM_BROKEN", "cdp_unreachable",
                          "\n".join(lines) + "\n端口不通时，登录页地址：" + target)
    browser = info.get("Browser") or info.get("webSocketDebuggerUrl") or "浏览器"
    print(f"调试端口可达：{browser}")
    print("在你自己那个浏览器里打开登录页完成登录：" + target)
    return ('[browser]\nmode = "cdp"\ncdp_url = "' + cdp_url + '"\n')


def explain_cookie_import():
    print(COOKIE_EXPLANATION)
    return "本版没有实现导入；想用登录态请选 1 或 2。"


def run_login(args):
    """``air login`` 的主流程；返回给终端打印的一句收尾说明。"""
    target = login_target(args.target)
    mode = getattr(args, "mode", None)
    if mode is None:
        if not is_interactive():
            raise BridgeError("INPUT_ERROR", "login_needs_tty", non_interactive_hint())
        mode = _prompt_mode(detect_browsers())
    if mode == "playwright":
        return login_with_profile(target, args)
    if mode == "cdp":
        return login_with_cdp(target, args)
    return explain_cookie_import()


__all__ = [
    "COOKIE_EXPLANATION", "PLATFORM_URLS", "cdp_relaunch_commands", "detect_browsers",
    "explain_cookie_import", "is_interactive", "login_target", "login_with_cdp",
    "login_with_profile", "non_interactive_hint", "run_login",
]
