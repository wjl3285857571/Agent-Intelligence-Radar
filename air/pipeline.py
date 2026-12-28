"""Repeatable AIR discovery-to-archive pipeline.

The pipeline deliberately keeps discovery and channel fallback in the existing
AIR modules.  It owns only selection, fetch normalization, ed invocation, and
provenance-aware output.
"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
import yaml

from everything_distill.distill.profile import load_profile

from .common import (PlatformError, _TextExtractor, http_request_delta, http_request_stats,
                     note_http_request)
from .config import (DEFAULT_DISTILL_BASE_URL, DISTILL_BASE_URL_ENV, DISTILL_MODEL_ENV,
                     resolve_distill_base_url, resolve_distill_model)
from .discover.account_search import discover_account_search
from .discover.arxiv import search_arxiv
from .discover.bilibili import search_bilibili
from .discover.bluesky import search_bluesky
from .discover.facebook import search_facebook
from .discover.github import search_github
from .discover.hackernews import search_hackernews
from .discover.news import NEWS_SOURCES, search_news
from .discover.rss import discover_rss
from .discover.semanticscholar import search_semantic_scholar
from .discover.site_search import discover_douyin, discover_weibo, discover_xhs
from .discover.tieba import search_tieba
from .discover.x_topic import discover_x_topic
from .discover.youtube import discover_youtube
from .errors import ErrorClass, classify
from .fetchability import annotate, is_demoted, platform_fetchability
from .fetch.arxiv import fetch_arxiv_paper, kind_for_arxiv
from .fetch.bluesky import fetch_bluesky_post, kind_for_bluesky
from .fetch.browser import browser_fetch
from .fetch.douban import fetch_douban_subject, kind_for_douban, search_douban
from .fetch.douyin import fetch_douyin_detail, fetch_douyin_share, is_douyin_url
from .fetch.kuaishou import fetch_kuaishou_detail, kind_for_input as kind_for_kuaishou
from .fetch.tieba import fetch_tieba_post, kind_for_input as kind_for_tieba
from .fetch.reddit import (fetch_reddit_post, fetch_reddit_post_json,
                           kind_for_input as kind_for_reddit)
from .fetch.facebook import fetch_facebook_page, kind_for_facebook
from .fetch.boss import fetch_boss_job, kind_for_boss, search_boss
from .fetch.hackernews import fetch_hackernews_item, kind_for_hackernews
from .fetch.instagram import fetch_instagram_page, kind_for_instagram
from .fetch.liepin import fetch_liepin_job, kind_for_liepin, search_liepin
from .fetch.linkedin import fetch_linkedin_job, search_linkedin_jobs
from .fetch.linkedin import kind_for_linkedin
from .fetch.maimai import fetch_maimai_post, kind_for_maimai, search_maimai
from .fetch.semanticscholar import fetch_semanticscholar_paper, kind_for_semanticscholar
from .fetch.v2ex import (fetch_v2ex, fetch_v2ex_node, fetch_v2ex_node_via_proxy,
                         fetch_v2ex_via_proxy)
from .fetch.v2ex import kind_for_input as kind_for_v2ex
from .fetch.x_post import fetch_x_mirror
from .fetch.x_thread import fetch_x_thread
from .fetch.weibo import (fetch_weibo_comments, fetch_weibo_creator, fetch_weibo_detail,
                          fetch_weibo_http)
from .fetch.weibo import kind_for_input as kind_for_weibo
from .fetch.xianyu import fetch_xianyu_item, kind_for_xianyu, search_xianyu
from .fetch.telegram import fetch_telegram, is_telegram_url
from .fetch.xiaoyuzhou import fetch_podcast
from .fetch.xiaoyuzhou import kind_for_url
from .fetch.zhihu import fetch_zhihu, fetch_zhihu_comments, fetch_zhihu_creator
from .fetch.zhihu import kind_for_input as kind_for_zhihu
from .health import HealthStore
from .history import history_note, lookup_history, validate_history_options
from .models import Candidate
from .quality import canonicalize_url, filter_candidates
from .redact import redact_text
from .registry import AllChannelsFailed, run_chain
from .time_window import filter_window, make_window, write_window_report


PIPELINE_VERSION = "1.0"
# 原始请求计数的覆盖范围：只算本进程 urllib 真发出去的请求。
HTTP_REQUEST_SCOPE = ("本进程 urllib 请求（http_json + 各通道直连 urllib；"
                      "按 host 分组）。不计：浏览器桥里页面自发的请求、"
                      "yt-dlp / ffmpeg / ed 子进程内部的请求 —— 那些在 Python 侧看不见。")
# 蒸馏路线的配置全部在仓库外（见 air/config.py）：模型没有内置默认值 ——
# AIR_DISTILL_MODEL → $AIR_CONFIG 的 [distill].model → 都没有就抛 NEED_CONFIG；
# 网关是 AIR_DISTILL_BASE_URL → [distill].base_url → 公开的 OpenAI 兼容端点。
# 这里**不读 OPENAI_BASE_URL** —— 那是 ed 直接运行时的变量，AIR 管线自己决定
# 走哪个网关，免得被 shell 里给别的工具设的值悄悄带偏。
# 环回网关（使用者自己配的本机网关）不校验 Authorization，但 ed 的
# `--runner openai` 要求 key 非空。此时 AIR 给 ed 传一个**非机密哨兵**，走专用
# 变量名（不是 OPENAI_API_KEY），只发往 loopback；它不是凭据，也不写进任何文件。
# 外部网关仍必须由使用者自己提供 OPENAI_API_KEY。
LOCAL_GATEWAY_KEY_ENV = "AIR_DISTILL_LOCAL_KEY"
LOCAL_GATEWAY_KEY = "air-local-gateway-no-auth"
LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
# 蒸馏子进程的墙钟上限。ed 正常几分钟内结束；没有上限时一条卡住的 ed 会一直
# 占着这个 run（真实事故：超时不可见，只能靠 Ctrl-C）。默认 600s，可用
# AIR_DISTILL_TIMEOUT_S 覆盖。
DISTILL_TIMEOUT_ENV = "AIR_DISTILL_TIMEOUT_S"
DEFAULT_DISTILL_TIMEOUT_S = 600.0
# 失败时只把 stderr 的尾部有限行写进 detail：整段日志可能几千行，也可能
# 夹着上游回显的凭据，脱敏后再截断。
DISTILL_STDERR_TAIL_LINES = 20
DISTILL_STDERR_TAIL_CHARS = 2000
DISTILL_MAX_CHARS = 60000
# 长文分块蒸馏：正文超过 DISTILL_CHUNK_THRESHOLD 就不再「截断打标」，而是
# 按段落边界切成多块各自蒸馏，再按块序合并成一份。每块不超过 DISTILL_CHUNK_CHARS
# （= ed 单次请求能吃下的上限，切得比这更大没有意义）。块数上限是为了给「超长
# 材料」兜底：真超过 DISTILL_MAX_CHUNKS 块时，多出来的部分仍然截断，并在溯源里
# 如实记 truncated_for_distill=True —— 不假装全量蒸过。
DISTILL_CHUNK_THRESHOLD = DISTILL_MAX_CHARS
DISTILL_CHUNK_CHARS = DISTILL_MAX_CHARS
DISTILL_MAX_CHUNKS = 8
YOUTUBE_MAX_CANDIDATES = 6
REQUIRED_PROVENANCE = (
    "run_id", "query", "source", "discovered_channel", "fetch_channel",
    "url", "fetched_at", "distill_model", "distilled_at", "distill_depth",
    "distill_sampled", "complete",
    "pipeline_version", "content_chars", "distill_input_chars", "truncated_for_distill",
    "title_source", "title_patched",
)
# 蒸馏深度与采样判定：everything_distill/distill/brief.py 的 _digest() 在 quick 深度把超过
# 1400 字的块截成「头 700 + …… + 尾 700」（产物只覆盖首尾），full 深度不截断。
# 因此 quick 属于采样模式（distill_sampled=True），full 不属于。归档必须
# 如实携带该标注，读者才能分辨产物是全文蒸馏还是首尾采样。
DISTILL_DEPTH = "quick"
DISTILL_SAMPLING = {"quick": True, "full": False}

# everything_distill 侧「长文只覆盖首尾」的判定依据（来源 everything_distill/distill/brief.py）：
#   - run_brief()：`if fast and total > 2000:` 才切到 _digest() 采样摘要；
#     否则走「单次」路径（_user_prompt 把整篇正文交给模型），一个字都不丢。
#     AIR 的 _distill() 始终带 --fast，所以分水岭就是 ed 看到的正文长度。
#   - _digest(doc, per_block=1400)：块正文超过 1400 字时只保留头 700 + …… + 尾 700。
# AIR 的蒸馏输入是单篇正文（写成一个 .md 交给 ed），ed 按 target_words=8000 切块，
# 通常就是一块；所以「输入 > 2000 字」时产物确实只覆盖首尾，≤ 2000 字时是全文摘要。
# 阈值用 2000 而不是 1400：1400 只在已经进入采样路径之后才起作用，而进入采样路径
# 的门槛是 2000 —— 用 1400 会把「没进采样路径」的短文也算成被截断。
ED_SAMPLE_HEAD_TAIL_MIN_CHARS = 2000

# X 串文通道的完整度诊断字段：写进 manifest.fetches[]，也写进归档 provenance。
# 通道失败落回镜像链时没有诊断可用 —— chain_ok 记 False、两个计数记 null
# （未知），绝不用 0 冒充「没有未补全长文」。
X_THREAD_PROVENANCE = (
    "x_thread_chain_ok",
    "x_thread_uncompleted_longform",
    "x_thread_tco_remaining",
    "x_thread_content_missing",
    "x_thread_page_has_content",
    "x_thread_replies_enabled",
    "x_thread_unresolved_quotes",
    "x_thread_warnings",
)

# 长文分块蒸馏的溯源字段：块数 + 每块字数。只在真的分块时写出去；短文保持
# 老归档形状不变（不多出无意义的字段）。
CHUNK_PROVENANCE = ("distill_chunks", "distill_chunk_chars")
DISTILL_PROVENANCE = CHUNK_PROVENANCE + ("profile", "profile_scores")


def x_thread_provenance(diagnostics):
    """Map the channel's diagnostics onto the archive's provenance fields."""
    diagnostics = diagnostics or {}
    return {
        "x_thread_chain_ok": bool(diagnostics.get("chain_ok")),
        "x_thread_uncompleted_longform": diagnostics.get("uncompleted_longform"),
        "x_thread_tco_remaining": diagnostics.get("tco_remaining"),
        # 这两个是布尔语义：长文正文是否缺、起始页里是否真有正文数据。
        # 通道没跑（回落镜像链）时诊断不存在，写 null（未知），不写 false。
        "x_thread_content_missing": diagnostics.get("content_missing"),
        "x_thread_page_has_content": diagnostics.get("page_has_content"),
        **{f"x_thread_{name}": diagnostics[name]
           for name in ("replies_enabled", "unresolved_quotes", "warnings") if name in diagnostics},
    }


def __getattr__(name):
    """Expose ``DISTILL_MODEL`` as a live module attribute (PEP 562).

    Resolved on every access so that changing ``AIR_DISTILL_MODEL`` takes
    effect without reimporting the module. 未配置时抛 ``NEED_CONFIG``，不返回
    任何猜出来的默认值。
    """
    if name == "DISTILL_MODEL":
        return resolve_distill_model()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def is_sampled_depth(depth):
    """该蒸馏深度是否属于采样模式；未登记的新深度保守视为采样，宁可多提示回原文核对。"""
    return DISTILL_SAMPLING.get(depth, True)


def resolve_distill_timeout():
    """蒸馏子进程的墙钟上限（秒）：``AIR_DISTILL_TIMEOUT_S`` 优先，非法值回落默认。"""
    raw = (os.environ.get(DISTILL_TIMEOUT_ENV) or "").strip()
    try:
        value = float(raw)
    except ValueError:
        return DEFAULT_DISTILL_TIMEOUT_S
    return value if value > 0 else DEFAULT_DISTILL_TIMEOUT_S


def _stderr_tail(stderr):
    """ed stderr 的尾部有限行，脱敏、截断后用于错误 detail。"""
    lines = [line.strip() for line in str(stderr or "").splitlines() if line.strip()]
    tail = " | ".join(lines[-DISTILL_STDERR_TAIL_LINES:])
    return redact_text(tail)[:DISTILL_STDERR_TAIL_CHARS]


class PipelineError(PlatformError):
    def __init__(self, reason, error_class="UPSTREAM_BROKEN"):
        self.error_class = error_class
        super().__init__(reason)


def _terms(query):
    """Return query terms for title hit scoring, preserving CJK phrases."""
    return [part.casefold() for part in re.findall(r"[A-Za-z0-9]+|[\u4e00-\u9fff]+", query or "")]


def _interaction(candidate):
    metrics = candidate.metrics or {}
    values = [metrics.get(key, 0) for key in
              ("view_count", "play", "likes", "like", "comments", "comment", "favorites")]
    return max((float(value) for value in values if isinstance(value, (int, float))), default=0)


def _freshness(candidate):
    value = candidate.published_at or ""
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0


def select_candidates(candidates, query, top=1):
    """Deduplicate by canonical URL, then sort by keyword hits, fetchability, interaction, freshness.

    The sort keys are descending and applied in that order.  ``top`` is
    applied after deduplication and sorting; ties retain discovery order.

    Fetchability (from the registry's ``platform_fetch`` section) is the
    second key: candidates whose platform has no channel able to produce body
    text sort behind the fetchable ones **inside the same relevance tier**
    (same title keyword-hit count).  Relevance stays the first key, so a
    strictly more relevant unfetchable candidate still outranks a less
    relevant fetchable one.  This is an approved behaviour change.
    """
    if top <= 0:
        raise ValueError("top must be positive")
    kept, dropped = filter_candidates(list(candidates))
    # The registry is the single source of truth for fetchability, so refresh
    # it here: candidates may come from a mixed pool built outside AIR (the
    # cross-platform scenario this signal exists for).
    annotate(kept)
    terms = _terms(query)
    scored = []
    for index, candidate in enumerate(kept):
        title = candidate.title.casefold()
        hits = sum(term in title for term in terms)
        demoted = 1 if is_demoted(candidate.fetchability) else 0
        scored.append((candidate, hits, demoted, _interaction(candidate),
                       _freshness(candidate), index))
    scored.sort(key=lambda item: (-item[1], item[2], -item[3], -item[4], item[5]))
    return [item[0] for item in scored[:top]], dropped


def _read_web(url, params):
    request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 AIR/1.0"})
    note_http_request(request.full_url)
    with urllib.request.urlopen(request, timeout=params.get("timeout_s", 30)) as response:
        payload = response.read()
    raw_html = payload.decode("utf-8", errors="replace")
    parser = _TextExtractor()
    parser.feed(raw_html)
    text = "\n\n".join(parser.parts)
    if not text.strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    return {"url": url, "text": html.unescape(text), "complete": True, "_raw_html": raw_html}


def _fetch_read_web_with_middle_tier(url, *, health=None):
    """``read_web`` 分级取料：generic_http → lightpanda_fetch（JS 壳/过短时）→ 保底。"""
    from .fetch.lightpanda import (
        INSTALL_HINT as LP_INSTALL_HINT,
        LightpandaError,
        fetch_lightpanda,
        is_disabled as lp_is_disabled,
        needs_js_render,
        resolve_lightpanda_bin,
        skip_reason as lp_skip_reason,
    )

    http_outcome = None
    http_exc = None
    try:
        http_outcome = run_chain(
            "read_web",
            {"generic_http": lambda params: _read_web(url, params)},
            health=health,
            channel_ids=["generic_http"],
        )
    except Exception as exc:
        http_exc = exc

    http_text = ""
    raw_html = ""
    if http_outcome is not None and isinstance(http_outcome.value, dict):
        http_text = str(http_outcome.value.get("text") or "")
        raw_html = str(http_outcome.value.pop("_raw_html", "") or "")
    elif http_outcome is not None and isinstance(http_outcome.value, str):
        http_text = http_outcome.value

    if http_outcome is not None:
        should_upgrade, trigger_reason = needs_js_render(raw_html, http_text)
        if not should_upgrade:
            return http_outcome
    else:
        trigger_reason = f"http_failed({classify(http_exc).error_class.value})"

    # 检查例外表、禁用开关或二进制缺失：明说原因，不假装中间档跑过。
    diag_note = {}
    if lp_is_disabled():
        diag_note["lightpanda"] = "disabled"
    else:
        skipped = lp_skip_reason(url)
        if skipped:
            diag_note["lightpanda_skipped"] = skipped
        else:
            try:
                resolve_lightpanda_bin()
            except LightpandaError:
                diag_note["lightpanda_unavailable"] = LP_INSTALL_HINT
            else:
                try:
                    lp_outcome = run_chain(
                        "read_web",
                        {
                            "lightpanda_fetch": lambda params: fetch_lightpanda(
                                url, params, http_baseline_chars=len(http_text.strip())
                            )
                        },
                        health=health,
                        channel_ids=["lightpanda_fetch"],
                    )
                    if isinstance(lp_outcome.value, dict):
                        lp_outcome.value.setdefault("diagnostics", {})["lightpanda_trigger"] = trigger_reason
                    return lp_outcome
                except Exception as lp_exc:
                    diag_note["lightpanda_fallback"] = f"{classify(lp_exc).error_class.value}: {lp_exc}"

    if http_outcome is not None:
        if isinstance(http_outcome.value, dict) and diag_note:
            http_outcome.value.setdefault("diagnostics", {}).update(diag_note)
        return http_outcome
    if diag_note.get("lightpanda_fallback"):
        raise PipelineError(
            f"{http_exc} | lightpanda_middle_tier: {diag_note['lightpanda_fallback']}",
            classify(http_exc).error_class.value,
        ) from http_exc
    raise http_exc


def _find_ytdlp():
    """定位 yt-dlp：PATH 优先，其次当前 Python 解释器同目录，绝不硬编码 /opt/homebrew。"""
    found = shutil.which("yt-dlp")
    if found:
        return found
    sibling = Path(sys.executable).resolve().parent / "yt-dlp"
    if sibling.is_file():
        return str(sibling)
    raise FileNotFoundError("yt-dlp is not installed (not found in PATH or beside sys.executable)")


def _fetch_subtitle(url, params):
    executable = _find_ytdlp()
    with tempfile.TemporaryDirectory(prefix="air-subtitle-") as directory:
        # ``--sub-langs`` asks for three language tracks; YouTube can answer one
        # of them with HTTP 429 while the others land fine, and yt-dlp then
        # exits 1 even though usable subtitle files were written. Partial
        # success is still success: keep ``check=False`` and judge by the files
        # on disk (an empty directory is still an honest EMPTY_RESULT).
        result = subprocess.run([
            executable, url, "--skip-download", "--write-auto-subs",
            "--sub-langs", "en,zh-Hans,zh", "--sub-format", "vtt",
            "--extractor-args", "youtube:player_client=android",
            "--output", str(Path(directory) / "subtitle.%(ext)s"), "--no-warnings",
        ], capture_output=True, text=True, timeout=params.get("timeout_s", 60), check=False)
        files = sorted(Path(directory).glob("*.vtt"))
        if not files:
            detail = (result.stderr or "").strip().splitlines()
            reason = detail[-1][:200] if detail else "yt-dlp wrote no subtitle file"
            raise PipelineError(f"no_subs_no_audio: {reason}", "EMPTY_RESULT")
        lines = []
        for line in files[0].read_text(encoding="utf-8", errors="replace").splitlines():
            if not line.strip() or line.strip() == "WEBVTT" or "-->" in line or line.strip().isdigit():
                continue
            lines.append(re.sub(r"<[^>]+>", "", line).strip())
        text = "\n".join(line for line in lines if line)
        if not text:
            raise PipelineError("no_content", "EMPTY_RESULT")
        return {"url": url, "text": text, "complete": True, "text_source": "subtitle"}


def _fetch_subtitle_invidious(url, params):
    """Use the existing ed Invidious subtitle adapter without changing ed."""
    from everything_distill.ingest.invidious import fetch_subtitle_invidious

    result = fetch_subtitle_invidious(url)
    if not result.get("ok"):
        raise PipelineError(result.get("reason") or "no_subs_no_audio", "EMPTY_RESULT")
    text = result.get("text", "")
    if not text.strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    return {"url": url, "text": text, "complete": True, "text_source": "subtitle-invidious"}


_VIDEO_ERROR_CLASSES = {
    "missing_key": "NEED_CREDENTIAL",
    "needs_login": "NEED_CREDENTIAL",
    "missing_tool": "NEED_CONFIG",
    "ip_blocked": "PLATFORM_BLOCKED",
    "geo_blocked": "PLATFORM_BLOCKED",
    "paywalled": "PLATFORM_BLOCKED",
    "no_subs_no_audio": "EMPTY_RESULT",
    "network": "TIMEOUT",
    "unsupported": "INPUT_ERROR",
}


def is_youtube_url(url):
    """复用 everything_distill PLATFORM_HINTS 口径识别 YouTube 链接。"""
    from everything_distill.ingest.video import platform_of

    return platform_of(str(url or "")) == "YouTube"


def is_bilibili_url(url):
    """复用 everything_distill PLATFORM_HINTS 口径识别 B 站视频链接（排除空间主页）。"""
    from everything_distill.ingest.video import platform_of

    raw = str(url or "")
    host = (urlsplit(raw).hostname or "").lower()
    if host == "space.bilibili.com":
        return False
    return platform_of(raw) == "B站"


def _fetch_video_transcript(url, params):
    """复用 everything_distill.ingest.video.to_transcript（字幕→ASR 一体化）。"""
    from everything_distill.ingest.video import to_transcript

    prefer = params.get("prefer", "auto")
    timeout = int(params.get("timeout_s", 300))
    result = to_transcript(url, prefer=prefer, timeout=timeout)
    if not result.get("ok"):
        reason_code = str(result.get("reason_code") or "")
        reason = str(result.get("reason") or result.get("detail") or "video_transcript_failed")
        detail = str(result.get("detail") or "")
        msg = f"{reason_code}: {reason}" if reason_code else reason
        if detail and detail not in msg:
            msg = f"{msg} ({detail[:200]})"
        raise PipelineError(msg, _VIDEO_ERROR_CLASSES.get(reason_code, "UPSTREAM_BROKEN"))
    text = result.get("text", "")
    if not str(text).strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    via = str(result.get("via") or "transcript")
    asr_model = str(result.get("asr_model") or "")
    text_source = f"{via}/{asr_model}" if via == "asr" and asr_model else via
    payload = {
        "url": url,
        "text": text,
        "complete": True,
        "text_source": text_source,
        "via": via,
    }
    if result.get("title"):
        payload["title"] = result["title"]
    return payload


def _result_text(value, url):
    if isinstance(value, str):
        return {"url": url, "text": value, "complete": bool(value.strip())}
    text = value.get("text", "") if isinstance(value, dict) else getattr(value, "text", "")
    complete = value.get("complete", True) if isinstance(value, dict) else getattr(value, "complete", True)
    channel = value.get("channel", "") if isinstance(value, dict) else getattr(value, "channel", "")
    fetched_at = value.get("fetched_at", "") if isinstance(value, dict) else getattr(value, "fetched_at", "")
    if not text.strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    if not complete:
        raise PipelineError("truncated_text", "UPSTREAM_BROKEN")
    return {"url": url, "text": text, "complete": True, "channel": channel, "fetched_at": fetched_at}


def _mirror_channels(url, timeout_override=None, mirror=None, *, x_replies=None):
    """Shared x channel mapping (fetch_candidate and CLI fetch).

    ``x_thread`` is first: it assembles the whole author thread and completes
    long-form bodies; a failure there falls through to the public mirrors and
    then to the browser bridge, exactly as the other channels do.
    """
    mirror = mirror if mirror is not None else fetch_x_mirror

    def browser(params):
        timeout = timeout_override if timeout_override is not None else params.get("timeout_s", 60)
        return browser_fetch(url, params, timeout=timeout)
    overrides = {} if timeout_override is None else {"timeout_s": timeout_override}
    thread_opts = {} if x_replies is None else {"include_replies": x_replies}

    def single(params):
        return mirror(url, {**params, **overrides})

    return {
        "x_thread": lambda params: fetch_x_thread(url, {**params, **overrides, **thread_opts}),
        "x_fxtwitter": single,
        "x_vxtwitter": single,
        "x_syndication": single,
        "x_browser": browser,
    }


def run_x_chain(url, channels, *, health=None, browser_only=False):
    """Keep a partial thread if the registered Article fallback cannot improve it."""
    outcome = run_chain("fetch_x_post", channels, health=health,
                        channel_ids=["x_browser"] if browser_only else None)
    data = outcome.value
    diag = data.get("diagnostics", {}) if isinstance(data, dict) else {}
    warnings = [f"{a.channel_id}={('cooling' if a.skipped else a.error_class.value)}"
                for a in outcome.attempts
                if not a.ok and (a.channel_id == "x_thread" or
                                 (a.channel_id == "x_fxtwitter" and outcome.used_channel != "x_thread"))]
    if outcome.used_channel == "x_thread" and diag.get("start_article_missing"):
        warnings.append("x_thread=article_preview")
        try:
            extra = run_chain("fetch_x_post", channels, health=health, channel_ids=["x_fxtwitter"])
        except AllChannelsFailed as exc:
            outcome.attempts.extend(exc.attempts)
            warnings.append(f"x_fxtwitter={exc.error_class}")
        else:
            outcome.attempts.extend(extra.attempts)
            richer = extra.value
            article = richer.get("diagnostics", {}) if isinstance(richer, dict) else {}
            if article.get("article_complete") and not article.get("article_from_quote"):
                if diag.get("posts") == 1 and not any(diag.get(k) for k in ("ancestors", "quoted", "replies")):
                    outcome.value = richer
                    outcome.used_channel = extra.used_channel
                else:
                    data["text"] += "\n## 起始帖长文补录（x_fxtwitter）\n\n" + richer["text"]
                    diag["article_supplement"] = extra.used_channel
            else:
                warnings.append("x_fxtwitter=no_full_article")
    if warnings:
        if isinstance(outcome.value, str):
            outcome.value = {"url": url, "final_url": url, "text": outcome.value,
                             "complete": True, "channel": outcome.used_channel,
                             "meta": {}, "fetched_at": ""}
        if isinstance(outcome.value, dict):
            details = outcome.value.setdefault("diagnostics", {})
            details["warnings"] = warnings
            details["fallback_from"] = [w.split("=")[0] for w in warnings
                                        if not w.startswith(outcome.used_channel + "=")]
    return outcome


def _v2ex_channels(url, timeout_override=None, mirror=None):
    """``fetch_v2ex`` chain: direct official API first, reader proxy last."""
    return {
        "v2ex_direct": lambda params: fetch_v2ex(url, params),
        "v2ex_proxy": lambda params: fetch_v2ex_via_proxy(url, params),
    }


def _v2ex_node_channels(url, timeout_override=None, mirror=None):
    """``fetch_v2ex_node`` chain: same two transports, node-browse inputs only."""
    return {
        "v2ex_direct": lambda params: fetch_v2ex_node(url, params),
        "v2ex_proxy": lambda params: fetch_v2ex_node_via_proxy(url, params),
    }


def _weibo_channels(url, timeout_override=None, mirror=None):
    """``fetch_weibo`` chain: guest detail bridge first, plain HTTP last.

    ``timeout_override`` / ``mirror`` are accepted (and ignored) so this route
    builder shares the signature the CLI calls every route with.
    """
    return {
        "weibo_detail": lambda params: fetch_weibo_detail(url, params),
        "weibo_http": lambda params: fetch_weibo_http(url, params),
    }


def _reddit_channels(url, timeout_override=None, mirror=None):
    """``fetch_reddit_post`` chain: Arctic Shift archive first, proxy JSON second, guest browser last."""
    from .discover.reddit_arctic_shift import fetch_reddit_post_arctic_shift

    return {
        "reddit_post_arctic_shift": lambda params: fetch_reddit_post_arctic_shift(url, params),
        "reddit_post_json": lambda params: fetch_reddit_post_json(url, params),
        "reddit_post_browser": lambda params: fetch_reddit_post(url, params),
    }


def _douyin_channels(url, timeout_override=None, mirror=None, *, transcribe=False):
    """``fetch_douyin_detail`` chain: 免登录分享页先，浏览器详情桥兜底。

    ``douyin_share`` 只发两个 HTTP（短链 302 + 分享页），不需要登录态，视频与
    图文（image album）都覆盖；``douyin_detail`` 借浏览器标签页读页面自发请求，
    作为分享页被风控时的兜底。两条通道返回同一形状，链序失败自动下一条。
    ``air fetch`` 保持 ``transcribe=False``（1 秒级返回简介+直链）；
    ``air distill`` / 管线取正文传 ``transcribe=True``，对视频帖转写口播。
    """
    extra = {"transcribe": True} if transcribe else {}
    return {
        "douyin_share": lambda params: fetch_douyin_share(url, {**extra, **params}),
        "douyin_detail": lambda params: fetch_douyin_detail(url, {**extra, **params}),
    }


def _telegram_channels(url, timeout_override=None, mirror=None, *, limit=None):
    options = {}
    if timeout_override is not None:
        options["timeout_s"] = timeout_override
    if limit is not None:
        options["limit"] = limit
    return {"telegram_public": lambda params: fetch_telegram(url, {**params, **options})}


def _single_channel(channel_id, fetch):
    # ``mirror`` is accepted (and ignored) so every route builder shares the
    # same signature the CLI calls with. ``max_pages`` (only meaningful for the
    # xiaoyuzhou route) is merged into the channel params when it is not None.
    def build(url, timeout_override=None, mirror=None, max_pages=None):
        extra = {} if max_pages is None else {"max_pages": max_pages}
        return {channel_id: lambda params: fetch(url, {**params, **extra})}
    return build


# Ordered URL-kind -> fetch chain routes.  The first matching route wins; the
# x route is the fallback.  fetch_candidate shares the x mapping builder with
# the CLI route table instead of keeping a parallel copy.
#
# 卡C-1 的四个「两件套」action（fetch_weibo_comments / fetch_weibo_creator /
# fetch_zhihu_comments / fetch_zhihu_creator）故意**不进**这张表：它们的输入
# URL 形状与已有的 fetch_weibo / fetch_zhihu 完全一样，塞进来只会把原通道
# 挤掉（路由是首个匹配获胜）。它们按 reddit 评论（fetch_reddit_comments）的
# 先例走「独立 action」：registry 注册 + 模块函数 + 自己的桥，按名字调用。
FETCH_ROUTES = (
    {"kind": "telegram", "matches": is_telegram_url, "action": "fetch_telegram",
     "callables": _telegram_channels, "raw_value": False},
    {"kind": "zhihu", "matches": kind_for_zhihu, "action": "fetch_zhihu",
     "callables": _single_channel("zhihu_guest", fetch_zhihu), "raw_value": True},
    {"kind": "v2ex_node", "matches": lambda value: kind_for_v2ex(value) == "node",
     "action": "fetch_v2ex_node", "callables": _v2ex_node_channels, "raw_value": True},
    {"kind": "v2ex", "matches": kind_for_v2ex, "action": "fetch_v2ex",
     "callables": _v2ex_channels, "raw_value": True},
    {"kind": "xiaoyuzhou", "matches": kind_for_url, "action": "fetch_podcast",
     "callables": _single_channel("xiaoyuzhou_http", fetch_podcast), "raw_value": True},
    {"kind": "weibo", "matches": kind_for_weibo, "action": "fetch_weibo",
     "callables": _weibo_channels, "raw_value": True},
    # 抖音：路由按域名兜（kind 只认 video/note/短链，其它抖音页面在通道里
    # 报 INPUT_ERROR）。绝不能落到末尾的 x 路由或通用网页阅读 —— 详情页是
    # JS 渲染，纯 HTTP 只会拿回 "Please wait..." 空壳。
    {"kind": "douyin", "matches": is_douyin_url, "action": "fetch_douyin_detail",
     "callables": _douyin_channels, "raw_value": True},
    {"kind": "kuaishou", "matches": kind_for_kuaishou, "action": "fetch_kuaishou_detail",
     "callables": _single_channel("kuaishou_detail", fetch_kuaishou_detail), "raw_value": True},
    {"kind": "tieba", "matches": kind_for_tieba, "action": "fetch_tieba_post",
     "callables": _single_channel("tieba_post", fetch_tieba_post), "raw_value": True},
    {"kind": "reddit", "matches": kind_for_reddit, "action": "fetch_reddit_post",
     "callables": _reddit_channels, "raw_value": True},
    {"kind": "linkedin", "matches": kind_for_linkedin, "action": "fetch_linkedin_job",
     "callables": _single_channel("linkedin_job_http", fetch_linkedin_job), "raw_value": True},
    {"kind": "facebook", "matches": kind_for_facebook, "action": "fetch_facebook_page",
     "callables": _single_channel("facebook_page_browser", fetch_facebook_page),
     "raw_value": True},
    {"kind": "instagram", "matches": kind_for_instagram, "action": "fetch_instagram_page",
     "callables": _single_channel("instagram_page_browser", fetch_instagram_page),
     "raw_value": True},
    {"kind": "boss", "matches": kind_for_boss, "action": "fetch_boss_job",
     "callables": _single_channel("boss_job_browser", fetch_boss_job), "raw_value": True},
    {"kind": "hackernews", "matches": kind_for_hackernews, "action": "fetch_hn_item",
     "callables": _single_channel("hn_firebase_item", fetch_hackernews_item), "raw_value": True},
    {"kind": "arxiv", "matches": kind_for_arxiv, "action": "fetch_arxiv_paper",
     "callables": _single_channel("arxiv_paper", fetch_arxiv_paper), "raw_value": True},
    {"kind": "semanticscholar", "matches": kind_for_semanticscholar,
     "action": "fetch_semantic_scholar_paper",
     "callables": _single_channel("s2_paper", fetch_semanticscholar_paper), "raw_value": True},
    {"kind": "bluesky", "matches": kind_for_bluesky, "action": "fetch_bluesky_post",
     "callables": _single_channel("bsky_post", fetch_bluesky_post), "raw_value": True},
    # 豆瓣是「一类平台三种条目」（电影 / 图书 / 音乐），kind 只做路由名，
    # 具体类型由 kind_for_douban 在通道里再分。
    {"kind": "douban", "matches": lambda url: kind_for_douban(url) is not None,
     "action": "fetch_douban_subject",
     "callables": _single_channel("douban_subject_browser", fetch_douban_subject),
     "raw_value": True},
    {"kind": "liepin", "matches": kind_for_liepin, "action": "fetch_liepin_job",
     "callables": _single_channel("liepin_job_browser", fetch_liepin_job), "raw_value": True},
    {"kind": "xianyu", "matches": kind_for_xianyu, "action": "fetch_xianyu_item",
     "callables": _single_channel("xianyu_item_browser", fetch_xianyu_item), "raw_value": True},
    {"kind": "maimai", "matches": kind_for_maimai, "action": "fetch_maimai_post",
     "callables": _single_channel("maimai_post_browser", fetch_maimai_post), "raw_value": True},
    {"kind": "bilibili", "matches": is_bilibili_url, "action": "fetch_video",
     "callables": _single_channel("ed_transcript", _fetch_video_transcript), "raw_value": True},
    {"kind": "youtube", "matches": is_youtube_url, "action": "fetch_video",
     "callables": _single_channel("ed_transcript", _fetch_video_transcript), "raw_value": True},
    {"kind": "x", "matches": lambda url: True, "action": "fetch_x_post",
     "callables": _mirror_channels, "raw_value": False},
)


def fetch_candidate(candidate, *, health=None, x_replies=None):
    """Fetch one candidate through its registered AIR action and return text metadata."""
    title_override = None
    if candidate.platform == "x":
        outcome = run_x_chain(candidate.url, _mirror_channels(candidate.url, x_replies=x_replies),
                              health=health, browser_only=candidate.needs_browser)
        if isinstance(outcome.value, dict):
            title_override = outcome.value.get("title")
    elif candidate.platform == "youtube":
        try:
            outcome = run_chain("fetch_subtitle", {
                "ytdlp_subtitle": lambda params: _fetch_subtitle(candidate.url, params),
                "invidious_subtitle": lambda params: _fetch_subtitle_invidious(candidate.url, params),
            }, health=health)
        except Exception as exc:
            if classify(exc).error_class != ErrorClass.EMPTY_RESULT:
                raise
            # 字幕链全军覆没且确认无字幕（EMPTY_RESULT）时，落 ed to_transcript(prefer="auto")：
            # 顺序为免费字幕链（yt-dlp 字幕 → Invidious 字幕）→ Supadata → 音频 ASR（yt-dlp / Invidious）。
            # 免费字幕命中时不烧 Supadata 额度；Supadata 额度耗尽时快速跳过落到音频 ASR。
            outcome = run_chain("fetch_video", {
                "ed_transcript": lambda params: _fetch_video_transcript(
                    candidate.url, {**params, "prefer": "auto"}),
            }, health=health)
        if isinstance(outcome.value, dict) and outcome.value.get("title"):
            title_override = outcome.value["title"]
    elif candidate.platform == "bilibili":
        outcome = run_chain("fetch_video", {
            "ed_transcript": lambda params: _fetch_video_transcript(candidate.url, params),
        }, health=health)
        if isinstance(outcome.value, dict) and outcome.value.get("title"):
            title_override = outcome.value["title"]
    elif candidate.platform == "google_news" and (candidate.metrics or {}).get("excerpt_only"):
        raise PipelineError("google_news_index_only: publisher URL unavailable", "EMPTY_RESULT")
    elif candidate.platform == "telegram":
        outcome = run_chain("fetch_telegram", _telegram_channels(candidate.url), health=health)
        title_override = outcome.value["title"]
    elif candidate.platform == "xiaoyuzhou":
        outcome = run_chain("fetch_podcast", {
            "xiaoyuzhou_http": lambda params: fetch_podcast(candidate.url, params),
        }, health=health)
        parsed = outcome.value
        if parsed.get("kind") != "episode":
            raise PipelineError("podcast_page_has_no_distillable_content", "INPUT_ERROR")
        outcome.value = {"text": parsed["text"], "complete": True}
        title_override = parsed["title"]
    elif candidate.platform == "douyin":
        outcome = run_chain("fetch_douyin_detail",
                            _douyin_channels(candidate.url, transcribe=True), health=health)
    elif candidate.platform == "weibo":
        # 微博正文走详情通道：列表 JSON 的长文是截断的，详情页的
        # /statuses/show|extend 才有全文；桥不可用时退到纯 HTTP 兜底。
        outcome = run_chain("fetch_weibo", {
            "weibo_detail": lambda params: fetch_weibo_detail(candidate.url, params),
            "weibo_http": lambda params: fetch_weibo_http(candidate.url, params),
        }, health=health)
        if isinstance(outcome.value, dict) and outcome.value.get("title"):
            title_override = outcome.value["title"]
    elif candidate.platform == "linkedin":
        outcome = run_chain("fetch_linkedin_job", {
            "linkedin_job_http": lambda params: fetch_linkedin_job(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "facebook":
        outcome = run_chain("fetch_facebook_page", {
            "facebook_page_browser": lambda params: fetch_facebook_page(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "instagram":
        outcome = run_chain("fetch_instagram_page", {
            "instagram_page_browser": lambda params: fetch_instagram_page(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "boss":
        outcome = run_chain("fetch_boss_job", {
            "boss_job_browser": lambda params: fetch_boss_job(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "hackernews":
        outcome = run_chain("fetch_hn_item", {
            "hn_firebase_item": lambda params: fetch_hackernews_item(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "arxiv":
        outcome = run_chain("fetch_arxiv_paper", {
            "arxiv_paper": lambda params: fetch_arxiv_paper(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "semanticscholar":
        outcome = run_chain("fetch_semantic_scholar_paper", {
            "s2_paper": lambda params: fetch_semanticscholar_paper(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "bluesky":
        outcome = run_chain("fetch_bluesky_post", {
            "bsky_post": lambda params: fetch_bluesky_post(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "douban":
        outcome = run_chain("fetch_douban_subject", {
            "douban_subject_browser": lambda params: fetch_douban_subject(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "liepin":
        outcome = run_chain("fetch_liepin_job", {
            "liepin_job_browser": lambda params: fetch_liepin_job(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "xianyu":
        outcome = run_chain("fetch_xianyu_item", {
            "xianyu_item_browser": lambda params: fetch_xianyu_item(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "maimai":
        outcome = run_chain("fetch_maimai_post", {
            "maimai_post_browser": lambda params: fetch_maimai_post(candidate.url, params),
        }, health=health)
        title_override = outcome.value.get("title")
    elif candidate.platform == "reddit":
        outcome = run_chain("fetch_reddit_post", _reddit_channels(candidate.url), health=health)
        if isinstance(outcome.value, dict) and outcome.value.get("title"):
            title_override = outcome.value["title"]
    elif candidate.platform == "v2ex":
        outcome = run_chain("fetch_v2ex", _v2ex_channels(candidate.url), health=health)
        parsed = outcome.value if isinstance(outcome.value, dict) else {}
        if parsed.get("kind") != "topic":
            raise PipelineError("v2ex_url_requires_topic: 仅支持 V2EX 主题链接 /t/<id>", "INPUT_ERROR")
        parts = []
        body = str(parsed.get("content") or "").strip()
        if body:
            parts.append(body)
        reply_lines = []
        for row in (parsed.get("replies") or []):
            if not isinstance(row, dict):
                continue
            r_body = str(row.get("content") or "").strip()
            if r_body:
                reply_lines.append(f"[{row.get('author') or '匿名'}] {r_body}")
        if reply_lines:
            parts.append("\n\n".join(reply_lines))
        combined = "\n\n---\n\n".join(parts).strip()
        if not combined:
            raise PipelineError("v2ex_topic_empty", "EMPTY_RESULT")
        outcome.value = {
            **parsed,
            "text": combined,
            "text_source": "topic+replies" if reply_lines else "topic_content",
            "complete": True,
        }
        title_override = parsed.get("title")
    elif candidate.platform == "tieba":
        outcome = run_chain("fetch_tieba_post", {
            "tieba_post": lambda params: fetch_tieba_post(candidate.url, params),
        }, health=health)
        if isinstance(outcome.value, dict) and outcome.value.get("title"):
            title_override = outcome.value["title"]
    elif candidate.platform == "zhihu":
        outcome = run_chain("fetch_zhihu", {
            "zhihu_guest": lambda params: fetch_zhihu(candidate.url, params),
        }, health=health)
        parsed = outcome.value if isinstance(outcome.value, dict) else {}
        parts = []
        desc = str(parsed.get("description") or "").strip()
        if desc:
            parts.append(desc)
        for ans in (parsed.get("answers") or []):
            if isinstance(ans, dict) and ans.get("truncated"):
                raise PipelineError("zhihu_answer_truncated", "EMPTY_RESULT")
            if not isinstance(ans, dict):
                continue
            body = str(ans.get("content") or "").strip()
            if body:
                author = str(ans.get("author") or "").strip()
                parts.append(f"[{author}] {body}" if author else body)
        combined = "\n\n---\n\n".join(parts).strip()
        if not combined:
            raise PipelineError("zhihu_content_empty", "EMPTY_RESULT")
        outcome.value = {
            **parsed,
            "text": combined,
            "text_source": "zhihu_article" if parsed.get("kind") == "article" else "zhihu_answers",
            "complete": True,
        }
        if parsed.get("title"):
            title_override = parsed["title"]
    else:
        # 抖音没有「通用网页阅读」这条路：详情页是 JS 渲染，纯 HTTP 抓回来的是
        # "Please wait..." 空壳（2026-12-06 实测事故：蒸馏只拿到 14 字）。
        # 走到这里说明路由没接住（例如别的平台参数配了抖音链接），明确报错。
        if is_douyin_url(candidate.url):
            raise PipelineError("douyin_url_requires_detail_channel: "
                                "抖音链接只能走 douyin_share / douyin_detail，"
                                "通用网页阅读拿不到正文", "INPUT_ERROR")
        outcome = _fetch_read_web_with_middle_tier(candidate.url, health=health)
    result = _result_text(outcome.value, candidate.url)
    # 正文来源标注：抖音（asr/描述）与微博（详情响应/DOM/HTTP 兜底）都带。
    if candidate.platform in {"x", "telegram", "zhihu", "web", "bilibili", "youtube", "douyin", "weibo", "linkedin", "facebook",
                              "instagram", "boss", "hackernews", "arxiv", "semanticscholar",
                              "bluesky", "douban", "liepin", "xianyu", "maimai", "reddit",
                              "v2ex", "tieba"} \
            and isinstance(outcome.value, dict) and outcome.value.get("text_source"):
        result["text_source"] = outcome.value["text_source"]
    if isinstance(outcome.value, dict) and isinstance(outcome.value.get("diagnostics"), dict):
        result["diagnostics"] = outcome.value["diagnostics"]
    if title_override:
        result["title"] = title_override
    result["channel"] = outcome.used_channel
    result["text_len"] = len(result["text"])
    result["attempts"] = [attempt.channel_id for attempt in getattr(outcome, "attempts", [])
                            if not attempt.skipped]
    return result


def is_loopback_base_url(base_url):
    """网关是否落在本机环回地址上（默认路线的本机网关匿名免鉴权）。"""
    host = urlsplit(str(base_url or "")).hostname or ""
    return host.lower() in LOOPBACK_HOSTS


def _run_ed(text, *, run_dir, run_id, title, model=None,
            max_chars=DISTILL_MAX_CHARS, depth=DISTILL_DEPTH, timeout=None,
            base_url=None, fast=True, deep=False, on_subprocess=None,
            on_title_patched=None, profile=None, on_profile_score=None):
    """跑一次 ed，返回 ``(蒸馏版正文, 洞察版正文或 None)``。

    ``deep=True`` 对应 ed 的 ``--deep``：ed 在蒸馏版之后继续跑第一段/第二段，
    再把一份「洞察版」写到 ``<out>-洞察版.md``，两个产物都出自这一次子进程。
    （``air distill --insights`` 复用的是 ``_distill_insights`` —— 另起一次
    ``--deep`` 子进程，输入正文与模型相同，只是不跟着分块走。）

    ``fast=True`` 是管线一直以来的行为（长文按章采样，快）；``air distill``
    在 quick 之外的深度传 ``False``，让 ed 走完整通读 + 逐章讲述。
    """
    if model is None:
        model = resolve_distill_model()
    if not text.strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    gateway = base_url if base_url is not None else resolve_distill_base_url()
    env = os.environ.copy()
    # 凭据门槛：环回网关匿名可用（实测无 Authorization 也 200），此时给 ed 一个
    # 走专用变量名的非机密哨兵满足它的非空校验；非环回网关仍必须由使用者提供
    # OPENAI_API_KEY —— 缺了就如实抛 NEED_CREDENTIAL，不静默兜底。
    key_env = "OPENAI_API_KEY"
    if not env.get(key_env):
        if is_loopback_base_url(gateway):
            key_env = LOCAL_GATEWAY_KEY_ENV
            env[key_env] = LOCAL_GATEWAY_KEY
        else:
            raise PipelineError(
                "missing_key: OPENAI_API_KEY is required for a non-loopback distill gateway",
                "NEED_CREDENTIAL")
    with tempfile.TemporaryDirectory(prefix="air-ed-", dir=Path(run_dir).resolve()) as temporary:
        workdir = Path(temporary)
        source = workdir / "input.md"
        output = workdir / "output.md"
        source.write_text(text, encoding="utf-8")
        command = [
            sys.executable, "-m", "everything_distill", "run", str(source), "--workdir", str(workdir),
            "--out", str(output), "--runner", "openai", "--base-url", str(gateway),
            "--api-key-env", key_env,
            "--model", model, "--depth", depth,
            f"--title={title}", "--max-chars", str(max_chars),
        ]
        if profile:
            rules = workdir / "profile.md"
            rules.write_text(profile.markdown, encoding="utf-8")
            command.extend(["--profile", str(rules)])
        elif fast:
            command.append("--fast")
        if deep:
            command.append("--deep")
        if on_subprocess:
            on_subprocess()
        timeout_s = resolve_distill_timeout() if timeout is None else timeout
        try:
            subprocess.run(command, cwd=Path(__file__).parents[1], env=env, check=True,
                           capture_output=True, text=True, timeout=timeout_s)
        except subprocess.TimeoutExpired as exc:
            raise PipelineError(
                f"distill_timeout: ed did not finish within {timeout_s:g}s", "TIMEOUT") from exc
        except subprocess.CalledProcessError as exc:
            # 只报退出码的话，真正的原因（上游 4xx、模型不存在、额度耗尽）全丢了。
            tail = _stderr_tail(exc.stderr)
            detail = f"distill_failed: ed exited {exc.returncode}"
            raise PipelineError(f"{detail}: {tail}" if tail else detail,
                                "UPSTREAM_BROKEN") from exc
        if not output.exists() or not output.read_text(encoding="utf-8").strip():
            raise PipelineError("no_content: ed returned empty output", "EMPTY_RESULT")
        if profile and on_profile_score:
            try:
                score = json.loads((workdir / "profile-score.json").read_text(encoding="utf-8"))
                if type(score) not in (int, float) or not 0 <= score <= 100:
                    raise ValueError("invalid score")
            except (OSError, ValueError) as exc:
                raise PipelineError("missing or invalid profile score", "UPSTREAM_BROKEN") from exc
            on_profile_score(score)
        distilled = output.read_text(encoding="utf-8")
        lines = distilled.splitlines()
        title_patched = bool(lines and lines[0].strip() == "# input.md")
        if on_title_patched:
            on_title_patched(bool(profile) or title_patched)
        if title_patched:
            from everything_distill.render.document import clean_title

            lines[0] = f"# {clean_title(title)}"
            distilled = "\n".join(lines)
        insights = None
        if deep:
            # ed 的洞察版落在 --out 的同级：output.md → output-洞察版.md。
            insights_path = output.with_name(f"{output.stem}-洞察版.md")
            insights = (insights_path.read_text(encoding="utf-8")
                        if insights_path.exists() else "")
            if not insights.strip():
                # 洞察版是 --insights 的唯一交付物，缺了不能假装成功。
                raise PipelineError("insights_missing: ed 没有产出洞察版", "EMPTY_RESULT")
        return distilled, insights


def _distill(text, *, run_dir, run_id, title, model=None,
             max_chars=DISTILL_MAX_CHARS, depth=DISTILL_DEPTH, timeout=None,
             base_url=None, fast=True, on_subprocess=None, on_title_patched=None,
             profile=None, on_profile_score=None):
    """单次蒸馏（管线一直用的形状）：只返回蒸馏版正文。"""
    distilled, _ = _run_ed(text, run_dir=run_dir, run_id=run_id, title=title,
                           model=model, max_chars=max_chars, depth=depth,
                           timeout=timeout, base_url=base_url, fast=fast,
                           on_subprocess=on_subprocess,
                           on_title_patched=on_title_patched, profile=profile,
                           on_profile_score=on_profile_score)
    return distilled


def _distill_insights(text, *, run_dir, run_id, title, model=None,
                      max_chars=DISTILL_MAX_CHARS, depth=DISTILL_DEPTH,
                      timeout=None, base_url=None, fast=False,
                      on_subprocess=None, on_title_patched=None):
    """单独跑一次 ed 的 ``--deep``，只取洞察版正文。"""
    _, insights = _run_ed(text, run_dir=run_dir, run_id=run_id, title=title,
                          model=model, max_chars=max_chars, depth=depth,
                          timeout=timeout, base_url=base_url, fast=fast, deep=True,
                          on_subprocess=on_subprocess,
                          on_title_patched=on_title_patched)
    if insights is None:  # deep=True 时 _run_ed 已经保证非空，这里只是类型兜底
        raise PipelineError("insights_missing: ed 没有产出洞察版", "EMPTY_RESULT")
    return insights


def split_for_distill(text, *, chunk_chars=DISTILL_CHUNK_CHARS, max_chunks=DISTILL_MAX_CHUNKS):
    """把正文按段落边界切成若干块；返回 ``(chunks, truncated_chars)``。

    优先在空行（段落）处切；单段就超过 ``chunk_chars`` 时硬切，保证每块都能一次
    交给 ed。``truncated_chars`` 是块数超上限后被丢掉的字数（没丢就是 0）——
    调用方据此如实写 ``truncated_for_distill``，不假装全量蒸过。
    """
    if chunk_chars <= 0:
        raise ValueError("chunk_chars must be positive")
    if max_chunks <= 0:
        raise ValueError("max_chunks must be positive")
    # 保留段落分隔符（(?<=\n\n) 把分隔符留在前一段末尾），拼回去后字符数与
    # 原文严格相等 —— 分块不能顺手吞掉正文里的空行。
    paragraphs = [part for part in re.split(r"(?<=\n\n)", str(text)) if part]
    chunks = []
    current = ""
    for paragraph in paragraphs:
        candidate = paragraph if not current else current + paragraph
        if len(candidate) <= chunk_chars:
            current = candidate
            continue
        if current:
            chunks.append(current)
            current = ""
        # 单段超长：按字符硬切
        while len(paragraph) > chunk_chars:
            chunks.append(paragraph[:chunk_chars])
            paragraph = paragraph[chunk_chars:]
        current = paragraph
    if current:
        chunks.append(current)
    chunks = [chunk for chunk in chunks if chunk.strip()]
    if len(chunks) > max_chunks:
        kept = chunks[:max_chunks]
        dropped_chars = sum(len(chunk) for chunk in chunks[max_chunks:])
        return kept, dropped_chars
    return chunks, 0


def merge_chunk_distillations(parts, title):
    """把各块蒸馏结果合并成一份文档：第 1 块沿用标题，其余块带段首注记。

    ``parts`` 是 ``[(chunk_chars, distilled_body), ...]``（按原文顺序）。合并只做
    拼接与去重标题，不再调一次模型 —— 每块的内容都保留，不给二次蒸馏机会丢细节。
    """
    total = sum(chars for chars, _ in parts)
    lines = [f"# {title}", ""]
    lines.append(f"> 长文分块蒸馏：共 {len(parts)} 块（合计 {total} 字），各块独立蒸馏后按原文顺序合并；"
                 "跨块引用请回原文核对。")
    cursor = 1
    for index, (chars, body) in enumerate(parts, 1):
        body_lines = body.splitlines()
        if body_lines and body_lines[0].startswith("# "):
            body_lines = body_lines[1:]
        body_text = "\n".join(body_lines).strip()
        if index > 1:
            lines.append("")
            lines.append(f"## 第 {index} 块（原文 {cursor}-{cursor + chars - 1} 字）")
        cursor += chars
        lines.append("")
        lines.append(body_text)
    return "\n".join(lines).rstrip() + "\n"


def _distill_document(text, *, run_dir, run_id, title, model=None, depth=DISTILL_DEPTH,
                      chunk_threshold=DISTILL_CHUNK_THRESHOLD,
                      chunk_chars=DISTILL_CHUNK_CHARS, max_chunks=DISTILL_MAX_CHUNKS,
                      fast=True, on_subprocess=None, on_title_patched=None, profile=None, history=None):
    """蒸馏一份可能很长的正文，返回 ``(body, provenance)``。

    正文不超过 ``chunk_threshold`` 时就是一次普通蒸馏（行为与以前一致）；超过就按
    段落切块、逐块蒸馏再合并。``provenance`` 里的 ``distill_chunks`` /
    ``distill_chunk_chars`` / ``distill_input_chars`` / ``truncated_for_distill``
    都是按实际发生的事写，不按计划写。
    """
    if not str(text or "").strip():
        raise PipelineError("no_content", "EMPTY_RESULT")
    if history and history["reused"]:
        if on_title_patched:
            on_title_patched(True)
        return "# 本期沿用往期蒸馏", {
            "distill_input_chars": 0, "truncated_for_distill": False,
            **({"profile": profile.name} if profile else {}),
        }
    scores = []
    options = {"profile": profile, "on_profile_score": scores.append} if profile else {}
    extra = {"profile": profile.name, "profile_scores": scores} if profile else {}
    if len(text) <= chunk_threshold:
        body = _distill(text, run_dir=run_dir, run_id=run_id, title=title,
                        model=model, max_chars=chunk_chars, depth=depth, fast=fast,
                        on_subprocess=on_subprocess, on_title_patched=on_title_patched,
                        **options)
        return body, {**extra, "distill_input_chars": len(text), "truncated_for_distill": False}
    chunks, dropped = split_for_distill(text, chunk_chars=chunk_chars, max_chunks=max_chunks)
    if len(chunks) == 0:
        raise PipelineError("no_content", "EMPTY_RESULT")
    fed = sum(len(chunk) for chunk in chunks)
    if len(chunks) == 1 and not dropped:
        body = _distill(chunks[0], run_dir=run_dir, run_id=run_id, title=title,
                        model=model, max_chars=chunk_chars, depth=depth, fast=fast,
                        on_subprocess=on_subprocess, on_title_patched=on_title_patched,
                        **options)
        return body, {**extra, "distill_input_chars": fed, "truncated_for_distill": False}
    bodies = []
    for chunk in chunks:
        distilled = _distill(chunk, run_dir=run_dir, run_id=run_id, title=title,
                             model=model, max_chars=chunk_chars, depth=depth, fast=fast,
                             on_subprocess=on_subprocess, **options)
        bodies.append((len(chunk), distilled))
    merged = merge_chunk_distillations(bodies, title)
    # 合并稿的标题是 AIR 按候选标题写的（每块的 ed 标题都被去掉），所以这一步
    # 等同于「标题由候选标题决定」。
    if on_title_patched:
        on_title_patched(True)
    return merged, {
        **extra,
        "distill_input_chars": fed,
        "truncated_for_distill": bool(dropped),
        "distill_chunks": len(chunks),
        "distill_chunk_chars": [len(chunk) for chunk in chunks],
    }


def archive_item(output_dir, filename, metadata, body, *, source_text=None):
    """Write one Markdown artifact with all required provenance fields."""
    missing = [key for key in REQUIRED_PROVENANCE if key not in metadata]
    if missing:
        raise ValueError(f"missing provenance fields: {', '.join(missing)}")
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / Path(filename).name
    provenance = {key: metadata[key] for key in REQUIRED_PROVENANCE}
    if metadata.get("text_source"):
        provenance["text_source"] = metadata["text_source"]
    # 平台专属的完整度诊断（当前只有 X 串文通道）：存在就照原值写出，
    # 不做合并、不加默认值 —— 未知就写 null，不能用 0 冒充「没有缺」。
    for key in X_THREAD_PROVENANCE:
        if key in metadata:
            provenance[key] = metadata[key]
    for key in DISTILL_PROVENANCE:
        if key in metadata:
            provenance[key] = metadata[key]
    for key in ("pick_score", "pick_reasons", "pick_sources", "excerpt_only", "history"):
        if key in metadata and metadata[key] is not None:
            provenance[key] = metadata[key]
    front_matter = yaml.safe_dump(provenance, allow_unicode=True, sort_keys=False).strip()
    # 采样模式的归档在正文头部带一行可读说明，读者不看 provenance 也能分辨。
    # 「仅覆盖首尾」只在真的会被截断时才写：ed 的快速采样只在正文超过
    # ED_SAMPLE_HEAD_TAIL_MIN_CHARS 字时才切到按块采样（详见该常量注释），
    # 短文是整篇进模型的，写「仅覆盖首尾」就是假话。措辞用「可能」，不写死。
    header_note = ""
    if metadata.get("distill_sampled"):
        depth = metadata["distill_depth"]
        if metadata.get("distill_input_chars", 0) > ED_SAMPLE_HEAD_TAIL_MIN_CHARS:
            header_note = (f"> 蒸馏深度：{depth}"
                           f"（采样模式：长文经 ed 采样处理，可能仅覆盖首尾；引用请回原文核对）\n\n")
        else:
            header_note = f"> 蒸馏深度：{depth}（采样模式；引用请回原文核对）\n\n"
    note = history_note(metadata.get("history") or {}, source_text)
    if note:
        body = body.rstrip() + "\n\n" + note
    path.write_text(f"---\n{front_matter}\n---\n\n{header_note}{body.rstrip()}\n",
                    encoding="utf-8")
    return path


def _url_direct_candidates(source, query, url):
    """Build a single candidate directly from a URL (x / xiaoyuzhou pipeline flow).

    直链候选不指定通道偏好：``needs_browser`` 保持 False，让注册表链自己决定
    顺序（``x_thread`` → 三个镜像 → ``x_browser`` 兜底）。这里曾经写死 True，
    导致 ``fetch_candidate`` 把 channel_ids 收窄成 ``["x_browser"]``，整条
    镜像链（含 x_thread）一次都不会被尝试，浏览器一不可用就全链失败。
    """
    if not url:
        raise ValueError(f"url is required for {source} source")
    candidate = Candidate(source, url.rsplit("/", 1)[-1], url, canonicalize_url(url), "", None,
                          None, platform_fetchability(source), "direct",
                          datetime.now(timezone.utc).isoformat(), query or "",
                          needs_browser=False)
    return [candidate], {}, "direct"


def _youtube_discovery(source, query, url, top):
    return discover_youtube(query, top)


def _bilibili_discovery(source, query, url, top):
    return search_bilibili(query, top)


def _x_discovery(source, query, url, top, diagnostics=None):
    """X platform discovery.

    Two entry paths, both already established elsewhere in AIR:

    * a URL in hand -> one direct candidate (the ``pipeline --source x --url``
      flow), unchanged;
    * a keyword in hand -> topic search through the ``x_topic_ego`` channel
      (the ``search_x_topic`` action), which is what the topic flow and the
      ``--source all`` aggregation need.  The subscription-source channel
      (``discover_x_timeline``) is a different entry point and is untouched.
    """
    if url:
        return _url_direct_candidates(source, query, url)
    if not query:
        raise ValueError(f"url is required for {source} source")
    return discover_x_topic(query, top, diagnostics=diagnostics)


def _url_only_discovery(source, query, url, top):
    """Discovery for platforms that only accept a URL."""
    if source == "telegram" and not is_telegram_url(url or ""):
        raise ValueError("a public Telegram channel URL is required")
    return _url_direct_candidates(source, query, url)


def _douyin_discovery(source, query, url, top):
    return discover_douyin(query, top)


def _xiaohongshu_discovery(source, query, url, top):
    return discover_xhs(query, top)


def _github_discovery(source, query, url, top):
    return search_github(query, top)


def _weibo_discovery(source, query, url, top):
    return discover_weibo(query, top)


def _rss_discovery(source, query, url, top):
    return discover_rss(query, top)


def _linkedin_discovery(source, query, url, top):
    return search_linkedin_jobs(query, top)


def _facebook_discovery(source, query, url, top):
    return search_facebook(query, top)


def _boss_discovery(source, query, url, top):
    return search_boss(query, top)


def _news_discovery(source, query, url, top, diagnostics=None, window=None):
    options = {"days": window["days"]} if window else {}
    return search_news(query, top, source=source, diagnostics=diagnostics, **options)


def _hackernews_discovery(source, query, url, top, window=None):
    return search_hackernews(query, top, window=window) if window else search_hackernews(query, top)


def _arxiv_discovery(source, query, url, top):
    return search_arxiv(query, top)


def _semanticscholar_discovery(source, query, url, top):
    return search_semantic_scholar(query, top)


def _bluesky_discovery(source, query, url, top):
    return search_bluesky(query, top)


def _douban_discovery(source, query, url, top):
    return search_douban(query, top)


def _liepin_discovery(source, query, url, top):
    return search_liepin(query, top)


def _xianyu_discovery(source, query, url, top):
    return search_xianyu(query, top)


def _maimai_discovery(source, query, url, top):
    return search_maimai(query, top)


def _tieba_discovery(source, query, url, top):
    return search_tieba(query, top)


def _zhihu_discovery(source, query, url, top, *, allow_official=True):
    return discover_account_search("zhihu", query, top, allow_official=allow_official)


def _reddit_discovery(source, query, url, top):
    # Reddit 的关键词搜索走登录态/游客桥通道（registry action ``search_reddit``
    # → 通道 ``reddit_search``）；未配桥报 NEED_CONFIG，配了桥但没登录报
    # NEED_CREDENTIAL，都不伪装成空结果。
    return discover_account_search("reddit", query, top)


# Platform -> discovery entry (discover function + argument assembly).  The
# order defines which platform's candidates win a canonical-URL collision in
# ``--source all`` (first occurrence is kept).
_DISCOVERY_REGISTRY = {
    "youtube": _youtube_discovery,
    "bilibili": _bilibili_discovery,
    "x": _x_discovery,
    "douyin": _douyin_discovery,
    "xiaohongshu": _xiaohongshu_discovery,
    "github": _github_discovery,
    "weibo": _weibo_discovery,
    "rss": _rss_discovery,
    "xiaoyuzhou": _url_only_discovery,
    "telegram": _url_only_discovery,
    "linkedin": _linkedin_discovery,
    "facebook": _facebook_discovery,
    "boss": _boss_discovery,
    "hackernews": _hackernews_discovery,
    **dict.fromkeys(NEWS_SOURCES, _news_discovery),
    "arxiv": _arxiv_discovery,
    "semanticscholar": _semanticscholar_discovery,
    "bluesky": _bluesky_discovery,
    "douban": _douban_discovery,
    "liepin": _liepin_discovery,
    "xianyu": _xianyu_discovery,
    "maimai": _maimai_discovery,
    "zhihu": _zhihu_discovery,
    # 贴吧（游客 JSON 搜索）与 Reddit（游客/登录态桥搜索）排在既有平台之后，
    # 不抢既有的 canonical URL 归属。
    "tieba": _tieba_discovery,
    "reddit": _reddit_discovery,
    # TODO: kuaishou search 待登录态验过后再接 --sources all
}

_DISCOVER_ACTIONS = {"youtube": "search_youtube", "rss": "fetch_feed",
                     "bilibili": "search_bilibili", "github": "search_github",
                     "douyin": "search_douyin", "xiaohongshu": "search_xhs",
                     "weibo": "search_weibo", "linkedin": "search_linkedin",
                     "facebook": "search_facebook", "boss": "search_boss",
                     **dict.fromkeys(NEWS_SOURCES, "search_news"),
                     "hackernews": "search_hackernews", "arxiv": "search_arxiv",
                     "semanticscholar": "search_semantic_scholar", "bluesky": "search_bluesky",
                     "douban": "search_douban", "liepin": "search_liepin",
                     "xianyu": "search_xianyu", "maimai": "search_maimai",
                     "zhihu": "search_zhihu",
                     "tieba": "search_tieba", "reddit": "search_reddit"}



# 只接受 URL、没有关键词发现路径的平台。``--source all`` 是关键词轮次，
# 这类平台没输入可跑：记「跳过」，不记错误。
_URL_ONLY_SOURCES = frozenset({"xiaoyuzhou", "telegram"})


def _discover_action(source, query, url):
    """The registry action a platform's discovery runs, if any.

    ``x`` has two entry paths: a URL in hand yields one direct candidate (no
    discover action runs), a keyword in hand runs topic search through the
    ``search_x_topic`` action.
    """
    if source == "x":
        return None if url else "search_x_topic"
    return _DISCOVER_ACTIONS.get(source)


def _discover(*, source, query, url, top, diagnostics=None):
    discover = _DISCOVERY_REGISTRY.get(source)
    if discover is None:
        raise ValueError(f"unsupported source: {source}")
    if source == "x" or source in NEWS_SOURCES:
        return discover(source=source, query=query, url=url, top=top,
                        diagnostics=diagnostics)
    return discover(source=source, query=query, url=url, top=top)


def discover_all_candidates(*, query=None, url=None, top=1, sources=None, days=None):
    """Run discovery on every registered platform and return raw candidates.

    Single-platform failures are recorded per platform (error_class kept) and
    never abort the round; candidates are tagged with their source platform and
    deduplicated across platforms by canonical URL, keeping the first
    occurrence and recording later ones with ``duplicate_of``.

    ``sources`` narrows the platform list (``None`` = the whole registry, in
    registry order).  Nothing is written to disk: ``air search`` needs the
    ``Candidate`` objects themselves (they carry the fields the relevance
    sort reads), ``pipeline --source all`` needs the report fragment.
    """
    window = make_window(days, query, url)
    implicit_all = sources is None
    if implicit_all:
        # The default round runs the chain once. The two provider names are explicit pins.
        sources = [s for s in _DISCOVERY_REGISTRY if s not in ("gdelt", "google_news")]
    sources = list(dict.fromkeys(sources))
    unknown = [source for source in sources if source not in _DISCOVERY_REGISTRY]
    if unknown:
        raise ValueError("unsupported source: " + ", ".join(unknown))
    result = {"candidates": [], "platforms": {}, "duplicates": [], "errors": [],
              "quality_dropped": {}, "counters": {"discover_actions": {}}}
    if window:
        result["time_window"] = window
    seen = {}
    for source in sources:
        discover = _DISCOVERY_REGISTRY[source]
        if source in _URL_ONLY_SOURCES and (not url or
                (source == "telegram" and not is_telegram_url(url)) or
                (source == "xiaoyuzhou" and is_telegram_url(url))):
            # 没有 URL 就没有输入：这是跳过，不是这条通道坏了。记成
            # INPUT_ERROR 会让每一轮 all 都挂一条假错误，把真错误淹掉。
            result["platforms"][source] = {"skipped": "url_only"}
            continue
        # A Telegram link must not be claimed by X's earlier direct-URL route.
        input_url = None if source == "x" and is_telegram_url(url or "") else url
        if source == "x" and not input_url and not query:
            result["platforms"][source] = {"skipped": "no_query"}
            continue
        action = _discover_action(source, query, input_url)
        if action:
            result["counters"]["discover_actions"][action] = 1
        platform_diagnostics = {}
        # Ask the time-aware feeds for one page, then independently check
        # every date before applying the per-source cap and cross-source dedupe.
        native = window and (source in NEWS_SOURCES or source == "hackernews")
        options = {"window": window} if native else {}
        limit = max(top, 10) if native else max(top, 1)
        try:
            if source == "zhihu" and implicit_all:
                # Only an explicit Zhihu selection may use the limited official quota.
                platform_diagnostics["official_search"] = "skipped_implicit_all"
                candidates, dropped, channel = discover(
                    source=source, query=query, url=url, top=max(top, 1), allow_official=False)
            elif source == "x" or source in NEWS_SOURCES:
                candidates, dropped, channel = discover(
                    source=source, query=query, url=input_url,
                    top=limit, diagnostics=platform_diagnostics, **options)
            else:
                candidates, dropped, channel = discover(
                    source=source, query=query, url=url,
                    top=YOUTUBE_MAX_CANDIDATES if source == "youtube" else limit, **options)
        except Exception as exc:
            classified = classify(exc)
            result["errors"].append({"platform": source,
                                     "error_class": classified.error_class.value,
                                     "detail": classified.detail})
            continue
        discovered_count = len(candidates)
        if window:
            candidates, time_counts = filter_window(candidates, window)
        kept = 0
        for candidate in annotate(candidates):
            if window and kept >= top:
                break
            key = candidate.canonical_url or candidate.url
            if key and key in seen:
                result["duplicates"].append({
                    "platform": candidate.platform, "url": candidate.url,
                    "canonical_url": candidate.canonical_url,
                    "duplicate_of": seen[key]})
                continue
            if key:
                seen[key] = key
            result["candidates"].append(candidate)
            kept += 1
        result["quality_dropped"][source] = dict(dropped)
        platform_entry = {"discovered_channel": channel,
                          "discovered": discovered_count, "kept": kept}
        if window:
            platform_entry["time_filter"] = time_counts
        if platform_diagnostics:
            platform_entry["diagnostics"] = dict(platform_diagnostics)
        result["platforms"][source] = platform_entry
    return result


def _discover_all(*, query=None, url=None, top=1, output_dir=None, run_id=None,
                  sources=None, source="all", profile=None, days=None):
    """Run discovery on every registered platform and aggregate one manifest."""
    run_id = run_id or datetime.now().strftime("air-all-%Y%m%d-%H%M%S-%f")
    run_dir = Path(output_dir or Path("runs") / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    http_before = http_request_stats()
    discovered = discover_all_candidates(
        query=query, url=url, top=top, sources=sources, **({"days": days} if days is not None else {}))
    selected_candidates = discovered["candidates"]
    if profile:
        from .ranking import merge_and_rank
        ranked = merge_and_rank(selected_candidates, query or url or "", weights=profile.weights)
        selected_candidates = ranked["candidates"]
        discovered["duplicates"].extend(ranked["duplicates"])
        for reason, count in ranked["dropped"].items():
            dropped = discovered["quality_dropped"]
            dropped[reason] = dropped.get(reason, 0) + count
    report = {"run_id": run_id, "source": source, "query": query or url,
              "pipeline_version": PIPELINE_VERSION,
              **({"profile": profile.name} if profile else {}),
              "quality_dropped": discovered["quality_dropped"],
              "selected": len(selected_candidates),
              "selected_candidates": [
                  {"platform": candidate.platform, "url": candidate.url,
                   "title": candidate.title, "canonical_url": candidate.canonical_url,
                   "fetchability": candidate.fetchability,
                   "published_at": candidate.published_at, "source_channel": candidate.source_channel,
                   **({"score": candidate.score, "score_reasons": candidate.score_reasons}
                      if profile else {}),
                   **({"seen_at": candidate.metrics["seen_at"]}
                      if (candidate.metrics or {}).get("seen_at") else {}),
                   **({"excerpt_only": True} if (candidate.metrics or {}).get("excerpt_only") else {})}
                  for candidate in selected_candidates],
              "duplicates": discovered["duplicates"], "archived": [], "fetches": [],
              "candidate_failures": [], "errors": discovered["errors"],
              # 纯发现轮不抓不蒸：这两个计数如实写 0（形状与单平台轮一致）。
              "counters": {**discovered["counters"], "fetch_channel_attempts": {},
                           "ed_subprocesses": 0},
              "platforms": discovered["platforms"]}
    report["counters"]["http_requests"] = http_request_delta(http_before)
    report["counters"]["http_requests_scope"] = HTTP_REQUEST_SCOPE
    write_window_report(run_dir, report, discovered)
    _write_manifest(run_dir, report)
    report["manifest"] = str(run_dir / "manifest.json")
    return report


def discover_and_autopick(*, query, sources=None, top=3, per_source_top=5,
                          strategy="diversity", max_per_platform=2,
                          max_attempts=None,
                          output_dir=None, run_id=None,
                          distill=False, distill_model=None,
                          distill_depth=DISTILL_DEPTH, fetcher=None, profile=None,
                          library=None, topic=None, days=None):
    """Multi-source discovery → merge/dedupe + explainable ranking → auto-pick top N fetch.

    Automatically advances to the next candidate on fetch failure, preserves
    snippets with ``excerpt_only=True`` when full text cannot be fetched, and
    optionally distills picked full-text items while recording pick scores and
    reasons in ``manifest.json``.
    """
    if not str(query or "").strip():
        raise ValueError("query is required")
    if top <= 0:
        raise ValueError("top must be positive")
    validate_history_options(library, topic)
    profile = load_profile(profile)
    if distill and distill_model is None:
        distill_model = resolve_distill_model()

    from .ranking import merge_and_rank, pick_and_fetch

    run_id = run_id or datetime.now().strftime("air-autopick-%Y%m%d-%H%M%S-%f")
    run_dir = Path(output_dir or Path("runs") / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    http_before = http_request_stats()

    discovered = discover_all_candidates(
        query=query, top=max(per_source_top, top), sources=sources,
        **({"days": days} if days is not None else {}),
    )
    ranked_bundle = merge_and_rank(discovered["candidates"], query,
                                   weights=profile.weights if profile else None)
    ranked_candidates = ranked_bundle["candidates"]
    pick_result = pick_and_fetch(
        ranked_candidates,
        top=top,
        strategy=strategy,
        max_per_platform=max_per_platform,
        max_attempts=max_attempts,
        fetcher=fetcher,
    )

    all_duplicates = list(discovered["duplicates"]) + list(ranked_bundle["duplicates"])
    archived = []
    fetches = []
    ed_count = 0

    for idx, item in enumerate(pick_result["picked"], 1):
        fetches.append({
            "url": item["url"],
            "platform": item["platform"],
            "channel": item["fetch_channel"],
            "complete": item["complete"],
            "text_chars": item["text_chars"],
            "score": item["score"],
            "score_reasons": item["score_reasons"],
            "sources": item["sources"],
            "excerpt_only": False,
        })
        if distill:
            title = item["title"]
            history = lookup_history(
                run_dir=run_dir, text=item["text"], title=title, url=item["url"], query=query,
                model=distill_model, depth=distill_depth, profile=profile, complete=item["complete"],
                library=library, topic=topic)
            fetches[-1]["history"] = history
            title_state = {"patched": False}
            body, distill_provenance = _distill_document(
                item["text"], run_dir=run_dir, run_id=run_id, title=title,
                model=distill_model, depth=distill_depth, profile=profile, history=history,
                on_subprocess=lambda: None,
                on_title_patched=lambda value: title_state.__setitem__("patched", value),
            )
            if not history["reused"]:
                ed_count += distill_provenance.get("distill_chunks", 1)
            chunk_provenance = {key: distill_provenance[key]
                                for key in DISTILL_PROVENANCE if key in distill_provenance}
            metadata = {
                "run_id": run_id, "query": query, "source": item["platform"],
                "discovered_channel": item["source_channel"],
                "fetch_channel": item["fetch_channel"],
                "url": item["url"], "fetched_at": item["fetched_at"],
                "distill_model": distill_model,
                "distilled_at": datetime.now(timezone.utc).isoformat(),
                "distill_depth": distill_depth,
                "history": history,
                "distill_sampled": not history["reused"] and not profile and is_sampled_depth(distill_depth),
                "complete": item["complete"], "pipeline_version": PIPELINE_VERSION,
                "content_chars": item["text_chars"],
                "distill_input_chars": distill_provenance["distill_input_chars"],
                "truncated_for_distill": distill_provenance["truncated_for_distill"],
                "title_source": "candidate_title" if title_state["patched"] else "ed_generated",
                "title_patched": title_state["patched"],
                "pick_score": item["score"],
                "pick_reasons": item["score_reasons"],
                "pick_sources": item["sources"],
                "excerpt_only": False,
                **chunk_provenance,
            }
            slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:60] or "item"
            path = archive_item(run_dir, f"{idx:02d}-{item['platform']}-{slug}.md", metadata, body,
                                source_text=item["text"])
            archived.append(path.name)

    report = {
        "run_id": run_id,
        "source": "all" if not sources else ",".join(sources),
        "query": query,
        **({"profile": profile.name} if profile else {}),
        "pipeline_version": PIPELINE_VERSION,
        "merge_stats": {
            "raw_candidates": ranked_bundle["raw_count"] + len(discovered["duplicates"]),
            "merged_candidates": ranked_bundle["merged_count"],
            "duplicates_merged": len(all_duplicates),
        },
        "quality_dropped": {**discovered["quality_dropped"], **ranked_bundle["dropped"]},
        "selected": len(ranked_candidates),
        "selected_candidates": [
            {
                "platform": cand.platform,
                "url": cand.url,
                "title": cand.title,
                "canonical_url": cand.canonical_url,
                "fetchability": cand.fetchability,
                "source_channel": cand.source_channel,
                **({"published_at": cand.published_at, "seen_at": (cand.metrics or {}).get("seen_at"),
                    "excerpt_only": bool((cand.metrics or {}).get("excerpt_only"))}
                   if days is not None else {}),
                "sources": list((cand.metrics or {}).get("sources") or [cand.source_channel]),
                "score": cand.score,
                "score_reasons": list(cand.score_reasons or []),
            }
            for cand in ranked_candidates
        ],
        "auto_pick": {
            "stats": pick_result["stats"],
            "picked": [
                {k: v for k, v in item.items() if k != "text"}
                for item in pick_result["picked"]
            ],
            "excerpt_fallbacks": [
                {k: v for k, v in item.items() if k != "text"}
                for item in pick_result["excerpt_fallbacks"]
            ],
        },
        "duplicates": all_duplicates,
        "archived": archived,
        "fetches": fetches,
        "candidate_failures": [
            {
                "url": fb["url"],
                "platform": fb["platform"],
                "error_class": fb["fetch_error_class"],
                "detail": fb["fetch_error_detail"],
                "excerpt_only": True,
                "score": fb["score"],
                "score_reasons": fb["score_reasons"],
            }
            for fb in pick_result["excerpt_fallbacks"]
        ],
        "errors": discovered["errors"],
        "counters": {
            **discovered["counters"],
            "fetch_channel_attempts": {},
            "ed_subprocesses": ed_count,
        },
        "platforms": discovered["platforms"],
    }
    report["counters"]["http_requests"] = http_request_delta(http_before)
    report["counters"]["http_requests_scope"] = HTTP_REQUEST_SCOPE
    write_window_report(run_dir, report, discovered)
    _write_manifest(run_dir, report)
    report["manifest"] = str(run_dir / "manifest.json")
    return report


def run_pipeline(*, source, query=None, url=None, top=1, output_dir=None, run_id=None,
                 distill_model=None, distill_depth=DISTILL_DEPTH,
                 auto_pick=False, pick_strategy="diversity", max_per_platform=2,
                 max_attempts=None, sources=None, distill=False, x_replies=None, profile=None,
                 library=None, topic=None, days=None):
    """Run discovery, quality gate, selection, registered fetch, ed, and archive."""
    if top <= 0:
        raise ValueError("top must be positive")
    validate_history_options(library, topic)
    profile = load_profile(profile)
    if days is not None and (url or source in _URL_ONLY_SOURCES):
        raise ValueError("days requires a keyword query, not a direct URL source")
    discovery_only = source in NEWS_SOURCES or source == "zhihu" or days is not None
    if discovery_only:
        if not str(query or "").strip():
            raise ValueError("query is required")
        if source != "all":
            sources = [source]
        auto_pick = auto_pick or distill
    if (source == "all" or discovery_only) and auto_pick:
        return discover_and_autopick(
            query=query,
            sources=sources,
            top=top,
            strategy=pick_strategy,
            max_per_platform=max_per_platform,
            max_attempts=max_attempts,
            output_dir=output_dir,
            run_id=run_id,
            distill=distill,
            fetcher=(None if x_replies is None else
                     lambda item: fetch_candidate(item, x_replies=x_replies)),
            distill_model=distill_model,
            distill_depth=distill_depth, profile=profile, library=library, topic=topic, days=days,
        )
    if source == "all" or discovery_only:
        # 纯发现轮不蒸馏：不该在干净环境里逼人先配模型/钥匙。
        return _discover_all(query=query, url=url, top=top, output_dir=output_dir,
                             run_id=run_id, sources=sources, source=source, profile=profile, days=days)
    if source in _URL_ONLY_SOURCES and not url:
        raise ValueError(f"url is required for {source} source")
    if source == "x" and not url and not query:
        raise ValueError(f"url is required for {source} source")
    if source != "x" and source not in _URL_ONLY_SOURCES and not query:
        raise ValueError("query is required")
    if distill_model is None:
        distill_model = resolve_distill_model()
    run_id = run_id or datetime.now().strftime("air-%Y%m%d-%H%M%S-%f")
    run_dir = Path(output_dir or Path("runs") / run_id)
    run_dir.mkdir(parents=True, exist_ok=True)
    http_before = http_request_stats()
    report = {"run_id": run_id, "source": source, "query": query or url,
              **({"profile": profile.name} if profile else {}),
              "distill_model": distill_model,
              "distill_depth": distill_depth, "distill_sampled": not profile and is_sampled_depth(distill_depth),
              "quality_dropped": {}, "selected": 0, "selected_candidates": [],
              "archived": [], "fetches": [], "errors": [],
              "candidate_failures": [], "counters": {"discover_actions": {},
              "fetch_channel_attempts": {}, "ed_subprocesses": 0}}
    discover_diagnostics = {}
    try:
        discover_action = _discover_action(source, query, url)
        if discover_action:
            report["counters"]["discover_actions"][discover_action] = 1
        candidates, discovered_dropped, discovered_channel = _discover(
            source=source, query=query, url=url,
            top=YOUTUBE_MAX_CANDIDATES if source == "youtube" else max(top, 1),
            diagnostics=discover_diagnostics)
        report["discovered_channel"] = discovered_channel
        if discover_diagnostics:
            # 发现侧诊断（X 话题翻页：请求页数/实捕页数/游标是否跟进）。
            report["discover_diagnostics"] = dict(discover_diagnostics)
        report["quality_dropped"] = discovered_dropped
        limit = YOUTUBE_MAX_CANDIDATES if source == "youtube" else top
        if profile:
            from .ranking import merge_and_rank
            ranked = merge_and_rank(list(annotate(candidates)), query or url, weights=profile.weights)
            selected, selected_dropped = ranked["candidates"][:limit], ranked["dropped"]
        else:
            from .ranking import score_candidate
            selected, selected_dropped = select_candidates(candidates, query or url, limit)
            for cand in selected:
                cand.score, cand.score_reasons = score_candidate(cand, query or url or "")
        for key, value in selected_dropped.items():
            report["quality_dropped"][key] = report["quality_dropped"].get(key, 0) + value
        report["selected"] = len(selected)
        report["selected_candidates"] = [
            {"url": candidate.url, "title": candidate.title,
             "canonical_url": candidate.canonical_url,
             "fetchability": candidate.fetchability,
             "score": candidate.score,
             "score_reasons": list(candidate.score_reasons or [])}
            for candidate in selected
        ]
    except Exception as exc:
        classified = classify(exc)
        report["errors"].append({"error_class": classified.error_class.value, "detail": classified.detail})
        report["counters"]["http_requests"] = http_request_delta(http_before)
        report["counters"]["http_requests_scope"] = HTTP_REQUEST_SCOPE
        _write_manifest(run_dir, report)
        report["manifest"] = str(run_dir / "manifest.json")
        return report
    candidates_to_fetch = selected[:YOUTUBE_MAX_CANDIDATES] if source == "youtube" else selected
    archived_index = 0
    for candidate in candidates_to_fetch:
        candidate_health_dir = None
        try:
            candidate_health = None
            if source == "youtube":
                candidate_health_dir = tempfile.TemporaryDirectory(prefix="air-health-", dir=run_dir)
                candidate_health = HealthStore(Path(candidate_health_dir.name) / "health.json")
            options = {"x_replies": x_replies} if source == "x" and x_replies is not None else {}
            fetched = fetch_candidate(candidate, health=candidate_health, **options)
            fetched_at = fetched.get("fetched_at") or datetime.now(timezone.utc).isoformat()
            # 通道解析出真实标题时回填 manifest（直接 URL 构建的候选 title 是 ID），
            # 保证 selected_candidates 里存的是可读标题。
            fetched_title = fetched.get("title")
            if fetched_title:
                for entry in report["selected_candidates"]:
                    if entry["url"] == candidate.url:
                        entry["title"] = fetched_title
            if candidate_health_dir:
                candidate_health_dir.cleanup()
                candidate_health_dir = None
            for channel_id in fetched.get("attempts", [fetched["channel"]]):
                counts = report["counters"]["fetch_channel_attempts"]
                counts[channel_id] = counts.get(channel_id, 0) + 1
            provenance = {"text_source": fetched["text_source"]} if fetched.get("text_source") else {}
            # X 源必写完整度诊断（chain_ok / 未补全长文数 / t.co 残留数）：
            # 通道回落镜像链时诊断不存在，这里如实写 False + null，不静默省略。
            if source == "x":
                provenance.update(x_thread_provenance(fetched.get("diagnostics")))
            report["fetches"].append({
                "url": candidate.url, "channel": fetched["channel"],
                "complete": fetched["complete"], "text_chars": fetched["text_len"],
                **provenance,
            })
            content_chars = len(fetched["text"])
            title = fetched.get("title") or candidate.title
            history = lookup_history(
                run_dir=run_dir, text=fetched["text"], title=title, url=candidate.url, query=query,
                model=distill_model, depth=distill_depth, profile=profile, complete=fetched["complete"],
                library=library, topic=topic)
            report["fetches"][-1]["history"] = history
            title_state = {"patched": False}
            # 长文分块蒸馏：超过 60,000 字就切块蒸馏再合并，不再一截了之。
            body, distill_provenance = _distill_document(
                fetched["text"], run_dir=run_dir, run_id=run_id, title=title,
                model=distill_model, depth=distill_depth, profile=profile, history=history,
                on_subprocess=lambda: report["counters"].__setitem__(
                    "ed_subprocesses", report["counters"]["ed_subprocesses"] + 1),
                on_title_patched=lambda value: title_state.__setitem__("patched", value),
            )
            title_patched = title_state["patched"]
            chunk_provenance = {key: distill_provenance[key]
                                for key in DISTILL_PROVENANCE if key in distill_provenance}
            metadata = {
                "run_id": run_id, "query": query or url, "source": source,
                "discovered_channel": discovered_channel, "fetch_channel": fetched["channel"],
                "url": candidate.url, "fetched_at": fetched_at,
                "distill_model": distill_model, "distilled_at": datetime.now(timezone.utc).isoformat(),
                "distill_depth": distill_depth, "history": history,
                "distill_sampled": not history["reused"] and not profile and is_sampled_depth(distill_depth),
                "complete": fetched["complete"], "pipeline_version": PIPELINE_VERSION,
                "content_chars": content_chars,
                "distill_input_chars": distill_provenance["distill_input_chars"],
                "truncated_for_distill": distill_provenance["truncated_for_distill"],
                "title_source": "candidate_title" if title_patched else "ed_generated",
                "title_patched": title_patched,
                "pick_score": candidate.score,
                "pick_reasons": list(candidate.score_reasons or []),
                **provenance,
                **chunk_provenance,
            }
            slug = re.sub(r"[^a-z0-9]+", "-", title.casefold()).strip("-")[:60] or "item"
            archived_index += 1
            path = archive_item(run_dir, f"{archived_index:02d}-{source}-{slug}.md", metadata, body,
                                source_text=fetched["text"])
            report["archived"].append(path.name)
            if source == "youtube":
                break
        except Exception as exc:
            if candidate_health_dir:
                candidate_health_dir.cleanup()
            classified = classify(exc)
            attempts = getattr(exc, "attempts", [])
            for attempt in attempts:
                if not attempt.skipped:
                    counts = report["counters"]["fetch_channel_attempts"]
                    counts[attempt.channel_id] = counts.get(attempt.channel_id, 0) + 1
            failure = {"url": candidate.url, "error_class": classified.error_class.value,
                       "detail": classified.detail,
                       "channel_attempts": [
                           {"channel": attempt.channel_id, "error_class": str(attempt.error_class),
                            "detail": attempt.detail}
                           for attempt in attempts if not attempt.skipped
                       ]}
            report["candidate_failures"].append(failure)
            report["errors"].append({"url": candidate.url, "error_class": classified.error_class.value,
                                     "detail": classified.detail})
    if source == "youtube" and report["archived"]:
        report["errors"] = []
    report["counters"]["http_requests"] = http_request_delta(http_before)
    report["counters"]["http_requests_scope"] = HTTP_REQUEST_SCOPE
    _write_manifest(run_dir, report)
    report["manifest"] = str(run_dir / "manifest.json")
    return report


def _write_manifest(run_dir, report):
    path = Path(run_dir) / "manifest.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def render_pipeline(report):
    return json.dumps(report, ensure_ascii=False, indent=2)