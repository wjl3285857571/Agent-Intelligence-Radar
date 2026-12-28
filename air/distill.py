"""``air distill``：单个目标（链接或本地文件）→ 蒸馏版；``--insights`` 再出洞察版。

两种产物：

* **蒸馏版**（默认）—— ed 的 ``run`` 产出的那份 Markdown，落 ``runs/<run_id>/<名>-蒸馏版.md``；
* **洞察版**（``--insights``）—— 同一次输入再跑一次 ed 的 ``--deep``，落
  ``runs/<run_id>/<名>-洞察版.md``。它是给 AI 用的那版：每条洞察挂着原文依据、
  所在块（位置）与编号，ed 的渲染器负责把这些字段写出来。

本地文件能读哪些格式由 ``everything_distill.ingest`` 决定（epub / pdf / docx / html / txt / md /
srt / vtt / 逐字稿 json）；这里不另造一套读文件的逻辑。
"""

import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from everything_distill.distill.profile import INSTRUCTIONS, load_profile

from .config import resolve_distill_model
from .fetchability import platform_fetchability
from .history import history_note, lookup_history, validate_history_options
from .models import Candidate
from .pipeline import (DISTILL_PROVENANCE, DISTILL_CHUNK_CHARS,
                       DISTILL_CHUNK_THRESHOLD, DISTILL_MAX_CHUNKS,
                       FETCH_ROUTES, PIPELINE_VERSION, PipelineError, _distill_document,
                       _distill_insights, _write_manifest, archive_item,
                       fetch_candidate, is_sampled_depth, split_for_distill, x_thread_provenance)
from .quality import canonicalize_url

# 本地文件路线在产物里的通道名（与注册表通道区分：它没走网络）。
LOCAL_FILE_CHANNEL = "ed_ingest"
# 通用网页阅读：link 不属于任何专门通道时走这条（等同 ``air fetch`` 的
# generic_http）。
WEB_PLATFORM = "web"
X_HOSTS = frozenset({"x.com", "www.x.com", "mobile.x.com",
                     "twitter.com", "www.twitter.com", "mobile.twitter.com",
                     "m.twitter.com"})
DISTILL_VERSION = "1.0"
DISTILL_DEPTHS = ("quick", "standard", "deep")
DEFAULT_DISTILL_DEPTH = "standard"
DISTILL_ARTIFACT_SUFFIX = "-蒸馏版"
INSIGHTS_ARTIFACT_SUFFIX = "-洞察版"

# ``air pipeline`` 的别名提示：一行，写在 stderr，不改变它的行为。
DEPRECATED_PIPELINE_NOTE = (
    "提示：air pipeline 已按产品形态拆成三处 —— "
    "air search <话题>（多平台搜 + 归纳）、air distill <链接|文件>（完整蒸馏）、"
    "air distill --insights（再加洞察版）。本轮仍按旧 pipeline 行为执行。")


def is_url(target):
    return str(target or "").startswith(("http://", "https://"))


def platform_for_url(url):
    """URL → ``fetch_candidate`` 需要的平台名。

    kind 路由沿用 CLI ``fetch`` 的 ``FETCH_ROUTES``（知乎 / V2EX / 小宇宙 /
    微博 / 抖音各有专门通道）。末尾那条 x 路由的 ``matches`` 对所有 URL 都成立，
    这里只让它吃 x.com / twitter.com —— 一篇博客链接不该被塞进 X 镜像链，
    它走通用网页阅读（``web``）。
    """
    for route in FETCH_ROUTES:
        if route["kind"] == "x":
            break
        if route["matches"](url):
            return route["kind"]
    return "x" if (urlsplit(url).hostname or "").lower() in X_HOSTS else WEB_PLATFORM


def slug_for(title, *, fallback="item", limit=60):
    """标题 → 文件名片段：保留中英文与数字，其余折成 ``-``。"""
    slug = re.sub(r"[\s/\\:*?\"<>|]+", "-", str(title or "").strip())
    slug = slug.strip("-. ")
    return slug[:limit].rstrip("-. ") or fallback


