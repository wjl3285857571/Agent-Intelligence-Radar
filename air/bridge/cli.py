"""``python -m air.bridge run``：桥协议的进程入口。

stdin 收一段 JS，stdout 出**恰好一行** ``__AIR_JSON__{...}``；失败时 stdout 上是一个
带 ``error_class`` / ``reason`` 的标记行，stderr 上是能照做的人话，退出码非零。
"""

import argparse
import os
import shlex
import sys
import traceback

from . import config, runtime
from .errors import BridgeError


def _resolve(mode=None, *, profile=None, cdp_url=None, channel=None):
    implementation = config.resolve_implementation()
    if mode:
        implementation["mode"] = mode
    if profile:
        implementation["profile"] = profile
    if cdp_url:
        implementation["cdp_url"] = cdp_url
    if channel:
        implementation["channel"] = channel
    return implementation


def _headless():
    """``AIR_BROWSER_HEADLESS``：默认无头；0/false/no/off 走有头。"""
    raw = (os.environ.get("AIR_BROWSER_HEADLESS") or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def execute(source, *, mode=None, profile=None, cdp_url=None, channel=None,
            timeout=300.0):
    """跑一段 JS，返回 payload dict。实现按 mode 惰性导入。"""
    implementation = _resolve(mode, profile=profile, cdp_url=cdp_url, channel=channel)
    if implementation["mode"] == "cdp":
        from . import cdp
        return cdp.run_js(source, cdp_url=implementation["cdp_url"], timeout=timeout)
    from . import playwright
    kwargs = {
        "profile": implementation["profile"],
        "channel": implementation["channel"],
        "headless": _headless(),
        "timeout": timeout,
    }
    if implementation.get("ignore_https_errors"):
        kwargs["ignore_https_errors"] = True
    return playwright.run_js(source, **kwargs)


def as_bridge_error(exc):
    """把配置层错误（``NeedConfigError``）也收成桥错误，保证输出形状一致。"""
    if isinstance(exc, BridgeError):
        return exc
    declared = getattr(exc, "error_class", None)
    if declared:
        return BridgeError(declared, "bridge_error", str(exc))
    return BridgeError("UPSTREAM_BROKEN", "bridge_error",
                       f"{type(exc).__name__}: {exc}")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m air.bridge")
    subparsers = parser.add_subparsers(dest="command", required=True)
    run_parser = subparsers.add_parser(
        "run", help="读 stdin 的 JS，在浏览器里跑完，stdout 出一行 __AIR_JSON__{...}")
    run_parser.add_argument("--mode", choices=config.IMPLEMENTATIONS,
                            help="覆盖配置里的 [browser].mode")
    run_parser.add_argument("--profile", help="覆盖 Playwright 持久化 profile 目录")
    run_parser.add_argument("--cdp-url", help="覆盖 CDP 调试端口地址")
    run_parser.add_argument("--channel", help="Playwright 浏览器通道（如 chrome）")
    run_parser.add_argument("--timeout", type=float, default=300.0)
    subparsers.add_parser(
        "command", help="打印 AIR 该用的桥命令（三级优先：env → [browser] → 内置 playwright）")
    args = parser.parse_args(argv)

    if args.command == "command":
        try:
            print(shlex.join(config.resolve_bridge_command()))
        except Exception as exc:  # noqa: BLE001 - 配置错误要能照做，不要 traceback
            error = as_bridge_error(exc)
            print(f"{error.error_class}: {error.detail or error.reason}", file=sys.stderr)
            return 1
        return 0

    source = sys.stdin.read()
    try:
        if not source.strip():
            raise BridgeError("INPUT_ERROR", "empty_script", "stdin 里没有 JS。")
        payload = execute(
            source, mode=args.mode, profile=args.profile, cdp_url=args.cdp_url,
            channel=args.channel, timeout=args.timeout)
    except Exception as exc:  # noqa: BLE001 - 桥的契约是结构化失败，不是 traceback
        error = as_bridge_error(exc)
        sys.stdout.write(runtime.marked_line(
            {"error_class": error.error_class, "reason": error.reason}) + "\n")
        sys.stdout.flush()
        print(f"{error.error_class}: {error.detail or error.reason}", file=sys.stderr)
        if not isinstance(exc, BridgeError) and (
                (os.environ.get("AIR_BRIDGE_DEBUG") or "").strip()):
            traceback.print_exc()
        return 1
    sys.stdout.write(runtime.marked_line(payload) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
