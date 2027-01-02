"""AIR command line entry point."""

import argparse
import json
import sys
from dataclasses import asdict

import yaml

from .doctor import doctor, render
from .errors import classify
from .health import HealthStore
from .discover.rss import discover_rss
from .discover.watermarks import WatermarkStore
from .discover.youtube import discover_youtube
from .discover.bilibili import BilibiliError, search_bilibili
from .discover.account_search import discover_account_search, platforms as login_gated_platforms
from .discover.arxiv import search_arxiv
from .discover.bluesky import search_bluesky
from .discover.facebook import search_facebook
from .discover.github import search_github_issues
from .discover.hackernews import search_hackernews
from .discover.news import NEWS_SOURCES, search_news
from .discover.semanticscholar import search_semantic_scholar
from .discover.x_timeline import discover_x_timeline
from .discover.x_topic import discover_x_topic
from .fetch.boss import search_boss
from .fetch.douban import search_douban
from .fetch.liepin import search_liepin
from .fetch.xianyu import search_xianyu
from .fetch.maimai import search_maimai
from .fetch.linkedin import search_linkedin_jobs
from .fetch.x_post import fetch_x_mirror
from .registry import AllChannelsFailed, run_chain
from .pipeline import FETCH_ROUTES, render_pipeline, run_pipeline, run_x_chain
from .search import render_search, run_search
from .distill import (DEPRECATED_PIPELINE_NOTE, prepare_distill, render_distill,
                      render_prepare, run_distill)
from .cred import add_parser as add_cred_parser, run_cred
from .redact import redact_text, safe_error