def load_target(target, *, x_replies=None):
    """把目标变成 ``{text, title, url, channel, complete, fetched_at}``。

    URL 走现有的抓取面（``fetch_candidate`` + 注册表通道链）；本地文件走
    ``everything_distill.ingest.base.load``，格式支持面由 everything_distill 决定，这里不重复实现。
    """
    if not str(target or "").strip():
        raise ValueError("target is required")
    if is_url(target):
        platform = platform_for_url(target)
        candidate = Candidate(
            platform, target.rsplit("/", 1)[-1], target, canonicalize_url(target),
            "", None, None, platform_fetchability(platform), "direct",
            datetime.now(timezone.utc).isoformat(), "", needs_browser=False)
        options = {"x_replies": x_replies} if platform == "x" and x_replies is not None else {}
        fetched = fetch_candidate(candidate, **options)
        loaded = {"kind": "url", "url": target,
                  "title": fetched.get("title") or candidate.title,
                  "text": fetched["text"], "channel": fetched["channel"],
                  "complete": bool(fetched.get("complete", True)),
                  "fetched_at": fetched.get("fetched_at")
                  or datetime.now(timezone.utc).isoformat()}
        if fetched.get("text_source"):
            loaded["text_source"] = fetched["text_source"]
        if platform == "x":
            loaded["x_provenance"] = x_thread_provenance(fetched.get("diagnostics"))
        return loaded
    path = Path(str(target)).expanduser()
    if not path.is_file():
        raise ValueError(f"file not found: {target}")
    from everything_distill.ingest.base import load as ingest_load

    try:
        document = ingest_load(str(path))
    except Exception as exc:  # ed 的读文件错误（格式不支持 / 扫描件 PDF）原样上抛
        raise PipelineError(f"cannot read {target}: {exc}", "INPUT_ERROR") from exc
    text = document.text or ""
    if not text.strip():
        raise PipelineError(f"no_content: {target} 读出来是空的", "EMPTY_RESULT")
    # ed 对没有内嵌标题的格式用文件名当标题（含扩展名）；产物名叫
    # 「书名.md-蒸馏版.md」没有意义，这里去掉扩展名。
    title = document.source.title or path.stem
    if title == path.name:
        title = path.stem
    return {"kind": "file", "url": str(path), "title": title,
            "text": text, "channel": LOCAL_FILE_CHANNEL, "complete": True,
            "fetched_at": datetime.now(timezone.utc).isoformat()}


