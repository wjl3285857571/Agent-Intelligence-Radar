"""Environment and capability probe for AIR Research.

The offline probe never contacts upstreams and never prints credential values.
It reports what can run without a personal bridge, what needs the optional
bridge/login, and which external tools are missing.  Any live failure is
classified as one attempt only: a single HTTP 403 is not proof of a
datacenter-IP ban.
"""

from __future__ import annotations

import importlib.util
import os
import platform
import shutil
import sys
from datetime import datetime, timezone

from ..config import config_path


_BRIDGE_VARS = (
    "AIR_BROWSER_CMD", "AIR_BROWSER_CMD_X_POST", "AIR_BROWSER_CMD_X_TIMELINE",
    "AIR_BROWSER_CMD_REDDIT", "AIR_BROWSER_CMD_REDDIT_SEARCH",
    "AIR_BROWSER_CMD_DOUYIN", "AIR_BROWSER_CMD_DOUYIN_DETAIL",
    "AIR_BROWSER_CMD_XHS", "AIR_BROWSER_CMD_ZHIHU_SEARCH",
)

# scope = search / body / comments / subtitles.  "public" means no key/login
# required; "bridge" means a browser bridge (or login-capable browser) is
# needed; "optional_dependency" means a local CLI/module is needed;
# "archive" is public but not real-time.  These are product capabilities, not
# a claim that every upstream is reachable right now.
CAPABILITY_MATRIX = {
    "github": {
        "search": {"mode": "public", "channels": ["github_search"], "note": "匿名 REST；有速率限制"},
        "body": {"mode": "public", "channels": ["raw.githubusercontent.com", "github_tree", "github_releases"], "note": "匿名读取 README/目录/发布说明"},
        "comments": {"mode": "unsupported", "channels": [], "note": "当前调研不抓 GitHub 评论"},
        "subtitles": {"mode": "unsupported", "channels": [], "note": "不适用"},
    },
    "x": {
        "search": {"mode": "public", "channels": ["x_public_search"], "note": "公开索引搜索，免 Key；可能不是实时全量"},
        "body": {"mode": "public_or_bridge", "channels": ["x_thread", "fxtwitter", "vxtwitter", "x_browser"], "note": "公开 syndication/镜像优先，个人桥仅补充"},
        "comments": {"mode": "public_or_bridge", "channels": ["x_public_comments", "x_browser"], "note": "公开 Nitter 轮换，可见回复可能少于总数"},
        "subtitles": {"mode": "unsupported", "channels": [], "note": "不适用"},
    },
    "reddit": {
        "search": {"mode": "public_or_bridge", "channels": ["reddit_arctic_shift", "reddit_search"], "note": "公开归档可免桥；搜索页桥可补充但非必需"},
        "body": {"mode": "public_or_bridge", "channels": ["reddit_post_arctic_shift", "reddit_post_browser"], "note": "归档优先；新帖可能需公开页桥"},
        "comments": {"mode": "public_or_bridge", "channels": ["reddit_comments_arctic_shift", "reddit_comments_browser"], "note": "归档优先；可见楼层可能少于声明数"},
        "subtitles": {"mode": "unsupported", "channels": [], "note": "不适用"},
    },
    "douyin": {
        "search": {"mode": "bridge", "channels": ["douyin_search"], "note": "需要可用的游客/登录态浏览器桥"},
        "body": {"mode": "bridge", "channels": ["douyin_detail"], "note": "需要浏览器桥"},
        "comments": {"mode": "bridge", "channels": ["douyin_comments"], "note": "需要浏览器桥"},
        "subtitles": {"mode": "bridge", "channels": ["douyin_subtitle"], "note": "字幕/转写依赖桥或既有转写工具"},
    },
    "hackernews": {
        "search": {"mode": "public", "channels": ["hackernews_search"], "note": "公开接口/检索，免 Key"},
        "body": {"mode": "public", "channels": ["hackernews_item"], "note": "公开条目"},
        "comments": {"mode": "public", "channels": ["hackernews_item"], "note": "公开评论树"},
        "subtitles": {"mode": "unsupported", "channels": [], "note": "不适用"},
    },
    "arxiv": {
        "search": {"mode": "public", "channels": ["arxiv_search"], "note": "公开检索，免 Key"},
        "body": {"mode": "public", "channels": ["arxiv_paper"], "note": "公开摘要/论文页"},
        "comments": {"mode": "unsupported", "channels": [], "note": "不适用"},
        "subtitles": {"mode": "unsupported", "channels": [], "note": "不适用"},
    },
    "youtube": {
        "search": {"mode": "optional_dependency", "channels": ["search_youtube", "yt-dlp"], "note": "公开检索；依赖 yt-dlp 或浏览器桥"},
        "body": {"mode": "optional_dependency", "channels": ["yt-dlp"], "note": "字幕/简介优先"},
        "comments": {"mode": "unsupported", "channels": [], "note": "当前调研不抓评论"},
        "subtitles": {"mode": "optional_dependency", "channels": ["fetch_subtitle", "ytdlp_subtitle"], "note": "优先公开字幕；无字幕时需要转写能力"},
    },
}


