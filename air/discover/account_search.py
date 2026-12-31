"""登录态搜索通道：统一契约与登录门，未登录如实报缺凭据。

本模块只做三件事：把关键词拼成平台搜索页 URL、跑一次登录态桥、按 AIR 既有的
``{"results": [...]}`` 契约归一成候选。**平台响应结构的解析放在桥里**，AIR 侧
只消费契约样本（见 ``tests/air/fixtures/login_skeleton/``），所以这里不会对着
未捕获的上游结构写解析——拿不到可信样本的平台不注册通道。

登录态怎么判（顺序固定）：

1. 没有配置桥命令 → ``NEED_CONFIG``，detail 点名该设哪个环境变量——**不是**
   ``NEED_CREDENTIAL``：缺的是配置，不是登录态，别让已登录的人去重新登录；
2. 桥报告 ``login_required`` / ``login_wall`` → ``NEED_CREDENTIAL``；
3. 结果为空但拿不到 ``authenticated: true`` 的正证据 → ``NEED_CREDENTIAL``：
   登录墙绝不伪装成空结果（``EMPTY_RESULT``），也不报上游损坏；
4. 只有桥明确 ``authenticated: true`` 且结果为零，才是 ``EMPTY_RESULT``。

全程不读任何 cookie 值：登录态由持有会话的浏览器进程自己带上，AIR 只读桥输出
的布尔标志。凭据零落盘、零打印。
"""

import os
import shlex
import urllib.parse
from dataclasses import dataclass
from datetime import datetime, timezone

from ..bridge import run_bridge
from ..common import PlatformError, normalize_datetime, require_query_and_limit, watch_tail
from ..errors import ErrorClass
from ..fetchability import platform_fetchability
from ..models import Candidate
from ..quality import canonicalize_url, filter_candidates
from ..registry import AllChannelsFailed, run_chain
from .x_timeline import _limiter


@dataclass(frozen=True)
class PlatformSpec:
    """一个登录态搜索平台的全部常量（URL 形态、登录入口、桥变量名）。"""

    platform: str
    action: str
    channel: str
    search_url: str
    login_url: str
    login_hint: str
    command_env: str


# 只有已拿到公开样本（登录墙/页面结构）的三家先注册通道；其余五家
# （小宇宙、LinkedIn、BOSS、Facebook、Instagram）在总报告里交 spike 笔记，
# 不在这里硬写通道。
SPECS = {
    "zhihu": PlatformSpec(
        platform="zhihu",
        action="search_zhihu",
        channel="zhihu_search",
        search_url="https://www.zhihu.com/search?type=content&q={query}",
        login_url="https://www.zhihu.com/signin",
        login_hint="知乎账号（网页版）",
        command_env="AIR_BROWSER_CMD_ZHIHU_SEARCH",
    ),
    "xueqiu": PlatformSpec(
        platform="xueqiu",
        action="search_xueqiu",
        channel="xueqiu_search",
        search_url="https://xueqiu.com/k?q={query}",
        login_url="https://xueqiu.com/",
        login_hint="雪球账号（网页版）",
        command_env="AIR_BROWSER_CMD_XUEQIU_SEARCH",
    ),
    "reddit": PlatformSpec(
        platform="reddit",
        action="search_reddit",
        channel="reddit_search",
        search_url="https://www.reddit.com/search/?q={query}",
        login_url="https://www.reddit.com/login/",
        login_hint="Reddit 账号（网页版）",
        command_env="AIR_BROWSER_CMD_REDDIT_SEARCH",
    ),
}


class AccountSearchError(PlatformError):
    """登录态搜索通道的失败，带 AIR 错误类与可读 detail。"""

    def __init__(self, error_class, detail):
        self.error_class = error_class.value if isinstance(error_class, ErrorClass) else str(error_class)
        super().__init__(detail)


def platforms():
    """已注册登录态搜索通道的平台名（顺序即优先级）。"""
    return tuple(SPECS)


def spec_for(platform):
    try:
        return SPECS[platform]
    except KeyError:
        raise ValueError(f"unsupported login-gated search platform: {platform}") from None


def search_url(spec, query, params=None):
    base = spec.search_url.format(query=urllib.parse.quote(str(query), safe=""))
    if spec.platform != "reddit":
        return base
    options = params if isinstance(params, dict) else {}
    subreddit = str(options.get("subreddit") or "").strip().strip("/")
    if subreddit.startswith("r/"):
        subreddit = subreddit[2:]
    encoded = urllib.parse.quote(str(query), safe="")
    if subreddit:
        path = f"/r/{urllib.parse.quote(subreddit, safe='')}/search/"
        parts = [f"q={encoded}", "restrict_sr=1"]
    else:
        path = "/search/"
        parts = [f"q={encoded}"]
    for source_key, param_key in (("sort", "sort"), ("time_range", "t")):
        value = options.get(source_key)
        if value:
            parts.append(f"{param_key}={urllib.parse.quote(str(value), safe='')}")
    return f"https://www.reddit.com{path}?{'&'.join(parts)}"