def run_distill(target, *, insights=False, model=None, depth=DEFAULT_DISTILL_DEPTH,
                output_dir=None, run_id=None, x_replies=None, profile=None, library=None, topic=None):
    """蒸馏单个目标；``insights=True`` 时额外出洞察版。

    深度决定两件事（写进 README，不靠猜）：``quick`` 走 ed 的 ``--fast``（长文
    按章采样，快）；``standard`` / ``deep`` 走完整通读 + 逐章讲述（慢但完整）。
    """
    validate_history_options(library, topic)
    profile = load_profile(profile)
    if depth not in DISTILL_DEPTHS:
        raise ValueError(f"unsupported depth: {depth} (expected one of {', '.join(DISTILL_DEPTHS)})")
    if model is None:
        model = resolve_distill_model()
    fast = depth == "quick" and not profile
    run_id = run_id or datetime.now().strftime("distill-%Y%m%d-%H%M%S-%f")
    run_dir = Path(output_dir or Path("runs") / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    source = load_target(target, x_replies=x_replies)
    title = source["title"] or "untitled"
    slug = slug_for(title)
    history = lookup_history(
        run_dir=run_dir, text=source["text"], title=title, url=source["url"], complete=source["complete"],
        model=model, depth=depth, profile=profile, library=library, topic=topic)
    counters = {"ed_subprocesses": 0}

    def count_subprocess():
        counters["ed_subprocesses"] += 1

    title_state = {"patched": False}
    # 不开 fast 时整篇交给 ed（它自己按 --max-chars 分批、按章讲述）；只有 fast
    # 路径才由 AIR 切块 —— 那时 ed 的 brief 只采样首尾，切块是为了少丢内容。
    # 分型按块读完整正文，各块有自己的证据和分数。
    chunk_threshold = DISTILL_CHUNK_THRESHOLD if fast or profile else len(source["text"]) + 1
    body, provenance = _distill_document(
        source["text"], run_dir=run_dir, run_id=run_id, title=title, model=model,
        depth=depth, chunk_threshold=chunk_threshold, fast=fast, profile=profile, history=history,
        on_subprocess=count_subprocess,
        on_title_patched=lambda value: title_state.__setitem__("patched", value))
    chunk_provenance = {key: provenance[key]
                        for key in DISTILL_PROVENANCE if key in provenance}
    metadata = {
        "run_id": run_id, "query": target, "source": "distill",
        "discovered_channel": "direct", "fetch_channel": source["channel"],
        "url": source["url"], "fetched_at": source["fetched_at"],
        "distill_model": model,
        "distilled_at": datetime.now(timezone.utc).isoformat(),
        "distill_depth": depth, "distill_sampled": not history["reused"] and fast and is_sampled_depth(depth),
        "history": history,
        "complete": source["complete"], "pipeline_version": PIPELINE_VERSION,
        "content_chars": len(source["text"]),
        "distill_input_chars": provenance["distill_input_chars"],
        "truncated_for_distill": provenance["truncated_for_distill"],
        "title_source": "target_title" if title_state["patched"] else "ed_generated",
        "title_patched": title_state["patched"],
        **({"text_source": source["text_source"]} if source.get("text_source") else {}),
        **source.get("x_provenance", {}),
        **chunk_provenance,
    }
    distilled_path = archive_item(run_dir, f"{slug}{DISTILL_ARTIFACT_SUFFIX}.md",
                                  metadata, body, source_text=source["text"])
    report = {
        "run_id": run_id, "target": target, "kind": source["kind"],
        "title": title, "model": model, "depth": depth, "fast": fast,
        "distill_version": DISTILL_VERSION, "fetch_channel": source["channel"],
        "artifacts": {"distill": str(distilled_path)},
        "provenance": metadata, "counters": counters,
    }
    if insights:
        insights_text = _distill_insights(
            source["text"], run_dir=run_dir, run_id=run_id, title=title,
            model=model, depth=depth, fast=fast,
            on_subprocess=count_subprocess)
        insights_path = run_dir / f"{slug}{INSIGHTS_ARTIFACT_SUFFIX}.md"
        insights_path.write_text(insights_text, encoding="utf-8")
        report["artifacts"]["insights"] = str(insights_path)
    _write_manifest(run_dir, report)
    report["manifest"] = str(run_dir / "manifest.json")
    return report


def _template_paths(*, insights=False, depth=DEFAULT_DISTILL_DEPTH):
    """定位内置提示词模板路径，供宿主 agent 直接读取并按模板成文。"""
    from everything_distill.distill.narrate import TEMPLATE_DIR

    root = Path(TEMPLATE_DIR)
    names = ["brief_system.md"] if depth == "quick" else ["brief_system.md", "narrate_system.md"]
    if insights:
        names.extend(["stage1_system.md", "stage1_paper.md"])
    return {name: str(root / name) for name in names if (root / name).is_file()}


def prepare_distill(target, *, insights=False, depth=DEFAULT_DISTILL_DEPTH,
                    output_dir=None, run_id=None, x_replies=None, profile=None, library=None, topic=None):
    """宿主模式（零配置）：只做取料、分块、定位模板并落盘 manifest，不调外部模型。

    全程不读 AIR_DISTILL_MODEL / OPENAI_API_KEY，也不抛 NEED_CONFIG；
    成文由宿主 agent 当前对话的模型完成，并写入 ``expected_outputs`` 指定的归档路径。
    """
    validate_history_options(library, topic)
    profile = load_profile(profile)
    if depth not in DISTILL_DEPTHS:
        raise ValueError(f"unsupported depth: {depth} (expected one of {', '.join(DISTILL_DEPTHS)})")
    run_id = run_id or datetime.now().strftime("distill-%Y%m%d-%H%M%S-%f")
    run_dir = Path(output_dir or Path("runs") / run_id).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    source = load_target(target, x_replies=x_replies)
    title = source["title"] or "untitled"
    slug = slug_for(title)
    history = lookup_history(
        run_dir=run_dir, text=source["text"], title=title, url=source["url"], complete=source["complete"],
        model="host", depth=depth, profile=profile, library=library, topic=topic)
    source_path = run_dir / "source.md"
    source_path.write_text(source["text"], encoding="utf-8")

    chunks, dropped = split_for_distill(
        source["text"], chunk_chars=DISTILL_CHUNK_CHARS, max_chunks=DISTILL_MAX_CHUNKS)
    if not chunks:
        raise PipelineError("no_content", "EMPTY_RESULT")
    chunks_dir = run_dir / "chunks"
    chunks_dir.mkdir(parents=True, exist_ok=True)
    chunk_files = []
    for idx, chunk in enumerate(chunks, 1):
        chunk_path = chunks_dir / f"chunk_{idx:02d}.md"
        chunk_path.write_text(chunk, encoding="utf-8")
        chunk_files.append(str(chunk_path))

    expected_outputs = {"distill": str(run_dir / f"{slug}{DISTILL_ARTIFACT_SUFFIX}.md")}
    if insights:
        expected_outputs["insights"] = str(run_dir / f"{slug}{INSIGHTS_ARTIFACT_SUFFIX}.md")

    provenance = {
        "run_id": run_id,
        "query": target,
        "source": "distill",
        "mode": "host_prepare",
        "discovered_channel": "direct",
        "fetch_channel": source["channel"],
        "url": source["url"],
        "fetched_at": source["fetched_at"],
        "distill_model": "host",
        "history": history,
        "distill_depth": depth,
        "complete": source["complete"],
        "pipeline_version": PIPELINE_VERSION,
        **({"text_source": source["text_source"]} if source.get("text_source") else {}),
        **source.get("x_provenance", {}),
        "content_chars": len(source["text"]),
        "distill_input_chars": sum(len(c) for c in chunks),
        "truncated_for_distill": bool(dropped),
        "distill_chunks": len(chunks),
        "distill_chunk_chars": [len(c) for c in chunks],
    }
    report = {
        "mode": "host_prepare",
        "run_id": run_id,
        "target": target,
        "kind": source["kind"],
        "title": title,
        "depth": depth,
        "insights": bool(insights),
        "distill_version": DISTILL_VERSION,
        "fetch_channel": source["channel"],
        "source_file": str(source_path),
        "history_note": history_note(history),
        "chunks": chunk_files,
        "templates": _template_paths(insights=insights, depth=depth),
        "expected_outputs": expected_outputs,
        "provenance": provenance,
    }
    if profile:
        rules = run_dir / "profile.md"
        rules.write_text(profile.markdown, encoding="utf-8")
        report["templates"] = {k: v for k, v in report["templates"].items() if k.startswith("stage1")}
        report["templates"]["profile.md"] = str(rules)
        report["profile_instructions"] = INSTRUCTIONS
        provenance["profile"] = profile.name
    _write_manifest(run_dir, report)
    report["manifest"] = str(run_dir / "manifest.json")
    return report


def render_prepare(report):
    """宿主模式终端输出：交给宿主 agent 的取料、分块、模板与目标归档路径。"""
    prov = report["provenance"]
    lines = [
        f"取料与分块完成（宿主模式，未调用外部模型）：{report['title']}",
        f"  目标：{report['target']}（{report['kind']}，通道 {report['fetch_channel']}）",
        f"  正文：{prov['content_chars']:,} 字 ｜ 分块：{prov['distill_chunks']} 块"
        + ("（已截断）" if prov["truncated_for_distill"] else ""),
        f"  原文：{report['source_file']}",
        f"  分块：{', '.join(report['chunks'])}",
        f"  模板：{', '.join(report['templates'].values())}",
        f"  待写入蒸馏版：{report['expected_outputs']['distill']}",
    ]
    if report.get("history_note"):
        lines.append(report["history_note"])
    if report.get("profile_instructions"):
        lines.append(report["profile_instructions"])
    if report["expected_outputs"].get("insights"):
        lines.append(f"  待写入洞察版：{report['expected_outputs']['insights']}")
    lines.append(f"  记录：{report['manifest']}")
    return "\n".join(lines)


def render_distill(report):
    """终端输出：产物路径 + 一句产物说明。"""
    lines = [f"蒸馏完成：{report['title']}",
             f"  目标：{report['target']}（{report['kind']}，通道 {report['fetch_channel']}）",
             f"  模型：{report['model']} ｜ 深度：{report['depth']}"
             + ("（沿用往期）" if report["provenance"].get("history", {}).get("reused") else
                "（fast 采样）" if report["fast"] else "（完整通读）"),
             f"  蒸馏版：{report['artifacts']['distill']}"]
    if report["artifacts"].get("insights"):
        lines.append(f"  洞察版：{report['artifacts']['insights']}")
    provenance = report["provenance"]
    if provenance.get("history", {}).get("reused"):
        lines.append("  已复用同一原文的往期蒸馏版。")
    elif provenance.get("profile"):
        lines.append(f"  分型 {provenance['profile']} · 各块材料覆盖分 {provenance['profile_scores']}")
    lines.append(f"  正文 {provenance['content_chars']:,} 字 ｜ 蒸馏输入 "
                 f"{provenance['distill_input_chars']:,} 字"
                 + ("（已截断）" if provenance["truncated_for_distill"] else ""))
    lines.append(f"  记录：{report['manifest']}")
    return "\n".join(lines)