def build_parser():
    """Build the CLI parser.

    ``pipeline --model`` has **no** built-in default: the model comes from
    ``AIR_DISTILL_MODEL`` or the outside-the-repo config file, and resolving it
    happens when the run actually distils (so a missing model surfaces as a
    ``NEED_CONFIG`` error with instructions, not as a guessed default).
    """
    parser = argparse.ArgumentParser(prog="python -m air")
    parser.add_argument("--verbose", action="store_true")
    subparsers = parser.add_subparsers(dest="command", required=True)
    doctor_parser = subparsers.add_parser("doctor")
    doctor_parser.add_argument("--json", action="store_true")
    doctor_parser.add_argument("--action")
    doctor_parser.add_argument("--fragile", action="store_true",
                               help="单独巡检 X 的 syndication 和 fxtwitter，任一不可用则非零退出")
    doctor_parser.add_argument("--channel")
    doctor_parser.add_argument("--timeout", type=float, default=10)
    doctor_parser.add_argument(
        "--probe-credentials", action="store_true",
        help="send the stored credential to its upstream probe (default: send nothing)")

    add_cred_parser(subparsers)
    fetch_parser = subparsers.add_parser("fetch")
    fetch_parser.add_argument("url")
    fetch_parser.add_argument("--json", action="store_true")
    fetch_parser.add_argument("--timeout", type=float, default=None)
    fetch_parser.add_argument("--limit", type=int, help="公开 Telegram 频道最近文字消息数（1..20，默认 10）")
    fetch_parser.add_argument(
        "--max-pages", type=int, default=None,
        help="requested page count for list-style fetches (default 1); "
             "xiaoyuzhou refuses >1 with INPUT_ERROR: pagination_unsupported")
    search_parser = subparsers.add_parser(
        "search", help="多平台搜话题 → 对整批结果做归纳 → 出清单（不抓正文、不逐条蒸馏）")
    search_parser.add_argument("query")
    search_parser.add_argument(
        "--sources", default="all",
        help="平台列表：all（默认）或逗号分隔的平台名（youtube,bilibili,x,rss,…）")
    search_parser.add_argument("--top", type=int, default=10,
                               help="终端与落盘展示多少条（同时是每个平台要多少条候选，默认 10）")
    search_parser.add_argument(
        "--no-summary", action="store_true", dest="no_summary",
        help="跳过归纳，只出清单（不调模型）")
    search_parser.add_argument("--output-dir")
    search_parser.add_argument("--run-id")
    search_parser.add_argument("--json", action="store_true")
    distill_parser = subparsers.add_parser(
        "distill", help="单个目标（链接 / 本地文件）→ 蒸馏版；--insights 再出洞察版")
    distill_parser.add_argument("target", help="链接或本地文件（书 / 论文 / txt / pdf …）")
    distill_parser.add_argument(
        "--insights", action="store_true",
        help="额外出洞察版（<名>-洞察版.md，每条洞察挂原文依据/位置/编号）")
    distill_parser.add_argument(
        "--model", default=None,
        help="蒸馏模型；不传则用 AIR_DISTILL_MODEL 或 $AIR_CONFIG 的 [distill].model"
             "（没有内置默认值，缺配置会报 NEED_CONFIG）")
    distill_parser.add_argument("--depth", choices=("quick", "standard", "deep"),
                                default="standard",
                                help="蒸馏深度：quick 走 ed 的 fast 采样（快）；"
                                     "standard/deep 完整通读 + 逐章讲述（默认 standard）")
    distill_parser.add_argument(
        "--prepare", action="store_true",
        help="宿主模式（零配置）：只做取料、分块、定位模板与落盘 manifest，不调外部模型，成文交回宿主 agent")
    distill_parser.add_argument("--output-dir")
    distill_parser.add_argument("--run-id")
    distill_parser.add_argument("--json", action="store_true")
    login_parser = subparsers.add_parser(
        "login", help="首次引导：给 AIR 一个专属浏览器 profile，或接管已登录的浏览器")
    login_parser.add_argument(
        "target",
        help="平台名（zhihu / weibo / x / douyin / xiaohongshu / bilibili / reddit / xueqiu / github"
             " / xianyu / maimai）"
             "或登录页 URL")
    login_parser.add_argument("--mode", choices=("playwright", "cdp", "import"),
                              help="非交互环境必给：直接选模式，跳过 1/2/3 询问")
    login_parser.add_argument("--profile", help="覆盖 AIR 专属浏览器 profile 目录")
    login_parser.add_argument("--cdp-url", help="覆盖 CDP 调试端口地址")
    pipeline_parser = subparsers.add_parser("pipeline")
    pipeline_parser.add_argument("--source", choices=("youtube", "rss", "bilibili", "x",
                                                      "xiaoyuzhou", "telegram", "zhihu", "douyin", "xiaohongshu",
                                                      "github", "weibo", "linkedin",
                                                      "facebook", "boss",
                                                      "hackernews", *NEWS_SOURCES, "arxiv", "semanticscholar", "bluesky",
                                                      "douban", "liepin", "xianyu", "maimai",
                                                      "all"), required=True)
    pipeline_parser.add_argument("--query")
    pipeline_parser.add_argument("--url")
    pipeline_parser.add_argument("--top", type=int, default=None,
                                 help="每源候选数，自动挑选时为最终抓取数上限")
    pipeline_parser.add_argument("--days", type=int,
                                 help="检索近 N 天并写出 report.md，缺日期线索单列，默认只发现")
    pipeline_parser.add_argument(
        "--auto-pick", action="store_true",
        help="多源合并打分后自动挑 top N（默认 3）接力抓全文，失败自动顺延")
    pipeline_parser.add_argument(
        "--pick-strategy", choices=("diversity", "score"), default="diversity",
        help="自动挑帖策略：diversity（默认，每平台至多 --max-per-platform 条）或 score（纯分数）")
    pipeline_parser.add_argument(
        "--max-per-platform", type=int, default=2,
        help="diversity 策略下每个平台至多挑几条（默认 2）")
    pipeline_parser.add_argument(
        "--max-attempts", type=int, default=None,
        help="自动挑帖最大抓全文尝试次数上限（默认 max(top*3, 8)）")
    pipeline_parser.add_argument(
        "--sources", default=None,
        help="配合 --source all 限定发现源，逗号分隔，纯发现与自动挑选均有效")
    pipeline_parser.add_argument(
        "--distill", action="store_true",
        help="配合 --auto-pick 对抓到的全文做蒸馏归档（默认只抓全文并写 manifest）")
    pipeline_parser.add_argument("--output-dir")
    pipeline_parser.add_argument("--run-id")
    pipeline_parser.add_argument(
        "--model", default=None,
        help="蒸馏模型；不传则用 AIR_DISTILL_MODEL 或 $AIR_CONFIG 的 [distill].model"
             "（没有内置默认值，缺配置会报 NEED_CONFIG）")
    pipeline_parser.add_argument("--json", action="store_true")
    for command in (distill_parser, pipeline_parser):
        command.add_argument("--library", help="已有 AIR 蒸馏库目录，默认在 runs 内检索往期")
        command.add_argument("--topic", help="归档比对话题，默认取检索词或文档标题")
        command.add_argument("--profile", help="分型 news / tech / finance / creator 或可信本地 .md 文件")
    for command in (fetch_parser, distill_parser, pipeline_parser):
        command.add_argument("--x-replies", action=argparse.BooleanOptionalAction,
                             help="是否收录 X 公开页可见的他人回复（默认开启，不影响作者串和引用）")
    discover_parser = subparsers.add_parser("discover")
    discover_subparsers = discover_parser.add_subparsers(dest="platform", required=True)
    for platform in ("youtube", "rss", "bilibili", "x", "linkedin", "facebook", "boss",
                     "hackernews", *NEWS_SOURCES, "arxiv", "semanticscholar", "bluesky",
                     "douban", "liepin", "xianyu", "maimai", "kuaishou",
                     "kuaishou-hot", "tieba", "github-issues", *login_gated_platforms()):
        command_parser = discover_subparsers.add_parser(platform)
        command_parser.add_argument("--query")
        command_parser.add_argument("--feed")
        command_parser.add_argument("--source")
        command_parser.add_argument("--limit", type=int, default=5)
        if platform == "x":
            # X 话题搜索的翻页上限（1..3）：页数越大越深，但每页都是一次
            # 页面自发的请求，仍串行、不轮询。
            command_parser.add_argument("--max-pages", type=int, default=None)
        command_parser.add_argument("--watch", action="store_true")
        if platform == "youtube":
            command_parser.add_argument("--with-dates", action="store_true")
        command_parser.add_argument("--json", action="store_true")
    research_parser = subparsers.add_parser(
        "research", help="一句话多源调研：拆题 → 首搜 → 补搜 → 深读与评论 → 证据校验与中文简报")
    research_parser.add_argument("query", nargs="?", help="自然语言研究问题（--resume / --validate 时可省略）")
    research_parser.add_argument("--sources", default=None,
                                 help="来源，逗号分隔：github,x,reddit（缺省从问题里识别或三者全用）")
    research_parser.add_argument("--days", type=int, default=None, help="时间窗天数（缺省从问题里识别，默认 7）")
    research_parser.add_argument("--depth", choices=("quick", "standard", "deep"), default=None,
                                 help="调研深度（默认 standard；deep 含首搜+补搜与每平台最多 5 篇深读）")
    research_parser.add_argument("--output-dir", help="独立运行目录（缺省 runs/<run_id>）")
    research_parser.add_argument("--run-id")
    research_parser.add_argument("--json", action="store_true", help="stdout 输出可直接解析的 JSON；进度走 stderr")
    research_parser.add_argument("--resume", metavar="RUN_DIR", help="从已有运行目录续跑或校验并成稿")
    research_parser.add_argument("--synthesis", metavar="FILE", help="宿主完成语义归类后的 synthesis.json")
    research_parser.add_argument("--claim-review", metavar="FILE",
                                 help="独立复核者按 claim_review_request.json 写出的 claim_review.json；只有 direct_support 计票")
    research_parser.add_argument("--validate", metavar="RUN_DIR", help="校验已有 synthesis.json / claim_review.json 并重新渲染简报")
    research_parser.add_argument("--max-requests", type=int, default=None, help="覆盖本轮受控请求上限（只能收紧）")
    research_parser.add_argument("--deadline-s", type=float, default=None, help="覆盖本轮超时上限（秒，只能收紧）")
    research_parser.add_argument("--expand", metavar="RUN_DIR",
                                 help="按需展开一条来源：输出该 evidence_id 的完整原文，配合 --quote 给出更宽的上下文")
    research_parser.add_argument("--evidence", metavar="EVIDENCE_ID", help="--expand 要展开的证据 ID")
    research_parser.add_argument("--quote", default=None, help="--expand 时要放大上下文的目标短引")
    research_parser.add_argument("--radius", type=int, default=None,
                                 help="--expand 的上下文半径（字符）；缺省返回命中片段全文")
    research_parser.add_argument("--usage", metavar="RUN_DIR",
                                 help="查看某次运行的宿主输入体量、检索请求与可观测用量")
    research_parser.add_argument("--answer", metavar="RUN_DIR",
                                 help="输出某次运行已校验的自然语言答复（answer.md）")
    research_parser.add_argument("--background", action="append", default=None,
                                 help="仅本地理解的背景上下文；永不进入外部检索。可重复传入")
    research_parser.add_argument("--search-terms", action="append", default=None,
                                 help="显式授权外发的公开检索词；逗号分隔或重复传入（仅接受短词，不接受“检索词：”等标记）")
    research_parser.add_argument("--language", default=None, help="输出/来源语言偏好（用户明说要优先）")
    research_parser.add_argument("--exclude", action="append", default=None,
                                 help="要排除的来源或关键词，可重复或逗号分隔")
    research_parser.add_argument("--plan-only", action="store_true",
                                 help="只拆题并输出可检查的初始计划与 intent，不发起检索")
    research_parser.add_argument("--replan", metavar="RUN_DIR",
                                 help="修订已有运行目录的拆题/上下文并保留修订记录")
    research_parser.add_argument("--history", metavar="PREV_RUN_DIR",
                                 help="项目追问“上次那几个更新了什么”时的历史运行目录（只读核对，无可靠基线会标明不足）")
    research_parser.add_argument("--env-probe", action="store_true",
                                 help="离线探测本机/Muse 环境、依赖、个人桥与各平台搜索/正文/评论/字幕能力（不联网、不打印密钥）")
    return parser