def missing_detail(spec):
    """未登录时给调用方的说明：缺什么、在哪登录、配哪个变量。"""
    return (
        f"缺少 {spec.platform} 的登录态（未登录不等于搜不到）："
        f"请先在 Ego Lite 浏览器里登录 {spec.login_hint}，登录地址 {spec.login_url}；"
        f"登录后设置环境变量 {spec.command_env} 指向登录态桥命令"
        f"（参考 examples/browser_bridge/account_search.sh）"
    )


def config_detail(spec):
    """没配桥时给调用方的说明：缺的是环境变量，不是登录态。"""
    return (
        f"未配置浏览器桥。请设置 {spec.command_env}"
        f"（示例：bash /path/to/examples/browser_bridge/account_search.sh），"
        f"协议见 examples/browser_bridge/README.md；或者用 AIR_BRIDGE_CMD / AIR_BRIDGE_BIN。"
    )


def _resolve_command(params, spec):
    """解析桥命令；没配置就抛 ``NEED_CONFIG``（不是「没登录」）。"""
    configured = params.get("command")
    if configured is None:
        configured = os.environ.get(params.get("command_env") or spec.command_env)
    if isinstance(configured, str):
        configured = shlex.split(configured)
    if not isinstance(configured, (list, tuple)) or not configured:
        raise AccountSearchError(ErrorClass.NEED_CONFIG, config_detail(spec))
    if not all(isinstance(item, str) and item for item in configured):
        raise AccountSearchError(ErrorClass.NEED_CONFIG, config_detail(spec))
    return list(configured)


def search_account(spec, query, params=None):
    """在登录态下跑一次平台搜索，返回契约里的 ``results`` 行。

    失败分类见模块文档；``EMPTY_RESULT`` 只在桥明确报 ``authenticated: true``
    时出现。
    """
    params = dict(params or {})
    command = _resolve_command(params, spec)
    url = search_url(spec, query, params)
    limiter = _limiter(spec.channel, params)
    with limiter.lock:
        limiter.reserve()
        result = run_bridge(
            command, url, timeout=float(params.get("timeout_s", 60)),
            timeout_reason="browser bridge timeout",
            error=lambda error_class, reason: AccountSearchError(error_class, reason),
        )
    payload = result.payload
    if result.returncode or payload.get("error_class"):
        declared = payload.get("error_class") or ErrorClass.UPSTREAM_BROKEN.value
        try:
            category = ErrorClass(declared)
        except ValueError:
            category = ErrorClass.UPSTREAM_BROKEN
        raise AccountSearchError(category, str(payload.get("reason") or "browser_driver_error"))
    if result.login_required or payload.get("login_wall"):
        raise AccountSearchError(ErrorClass.NEED_CREDENTIAL, missing_detail(spec))
    if payload.get("challenge") or payload.get("blocked"):
        # 风控先于截断/空结果判定：被拦页面往往「看起来完整」，落成截断会让
        # 上层把风控当成上游抖动。
        raise AccountSearchError(ErrorClass.PLATFORM_BLOCKED, "platform_challenge")
    if payload.get("complete") is not True or payload.get("truncated"):
        raise AccountSearchError(ErrorClass.UPSTREAM_BROKEN, "incomplete_search_page")
    rows = payload.get("results")
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise AccountSearchError(ErrorClass.UPSTREAM_BROKEN, "invalid_browser_results")
    authenticated = payload.get("authenticated")
    if authenticated is False:
        raise AccountSearchError(ErrorClass.NEED_CREDENTIAL, missing_detail(spec))
    if not rows and authenticated is not True:
        # 没有正证据说明「已登录且确实零结果」时，按未登录处理——宁可报缺凭据，
        # 也不把登录墙伪装成搜不到。
        raise AccountSearchError(ErrorClass.NEED_CREDENTIAL, missing_detail(spec))
    if not rows:
        raise AccountSearchError(ErrorClass.EMPTY_RESULT, "no_results")
    return rows


