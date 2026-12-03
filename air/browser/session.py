"""登录检测：把平台判据编成一段 JS，通过**同一个桥**跑一次。

桥的解析复用 :func:`air.bridge.config.resolve_bridge_command`（``AIR_BRIDGE_CMD`` →
``AIR_BRIDGE_BIN`` → ``[browser]`` → 内置 Playwright），这一层不另造一套。跑法就是
桥协议本身：stdin 收 JS、stdout 读 ``__AIR_JSON__`` 标记行。

平台 profile 通过 ``AIR_BROWSER_PROFILE`` 传给内置桥（外部桥有自己的会话，忽略它）；
无头开关走 ``AIR_BROWSER_HEADLESS``。检测只读渲染后的 DOM 标记，不读 cookie、
不提交表单、不改账号设置。
"""

import json
import os
import subprocess
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from ..bridge import config as bridge_config
from ..bridge.errors import BridgeError
from ..bridge.runtime import MARKER
from .platforms import platform_spec
from .profiles import read_login_state, write_login_state

HEADLESS_ENV = "AIR_BROWSER_HEADLESS"
DEFAULT_TIMEOUT_S = 120.0
#: 页面加载后等渲染的毫秒数：三个平台都是 JS 应用，domcontentloaded 时导航还没出来。
SETTLE_MS = 4000
#: 探针在本进程内复用同一次检测结果的时长（doctor 一次跑 4 条 x 通道，只开一次页）。
RECHECK_SECONDS = 300.0
#: 状态缓存的有效期：超过就当没检测过（登录态会失效，缓存不能假装新鲜）。
CACHE_MAX_AGE_HOURS = 24.0

_recent = {}


@dataclass(frozen=True)
class LoginStatus:
    """一次登录检测的结论。``error_class`` 非空表示**没测成**（不是「未登录」）。"""

    platform: str
    logged_in: bool
    detail: str
    signals: dict = field(default_factory=dict)
    final_url: str = ""
    checked_at: str = ""
    error_class: str = ""

    @property
    def checked(self):
        return not self.error_class

    def as_cache(self):
        return {
            "platform": self.platform,
            "logged_in": self.logged_in,
            "detail": self.detail,
            "signals": self.signals,
            "final_url": self.final_url,
            "checked_at": self.checked_at,
            "error_class": self.error_class,
        }


