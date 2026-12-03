"""每平台一个独立 profile 目录。

登录态是浏览器 profile 里的东西：两个平台共用一个目录，轻则互相覆盖 cookie，
重则一边登出把另一边带下线。所以这一层按平台分目录：

    ~/.air/browser-profiles/x/
    ~/.air/browser-profiles/xiaohongshu/
    ~/.air/browser-profiles/douyin/

根目录可用 ``AIR_BROWSER_PROFILES_DIR`` 换位置（``[browser].profile`` 仍是**单**
profile 的旧配置，只在没走平台目录时使用）。目录里除了浏览器自己的文件，只有一份
``login-state.json``：登录检测的时间戳与信号（**不含** cookie / token）。
"""

import json
import os
from pathlib import Path

from .platforms import normalize_platform

ROOT_ENV = "AIR_BROWSER_PROFILES_DIR"
DEFAULT_ROOT = "~/.air/browser-profiles"
STATE_FILE = "login-state.json"


def profiles_root():
    raw = (os.environ.get(ROOT_ENV) or "").strip() or DEFAULT_ROOT
    return Path(raw).expanduser()


def _safe_name(platform):
    """平台名当目录名：只允许小写字母数字下划线和连字符，防路径穿越。"""
    raw = (platform or "").strip().lower()
    normalized = normalize_platform(raw) or raw
    safe = "".join(ch for ch in normalized if ch.isalnum() or ch in "-_")
    if not safe or safe != normalized:
        raise ValueError(f"platform name cannot be used as a profile directory: {platform!r}")
    return safe


def profile_dir(platform, *, create=False):
    """该平台的 profile 目录（``create=True`` 时顺手建出来）。"""
    path = profiles_root() / _safe_name(platform)
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def read_login_state(platform):
    """上次登录检测的结果（``None`` = 还没检测过）；坏文件按没检测过处理。"""
    path = profile_dir(platform) / STATE_FILE
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return payload if isinstance(payload, dict) else None


def write_login_state(platform, payload):
    """落盘登录检测结果（只写状态与信号，不写任何凭据）。"""
    directory = profile_dir(platform, create=True)
    path = directory / STATE_FILE
    try:
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    except OSError:
        # 状态缓存写不进去不影响本次结论：is_logged_in 的返回值才是权威。
        return None
    return path