def main():
    args = build_parser().parse_args()
    # 搜索与蒸馏：三形态里的前两个。``pipeline`` 留着当别名（见下面的分支）。
    if args.command == "search":
        try:
            sources = (None if args.sources in (None, "", "all")
                       else [item.strip() for item in args.sources.split(",") if item.strip()])
            report = run_search(args.query, sources=sources, top=args.top,
                                with_summary=not args.no_summary,
                                output_dir=args.output_dir, run_id=args.run_id)
            print(redact_text(json.dumps(report, ensure_ascii=False, indent=2))
                  if args.json else render_search(report))
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "distill":
        try:
            if args.prepare:
                report = prepare_distill(args.target, insights=args.insights,
                                         depth=args.depth, output_dir=args.output_dir,
                                         run_id=args.run_id, x_replies=args.x_replies, profile=args.profile,
                                         library=args.library, topic=args.topic)
                print(redact_text(json.dumps(report, ensure_ascii=False, indent=2))
                      if args.json else render_prepare(report))
            else:
                report = run_distill(args.target, insights=args.insights, model=args.model,
                                     depth=args.depth, output_dir=args.output_dir,
                                     run_id=args.run_id, x_replies=args.x_replies, profile=args.profile,
                                     library=args.library, topic=args.topic)
                print(redact_text(json.dumps(report, ensure_ascii=False, indent=2))
                      if args.json else render_distill(report))
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "login":
        try:
            from .browser.login import run_platform_login
            print(run_platform_login(args))
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "cred":
        try:
            print(run_cred(args))
        except Exception as exc:
            print(safe_error(exc, platform="credential"), file=sys.stderr)
            raise SystemExit(1) from None
    elif args.command == "doctor":
        try:
            if args.fragile:
                if args.action or args.channel or args.probe_credentials:
                    raise ValueError("--fragile runs only the anonymous X checks")
                rows = [doctor(action="fetch_x_post", channel=cid, timeout=args.timeout)[0]
                        for cid in ("x_thread", "x_fxtwitter")]
                print(render(rows, args.json))
                if any(row["status"] != "ok" for row in rows):
                    raise SystemExit(1)
                return
            print(render(doctor(action=args.action, timeout=args.timeout,
                                channel=args.channel, health=HealthStore(),
                                probe_credentials=args.probe_credentials), args.json))
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "pipeline":
        # 旧入口保留为别名：``pipeline`` = 「发现 → 抓取 → 蒸馏」，语义没变。
        # 新产品形态把它拆成 search（只搜 + 归纳）与 distill（单目标蒸馏），
        # 这里打一行提示，但**不转发**——它支持的 --source/--query 发现轮
        # distill 没有对应形态，硬转发会悄悄改变行为。
        print(DEPRECATED_PIPELINE_NOTE, file=sys.stderr)
        try:
            pick_sources = (
                [s.strip() for s in args.sources.split(",") if s.strip()]
                if args.sources else None
            )
            picking = args.auto_pick or (args.days is not None and args.distill)
            default_top = 3 if picking else (5 if args.days is not None else 1)
            effective_top = args.top if args.top is not None else default_top
            report = run_pipeline(source=args.source, query=args.query, url=args.url,
                                  top=effective_top, days=args.days, output_dir=args.output_dir, run_id=args.run_id,
                                  distill_model=args.model,
                                  auto_pick=args.auto_pick,
                                  pick_strategy=args.pick_strategy,
                                  max_per_platform=args.max_per_platform,
                                  max_attempts=args.max_attempts,
                                  sources=pick_sources,
                                  distill=args.distill, x_replies=args.x_replies, profile=args.profile,
                                  library=args.library, topic=args.topic)
            print(redact_text(render_pipeline(report)) if args.json else
                  f"run_id={report['run_id']} selected={report['selected']} archived={len(report['archived'])} errors={len(report['errors'])}")
            if not args.json and report.get("report_path"):
                print(redact_text(report["report_path"]))
            if report["errors"]:
                raise SystemExit(1)
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "fetch":
        try:
            route = next(route for route in FETCH_ROUTES if route["matches"](args.url))
            # 传入本模块的 mirror 引用：历史测试通过 patch air.__main__.fetch_x_mirror
            # 强制 mirror 通道失败来驱动浏览器回退，注入保持该契约不变。
            # ``--max-pages`` 只对声明了该参数的通道有意义（当前只有小宇宙），
            # 其它路由的 builder 不接受这个键，所以按 kind 传。
            extra = ({"max_pages": args.max_pages}
                     if route["kind"] == "xiaoyuzhou" and args.max_pages is not None else {})
            if args.limit is not None:
                if route["kind"] != "telegram":
                    raise ValueError("--limit is only supported for Telegram channel previews")
                extra["limit"] = args.limit
            if route["kind"] == "x":
                extra["x_replies"] = args.x_replies
            channels = route["callables"](args.url, args.timeout, fetch_x_mirror, **extra)
            outcome = (run_x_chain(args.url, channels) if route["kind"] == "x"
                       else run_chain(route["action"], channels))
            if route["raw_value"]:
                print(json.dumps(outcome.value, ensure_ascii=False,
                                 indent=2 if args.json else None))
                return
            result = outcome.value
            if isinstance(result, str):
                result = {"url": args.url, "final_url": args.url, "text": result,
                          "complete": True, "channel": outcome.used_channel,
                          "fetched_at": "", "meta": {}}
            elif hasattr(result, "text"):
                result = {"url": result.url, "final_url": result.final_url,
                          "text": result.text, "complete": result.complete,
                          "channel": result.channel, "fetched_at": result.fetched_at,
                          "meta": result.meta}
            if not result["complete"]:
                raise RuntimeError("UPSTREAM_BROKEN: truncated_text")
            if args.json:
                print(json.dumps(result, ensure_ascii=False))
            else:
                if route["kind"] == "x" and result.get("diagnostics", {}).get("warnings"):
                    print("X 通道降级 " + ", ".join(result["diagnostics"]["warnings"]), file=sys.stderr)
                print(result["text"])
        except Exception as exc:
            error_class = getattr(exc, "error_class", None)
            if error_class is None and isinstance(exc, AllChannelsFailed):
                error_class = getattr(exc, "error_class", "UPSTREAM_BROKEN")
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "research":
        try:
            if args.env_probe:
                from .research.environment import probe_environment, render_environment
                report = probe_environment()
                print(redact_text(render_environment(report, as_json=args.json)))
                return
            if args.expand:
                if not args.evidence:
                    raise ValueError("--expand 需要同时给出 --evidence <EVIDENCE_ID>")
                from .research.runner import expand
                payload = expand(args.expand, args.evidence, quote=args.quote, radius=args.radius)
                print(redact_text(json.dumps(payload, ensure_ascii=False, indent=2)))
                return
            if args.usage:
                from .research.runner import usage
                payload = usage(args.usage)
                print(redact_text(json.dumps(payload, ensure_ascii=False, indent=2)))
                return
            if args.answer:
                from .research.runner import answer
                payload = answer(args.answer)
                if args.json:
                    print(redact_text(json.dumps(payload, ensure_ascii=False, indent=2)))
                else:
                    print(redact_text(payload["answer"]))
                return
            from .research import run_research
            sources = (None if args.sources in (None, "", "all")
                       else [item.strip() for item in args.sources.split(",") if item.strip()])
            overrides = {}
            if args.max_requests is not None:
                overrides["max_total_requests"] = args.max_requests
            if args.deadline_s is not None:
                overrides["deadline_seconds"] = args.deadline_s
            exclusions = []
            for item in args.exclude or []:
                exclusions.extend(part.strip() for part in str(item).split(",") if part.strip())
            background = ("\n".join(args.background) if args.background else None)
            report = run_research(args.query, sources=sources, days=args.days, depth=args.depth,
                                  output_dir=args.output_dir, run_id=args.run_id,
                                  resume=args.resume, synthesis_path=args.synthesis,
                                  claim_review_path=args.claim_review,
                                  validate=args.validate, limits=overrides or None,
                                  background=background, search_terms=args.search_terms,
                                  language=args.language,
                                  exclusions=exclusions or None, plan_only=args.plan_only,
                                  replan=args.replan, history_dir=args.history)
            if args.json:
                print(redact_text(json.dumps(report, ensure_ascii=False, indent=2)))
            else:
                print(f"status={report.get('status')} run_id={report.get('run_id')}")
                if report.get("run_dir"):
                    print(f"run_dir={report['run_dir']}")
                if report.get("report_path"):
                    print(f"report_path={report['report_path']}")
                if report.get("next_step"):
                    print(f"next_step={report['next_step']}")
            if report.get("status") == "failed":
                raise SystemExit(1)
        except SystemExit:
            raise
        except Exception as exc:
            print(safe_error(exc), file=sys.stderr)
            raise SystemExit(1) from exc
    elif args.command == "discover":
        try:
            source = None
            if args.source:
                config = yaml.safe_load(__import__("pathlib").Path(__file__).with_name("subscriptions.yaml").read_text(encoding="utf-8"))
                source = next((item for item in config["sources"] if item["id"] == args.source and item.get("enabled")), None)
                if source is None or source["platform"] != args.platform:
                    raise ValueError(f"unknown or disabled {args.platform} source: {args.source}")
            query = source.get("query") if source else args.query
            feed = source.get("feed_url") if source else args.feed
            watermarks = WatermarkStore()
            if args.platform == "youtube":
                warnings = []
                candidates, dropped, channel = discover_youtube(
                    query, args.limit, watch=args.watch, source_id=args.source, watermark_store=watermarks,
                    with_dates=args.with_dates, warnings=warnings)
            elif args.platform == "bilibili":
                warnings = []
                candidates, dropped, channel = search_bilibili(query, args.limit)
            elif args.platform == "x":
                warnings = []
                diagnostics = {}
                if source is not None:
                    # 订阅源语义：账号时间线（search_x_timeline），原样保留。
                    source_id = args.source or (f"x:{query}" if args.watch else None)
                    candidates, dropped, channel = discover_x_timeline(
                        query, args.limit, watch=args.watch, source_id=source_id,
                        watermark_store=watermarks)
                else:
                    # 关键词语义：话题搜索（search_x_topic）。手上有 handle
                    # 想看账号时间线的走订阅源（--source），这里只管话题。
                    source_id = f"x:{query}" if args.watch else None
                    candidates, dropped, channel = discover_x_topic(
                        query, args.limit, watch=args.watch, source_id=source_id,
                        watermark_store=watermarks, max_pages=args.max_pages,
                        diagnostics=diagnostics)
            elif args.platform == "linkedin":
                warnings = []
                candidates, dropped, channel = search_linkedin_jobs(query, args.limit)
            elif args.platform == "facebook":
                warnings = []
                candidates, dropped, channel = search_facebook(query, args.limit)
            elif args.platform == "github-issues":
                # GitHub Issues 专项搜索（匿名 REST，本地排除 PR）；原
                # ``discover github`` 仍只搜仓库。CLI 默认不把整篇正文塞进清单。
                if not query:
                    raise ValueError("query is required for github-issues")
                warnings = []
                candidates, dropped, channel = search_github_issues(
                    query, args.limit, include_body=False)
            elif args.platform == "boss":
                # BOSS 直聘要登录态：未登录时这里抛 NEED_CREDENTIAL（detail 带
                # air login boss），由下面的错误分支打印，不输出空结果。
                warnings = []
                candidates, dropped, channel = search_boss(query, args.limit)
            elif args.platform in NEWS_SOURCES:
                warnings = []
                diagnostics = {}
                candidates, dropped, channel = search_news(query, args.limit, source=args.platform,
                                                           diagnostics=diagnostics)
            elif args.platform == "hackernews":
                warnings = []
                candidates, dropped, channel = search_hackernews(query, args.limit)
            elif args.platform == "arxiv":
                warnings = []
                candidates, dropped, channel = search_arxiv(query, args.limit)
            elif args.platform == "semanticscholar":
                warnings = []
                candidates, dropped, channel = search_semantic_scholar(query, args.limit)
            elif args.platform == "bluesky":
                warnings = []
                candidates, dropped, channel = search_bluesky(query, args.limit)
            elif args.platform == "douban":
                warnings = []
                candidates, dropped, channel = search_douban(query, args.limit)
            elif args.platform == "liepin":
                warnings = []
                candidates, dropped, channel = search_liepin(query, args.limit)
            elif args.platform == "xianyu":
                warnings = []
                candidates, dropped, channel = search_xianyu(query, args.limit)
            elif args.platform == "maimai":
                # 脉脉职言要登录态：未登录时这里抛 NEED_CREDENTIAL（detail 带
                # air login maimai），由下面的错误分支打印，不输出空结果。
                warnings = []
                candidates, dropped, channel = search_maimai(query, args.limit)
            elif args.platform == "kuaishou":
                # 游客态搜索页是登录墙：这里抛 NEED_CREDENTIAL（不返回空列表），
                # 由下面的错误分支打印；登录态浏览器可正常取数。
                from .discover.kuaishou import search_kuaishou
                warnings = []
                candidates, dropped, channel = search_kuaishou(query, args.limit)
            elif args.platform == "kuaishou-hot":
                # 精选/热榜游客可达（/brilliant 页面自己发的 brilliantTypeData）。
                from .discover.kuaishou import discover_kuaishou_hot
                warnings = []
                candidates, dropped, channel = discover_kuaishou_hot(args.limit)
            elif args.platform == "tieba":
                # 移动端游客搜索 JSON 可达（/mo/q/search/thread）；帖子详情/评论
                # 不在搜索里，走 air fetch 的 tieba_post_browser。
                from .discover.tieba import search_tieba
                warnings = []
                candidates, dropped, channel = search_tieba(query, args.limit)
            elif args.platform in login_gated_platforms():
                # 登录态搜索通道：未登录/无桥时这里抛 NEED_CREDENTIAL / NEED_CONFIG（detail 带登录
                # 地址），由下面的错误分支打印，绝不输出空结果冒充「搜不到」。
                warnings = []
                candidates, dropped, channel = discover_account_search(
                    args.platform, query, args.limit, watch=args.watch,
                    source_id=args.source, watermark_store=watermarks)
            else:
                warnings = []
                candidates, dropped, channel = discover_rss(
                    feed, args.limit, watch=args.watch, source_id=args.source, watermark_store=watermarks)
            payload = {"candidates": [asdict(item) for item in candidates], "dropped": dropped,
                       "source_channel": [channel]}
            if warnings:
                payload["warnings"] = warnings
            if (args.platform == "x" or args.platform in NEWS_SOURCES) and diagnostics:
                # 翻页诊断：请求页数 / 实捕页数 / 游标是否跟进 —— 「只抓到第 1 页」
                # 与「翻页确实跟进了」在产物上要能区分。
                payload["diagnostics"] = diagnostics
            if args.json:
                serialized = json.dumps(payload, ensure_ascii=False, indent=2)
                print(redact_text(serialized) if args.platform == "x" else serialized)
            else:
                headers = ("标题", "平台", "作者", "时间", "链接")
                rows = [[item.title, item.platform, item.author, item.published_at or "", item.url]
                        for item in candidates]
                widths = [max(len(headers[i]), *(len(row[i]) for row in rows)) for i in range(len(headers))]
                print(" | ".join(headers[i].ljust(widths[i]) for i in range(len(headers))))
                print("-+-".join("-" * width for width in widths))
                for row in rows:
                    if args.platform == "x":
                        row = [redact_text(value) for value in row]
                    print(" | ".join(row[i].ljust(widths[i]) for i in range(len(headers))))
                print(f"dropped: {dropped}")
        except Exception as exc:
            error_class = getattr(exc, "error_class", classify(exc).error_class.value)
            if args.json and isinstance(exc, BilibiliError):
                print(json.dumps({"candidates": [], "dropped": {},
                                  "source_channel": ["bilibili_search"],
                                  "error_class": error_class,
                                  "warnings": [redact_text(str(exc))]}, ensure_ascii=False, indent=2))
            else:
                print(safe_error(exc, platform=args.platform), file=__import__("sys").stderr)
            raise SystemExit(1) from exc


if __name__ == "__main__":
    main()
