"""共享浏览器登录层：profile、登录检测、无头开关、外部桥、节流。

这一层把「要登录态的浏览器通道」共同的部分收成一处，通道自己只留平台判据：

- **profile 管理**（:mod:`air.browser.profiles`）—— 每个平台一个独立 profile 目录
  ``~/.air/browser-profiles/<平台>``，登录一次长期复用，互不干扰。
- **登录检测**（:func:`is_logged_in`）—— 平台判据（:mod:`air.browser.platforms`）
  编成一段 JS，通过同一个桥跑一次，返回结构化登录状态。判据只看「登录后才有的
  元素」，不读 cookie、不填凭据。
- **无头开关**（:func:`headless`）—— ``AIR_BROWSER_HEADLESS``：跑数默认无头，
  ``air login`` 强制有头。
- **外部桥** —— ``AIR_BRIDGE_CMD`` / ``AIR_BRIDGE_BIN`` 优先，未配置时退到内置
  Playwright（可选依赖）。解析逻辑复用 :mod:`air.bridge.config`，这一层不重复实现。
- **节流与并发**（:func:`slot`）—— 同平台 ≤2、全局 ≤4（照搬 agent-reach 的策略），防封。
"""

from .login import run_platform_login
from .platforms import PLATFORMS, has_login_adapter, login_url, normalize_platform, platform_spec
from .profiles import profile_dir, profiles_root
from .session import LoginStatus, bridge_command, headless, is_logged_in
from .throttle import limits, platform_of_url, slot

__all__ = [
    "LoginStatus", "PLATFORMS", "bridge_command", "has_login_adapter", "headless",
    "is_logged_in", "limits", "login_url", "normalize_platform", "platform_of_url",
    "platform_spec", "profile_dir", "profiles_root", "run_platform_login", "slot",
]