def classify_probe_result(value=None, *, exception=None):
    """Classify one local/live capability attempt without blaming an IP."""
    text = str(exception if exception is not None else (value or ""))
    name = type(exception).__name__ if exception is not None else ""
    low = text.lower()
    if isinstance(exception, (ModuleNotFoundError, ImportError)) or name == "ModuleNotFoundError":
        return {"status": "missing_dependency", "error_class": "NEED_DEPENDENCY",
                "detail": text[:240], "ip_ban_inferred": False}
    if any(x in low for x in ("command not found", "no such file or directory", "executable not found",
                               "missing dependency", "not installed")):
        return {"status": "missing_dependency", "error_class": "NEED_DEPENDENCY",
                "detail": text[:240], "ip_ban_inferred": False}
    if any(x in low for x in ("need_config", "未配置浏览器桥", "未配置", "missing env")):
        return {"status": "missing_config", "error_class": "NEED_CONFIG",
                "detail": text[:240], "ip_ban_inferred": False}
    if any(x in low for x in ("need_credential", "needs_login", "login required", "请先登录",
                               "未登录", "unauthorized", "http 401")):
        return {"status": "login_required", "error_class": "NEED_CREDENTIAL",
                "detail": text[:240], "ip_ban_inferred": False}
    if "http 403" in low or "status 403" in low or "forbidden" in low or "access denied" in low:
        return {"status": "blocked_403", "error_class": "PLATFORM_BLOCKED",
                "detail": text[:240] + "；只说明本次请求被拒，不能断言机房 IP 被封",
                "ip_ban_inferred": False}
    if "http 429" in low or "status 429" in low or "too many requests" in low or "rate limit" in low:
        return {"status": "rate_limited_429", "error_class": "RATE_LIMITED",
                "detail": text[:240], "ip_ban_inferred": False}
    if "empty_result" in low or "no results" in low or "未找到" in low or "0 条" in low:
        return {"status": "empty_result", "error_class": "EMPTY_RESULT",
                "detail": text[:240], "ip_ban_inferred": False}
    if "timeout" in low or "timed out" in low:
        return {"status": "timeout", "error_class": "TIMEOUT",
                "detail": text[:240], "ip_ban_inferred": False}
    if exception is None and (value is None or value is True):
        return {"status": "ok", "error_class": None, "detail": "", "ip_ban_inferred": False}
    return {"status": "upstream_error", "error_class": "UPSTREAM_BROKEN",
            "detail": text[:240], "ip_ban_inferred": False}


def _bridge_presence(environ):
    set_vars = [name for name in _BRIDGE_VARS if str(environ.get(name) or "").strip()]
    return {"configured": bool(set_vars), "configured_variables": set_vars,
            "policy": "optional_supplement"}


def _dependencies(which=shutil.which, module_exists=None):
    module_exists = module_exists or (lambda name: importlib.util.find_spec(name) is not None)
    out = {}
    for name in ("yt-dlp", "ffmpeg", "node"):
        out[name] = bool(which(name)) if which else False
    for name in ("yt_dlp", "yaml"):
        try:
            out[name] = bool(module_exists(name))
        except (ImportError, ValueError):
            out[name] = False
    return out