def headless():
    """跑数时是否无头。默认无头；``AIR_BROWSER_HEADLESS`` 认 0/false/no/off 为有头。"""
    raw = (os.environ.get(HEADLESS_ENV) or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def bridge_command():
    """AIR 该执行的桥命令（list[str]）；没配好时抛 ``NeedConfigError``。"""
    return bridge_config.resolve_bridge_command()


def now_iso():
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _detect_js(spec, timeout_s):
    goto_ms = int(max(10.0, timeout_s - 5.0) * 1000)
    return (
        'const task = await taskSpace("air login check ' + spec.name + '");\n'
        'const page = task.page("p1");\n'
        "try {\n"
        "  await page.goto(" + json.dumps(spec.check_url) + ", "
        "{ waitUntil: \"domcontentloaded\", timeout: " + str(goto_ms) + " });\n"
        "  await page.waitForTimeout(" + str(SETTLE_MS) + ");\n"
        "  const r = await page.evaluate(() => {" + spec.detect_js + "});\n"
        '  console.log(' + json.dumps(MARKER) + " + JSON.stringify({ ok: true, result: r }));\n"
        "} catch (error) {\n"
        '  console.log(' + json.dumps(MARKER) + " + JSON.stringify({"
        ' error_class: \"UPSTREAM_BROKEN\", reason: \"page_load_failed\",'
        ' detail: String((error && error.message) || error) }));\n'
        "}\n"
    )


def _marked_payload(text):
    payload = None
    for line in (text or "").splitlines():
        if line.startswith(MARKER):
            payload = line[len(MARKER):].strip()
    if payload is None:
        return None
    try:
        parsed = json.loads(payload)
    except json.JSONDecodeError:
        return None
    return parsed if isinstance(parsed, dict) else None


def _payload_from_output(stdout, stderr):
    """读桥输出里最后一条标记行：先 stdout，再 stderr。

    协议写的是 stdout，但外部桥（如 Ego Lite）把 console 输出打到 stderr ——
    仓库里的示例脚本一直用 ``2>&1`` 合并两路，所以这里也接受 stderr，
    只是排在 stdout 之后。没有标记行或不是 JSON 对象都算坏输出。
    """
    return _marked_payload(stdout) or _marked_payload(stderr)


def _bridge_env(platform):
    env = dict(os.environ)
    env["AIR_BROWSER_PROFILE"] = str(profile_dir_for(platform))
    env[HEADLESS_ENV] = "1" if headless() else "0"
    return env


def profile_dir_for(platform):
    """检测用的 profile 目录：**不**顺手建目录（浏览器自己会建，别为读一次检测落空目录）。"""
    from .profiles import profile_dir

    return profile_dir(platform)


def is_logged_in(platform, *, timeout=DEFAULT_TIMEOUT_S, bridge=None):
    """该平台当前是否已登录（真跑一次检测）。

    返回 :class:`LoginStatus`。桥没配好 / 跑挂 / 超时都进 ``error_class``，
    **不**把「没测成」混成「未登录」—— 探针据此区分 NEED_CONFIG 与 NEED_CREDENTIAL。
    """
    try:
        spec = platform_spec(platform)
    except KeyError:
        raise BridgeError(
            "INPUT_ERROR", "no_login_adapter",
            f"平台 {platform!r} 没有登录检测适配器（现有：x / xiaohongshu / douyin）。") from None

    try:
        command = list(bridge) if bridge else bridge_command()
    except Exception as exc:  # NeedConfigError 等配置层错误
        return LoginStatus(
            platform=spec.name, logged_in=False,
            detail=getattr(exc, "detail", "") or str(exc),
            checked_at=now_iso(), error_class="NEED_CONFIG")

    started = time.monotonic()
    try:
        completed = subprocess.run(
            command, input=_detect_js(spec, timeout), capture_output=True, text=True,
            timeout=timeout, check=False, env=_bridge_env(spec.name),
        )
    except subprocess.TimeoutExpired:
        return LoginStatus(
            platform=spec.name, logged_in=False,
            detail=f"桥在 {timeout:g}s 内没有答复（页面太慢或浏览器没起来）",
            checked_at=now_iso(), error_class="TIMEOUT")
    except (OSError, ValueError) as exc:
        return LoginStatus(
            platform=spec.name, logged_in=False,
            detail=f"桥命令无法执行：{command[0] if command else ''}（{exc}）",
            checked_at=now_iso(), error_class="NEED_CONFIG")

    payload = _payload_from_output(completed.stdout, completed.stderr)
    if payload is None:
        return LoginStatus(
            platform=spec.name, logged_in=False,
            detail=(completed.stderr or "").strip()[-300:] or "桥没有输出标记行",
            checked_at=now_iso(), error_class="UPSTREAM_BROKEN")
    if payload.get("error_class"):
        return LoginStatus(
            platform=spec.name, logged_in=False,
            detail=str(payload.get("detail") or payload.get("reason") or "bridge_error"),
            checked_at=now_iso(), error_class=str(payload["error_class"]))

    raw_result = payload.get("result")
    result = raw_result if isinstance(raw_result, dict) else {}
    raw_signals = result.get("signals")
    signals = raw_signals if isinstance(raw_signals, dict) else {}
    hits = [name for name in spec.login_signals if signals.get(name)]
    status = LoginStatus(
        platform=spec.name,
        logged_in=bool(hits),
        detail=(f"已登录（信号：{', '.join(hits)}）" if hits
                else "未登录：页面没有登录后才有的元素"),
        signals=signals,
        final_url=str(result.get("final_url") or ""),
        checked_at=now_iso(),
    )
    write_login_state(spec.name, dict(status.as_cache(), elapsed_ms=round(
        (time.monotonic() - started) * 1000, 2)))
    _recent[spec.name] = (time.monotonic(), status)
    return status


def cached_login_state(platform, *, max_age_hours=CACHE_MAX_AGE_HOURS):
    """读上次检测结果；过期或没有返回 ``None``。"""
    payload = read_login_state(platform)
    if not payload:
        return None
    checked_at = str(payload.get("checked_at") or "")
    try:
        stamp = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    age_hours = (datetime.now(timezone.utc) - stamp).total_seconds() / 3600.0
    if age_hours > max_age_hours:
        return None
    raw_signals = payload.get("signals")
    return LoginStatus(
        platform=str(payload.get("platform") or platform),
        logged_in=bool(payload.get("logged_in")),
        detail=str(payload.get("detail") or ""),
        signals=raw_signals if isinstance(raw_signals, dict) else {},
        final_url=str(payload.get("final_url") or ""),
        checked_at=checked_at,
        error_class=str(payload.get("error_class") or ""),
    )


def checked_or_cached(platform, *, timeout=DEFAULT_TIMEOUT_S):
    """先真跑一次；跑不成（超时 / 桥抖）才回落到 24 小时内的缓存。

    探针用它：doctor 的预算有限，但**不拿缓存冒充现场结论** —— 缓存命中时 detail
    里写明检测时间；现场跑通就以现场为准。
    """
    key = str(platform or "").strip().lower()
    recent = _recent.get(key)
    if recent is not None and time.monotonic() - recent[0] < RECHECK_SECONDS:
        return recent[1]
    status = is_logged_in(platform, timeout=timeout)
    if status.checked or status.error_class == "NEED_CONFIG":
        return status
    cached = cached_login_state(platform)
    if cached is not None:
        return LoginStatus(
            platform=cached.platform, logged_in=cached.logged_in,
            detail=f"{cached.detail}（现场检测没跑成：{status.error_class}；"
                   f"以下是 {cached.checked_at} 的结果）",
            signals=cached.signals, final_url=cached.final_url,
            checked_at=cached.checked_at, error_class=cached.error_class)
    return status