def _candidate(row, spec, query, source_channel=None):
    if source_channel == "keenable_search":
        from .keenable import keenable_row_to_candidate
        return keenable_row_to_candidate(row, spec.platform, query)
    url = str(row.get("url") or "").strip()
    metrics = row.get("metrics")
    if isinstance(metrics, dict):
        metrics = dict(metrics)
    if spec.platform == "reddit":
        metrics = dict(metrics or {})
        for key in ("subreddit", "post_id"):
            if row.get(key):
                metrics.setdefault(key, row[key])
    if spec.platform == "zhihu" and source_channel == "zhihu_open_api":
        metrics = dict(metrics or {})
        metrics.update(index_only=True, snippet=str(row.get("summary") or "")[:800])
    return Candidate(
        platform=spec.platform,
        title=str(row.get("title") or "").strip(),
        url=url,
        canonical_url=canonicalize_url(url) if url else "",
        author=str(row.get("author") or "").strip(),
        published_at=normalize_datetime(row.get("published_at"), "auto"),
        metrics=metrics if isinstance(metrics, dict) and metrics else None,
        fetchability=platform_fetchability(spec.platform),
        source_channel=source_channel or spec.channel,
        discovered_at=datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        query=query,
    )


def _search_callables(spec, query, *, limit, allow_official, extra_params=None):
    extra = dict(extra_params or {})

    def merged(params):
        return {**params, **extra} if extra else params

    mapping = {
        spec.channel: lambda params: search_account(spec, query, merged(params)),
    }
    if spec.platform == "reddit":
        from .reddit_arctic_shift import CHANNEL_SEARCH, search_reddit_arctic_shift
        mapping[CHANNEL_SEARCH] = lambda params: search_reddit_arctic_shift(query, params)
    elif spec.platform == "zhihu":
        from .zhihu_open import CHANNEL_ID as ZHIHU_OPEN_CHANNEL, search_zhihu_open
        if allow_official:
            mapping[ZHIHU_OPEN_CHANNEL] = lambda params: search_zhihu_open(
                query, {**params, "limit": min(limit, int(params.get("limit", 10)))})
        from .keenable import CHANNEL_ID as KEENABLE_CHANNEL_ID, keenable_enabled, search_keenable
        if keenable_enabled():
            mapping[KEENABLE_CHANNEL_ID] = lambda params: search_keenable("zhihu", query, params)
    return mapping


def discover_account_search(platform, query, limit=5, *, health=None, allow_official=True,
                            watch=False, source_id=None, watermark_store=None,
                            extra_params=None):
    """跑一个平台的登录态搜索，返回 ``(candidates, dropped, channel)``。

    未登录时 ``run_chain`` 抛 ``AllChannelsFailed``，其 ``error_class`` 为
    ``NEED_CREDENTIAL``（不写空结果、不计熔断）。
    """
    spec = spec_for(platform)
    require_query_and_limit(query, limit, required="query must be non-empty",
                            strip=True, limit_first=True)
    try:
        callables = _search_callables(spec, query, limit=limit, allow_official=allow_official,
                                      extra_params=extra_params)
        channel_ids = list(callables) if spec.platform == "zhihu" else None
        outcome = run_chain(spec.action, callables, health=health, channel_ids=channel_ids)
    except AllChannelsFailed as exc:
        # 未登录 / 没配置桥的 detail（缺什么 / 在哪登录 / 该设哪个变量）挂在 attempt
        # 上，而 AllChannelsFailed 的消息只有「N errors」。这里原样把它抛出来，
        # 免得 CLI 只显示一行错误类而丢掉修复指引。两类绝不互相顶替：
        # NEED_CONFIG = 没配桥，NEED_CREDENTIAL = 配了桥但确实没登录。
        if exc.error_class == ErrorClass.NEED_CREDENTIAL.value:
            fallback = missing_detail(spec)
        elif exc.error_class == ErrorClass.NEED_CONFIG.value:
            fallback = config_detail(spec)
        else:
            raise
        # 取最后一个失败的 attempt（即决定最终 error_class 的通道）的 detail，
        # 避免前面非决定性通道（如 Arctic Shift 的 INPUT_ERROR）把后面浏览器桥的指引盖掉。
        failed_details = [attempt.detail for attempt in exc.attempts
                          if attempt.detail and not attempt.ok]
        detail = failed_details[-1] if failed_details else ""
        raise AccountSearchError(exc.error_class, detail or fallback) from exc
    candidates = [_candidate(row, spec, query, source_channel=outcome.used_channel)
                  for row in outcome.value]
    kept, dropped = filter_candidates(candidates)
    final = watch_tail(watermark_store, source_id, kept, limit, watch=watch)
    return final, dropped, outcome.used_channel