def probe_environment(*, environ=None, system=None, machine=None, release=None,
                      which=shutil.which, module_exists=None, python_version=None):
    """Return a JSON-safe, offline capability snapshot."""
    environ = os.environ if environ is None else environ
    system = system or platform.system()
    machine = machine or platform.machine()
    release = release or platform.release()
    deps = _dependencies(which, module_exists)
    bridge = _bridge_presence(environ)
    if system == "Darwin":
        env_kind, muse_note = "macos", "个人电脑环境；真实 Muse VM 未在本机探测中验证"
    elif system == "Linux":
        env_kind = "linux"
        muse_note = ("Linux 环境；可能是 Muse VM，但仅凭本机探测不能确认真实 Muse VM，需在 VM 内复核"
                     if not environ.get("MUSE_VM_CONFIRMED") else "Linux 环境，用户已标注 Muse VM")
    else:
        env_kind, muse_note = system.lower() or "unknown", "未识别环境；真实 Muse VM 未验证"
    platforms = {}
    for platform_name, scopes in CAPABILITY_MATRIX.items():
        platforms[platform_name] = {}
        for scope, info in scopes.items():
            mode = info["mode"]
            if mode == "public":
                status = "public_ready"
            elif mode == "public_or_bridge":
                status = "public_ready" if bridge["configured"] else "public_ready_bridge_optional"
            elif mode == "bridge":
                status = "bridge_configured_unverified" if bridge["configured"] else "needs_bridge"
            elif mode == "optional_dependency":
                tool_ok = deps.get("yt-dlp") or bridge["configured"]
                status = "dependency_present_unverified" if tool_ok else "missing_dependency"
            else:
                status = "unsupported"
            platforms[platform_name][scope] = {
                "status": status, "mode": mode, "channels": list(info["channels"]),
                "note": info["note"], "live_verified": False,
            }
    return {
        "schema": "air.research.environment.v1",
        "probed_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "probe_mode": "offline_local",
        "runtime": {"system": system, "release": release, "machine": machine,
                    "python": python_version or sys.version.split()[0],
                    "environment_kind": env_kind,
                    "config_path": str(config_path()),
                    "config_exists": os.path.exists(os.path.expanduser(str(config_path()))),
                    "muse_vm_verified": False, "muse_vm_note": muse_note},
        "personal_bridge": bridge,
        "dependencies": deps,
        "platforms": platforms,
        "boundaries": [
            "离线能力探测只检查本机依赖、环境变量与产品能力，不请求上游，不打印任何密钥/命令内容。",
            "个人电脑桥仅作补充；禁桥隔离环境按 public/bridge 状态如实显示缺配置。",
            "单次 403 只记本次访问被拒，不推断为机房 IP 被封；429 记限流，后续按退避重试。",
            "真实 Muse VM 未在本机探测中验证；需在 VM 内运行同一命令复核。",
        ],
    }


def render_environment(report, as_json=False):
    if as_json:
        import json
        return json.dumps(report, ensure_ascii=False, indent=2)
    rt = report["runtime"]
    lines = ["AIR Research 环境适配（离线探测，不代表上游实时连通）", "",
             f"运行环境：{rt['system']} {rt['release']} / {rt['machine']}；Python {rt['python']}；"
             f"识别为 {rt['environment_kind']}；真实 Muse VM 已验证：{rt['muse_vm_verified']}",
             f"Muse 说明：{rt['muse_vm_note']}",
             f"个人桥：{'已配置（仅作补充，未验证连通）' if report['personal_bridge']['configured'] else '未配置（公开渠道仍优先）'}",
             "依赖：" + "，".join(f"{k}={'有' if v else '缺'}" for k, v in report["dependencies"].items()),
             "", "平台 | 检索 | 正文 | 评论 | 字幕", "--- | --- | --- | --- | ---"]
    for name, scopes in report["platforms"].items():
        lines.append(f"{name} | " + " | ".join(
            f"{scopes[s]['status']}" for s in ("search", "body", "comments", "subtitles")))
    lines.append("")
    lines.extend("- " + item for item in report["boundaries"])
    return "\n".join(lines)
