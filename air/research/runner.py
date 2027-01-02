"""End-to-end orchestration for ``air research`` (prepare / resume / validate)."""

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ..redact import redact_text
from .analysis import (assign_discussion_groups, evaluate_window, is_bot, iso_utc, parse_ts,
                       select_representatives)
from .budget import Budget, BudgetExhausted, limits_for_depth
from .collect import Collector, ResearchCache
from .plan import (PRODUCT_CATALOG, decompose, plan_supplement, round1_queries)
from .review import expand_evidence
from .validate import acceptance_status, render_report, validate_synthesis


def _utc_now():
    return datetime.now(timezone.utc).replace(microsecond=0)


def _iso(dt):
    return dt.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _load_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


HOST_PAYLOAD_FILES = ("synthesis_request.json", "claim_review_request.json", "report.md",
                      "answer.md", "synthesis.json", "claim_review.json", "expansions.jsonl",
                      "digest.json")


def _host_payload_usage(run_dir):
    """Measure host-facing payload sizes and retrieval usage for this run.

    Character counts are exact for the files we write.  Real host-model tokens
    and billing are not observable from AIR's host mode, so they are reported
    as unobserved and never claimed as measured cost.
    """
    run_dir = Path(run_dir)
    payload = {}
    for name in HOST_PAYLOAD_FILES:
        path = run_dir / name
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            payload[name] = {"chars": len(text), "utf8_bytes": len(text.encode("utf-8"))}
    host_input_chars = sum(payload.get(name, {}).get("chars", 0)
                           for name in ("synthesis_request.json", "claim_review_request.json", "expansions.jsonl"))
    budget = _load_json(run_dir / "budget.json") or {}
    ledger = budget.get("ledger") or []
    by_kind, by_platform = {}, {}
    for row in ledger:
        kind = str(row.get("kind") or "")
        platform = str(row.get("platform") or "")
        by_kind[kind] = by_kind.get(kind, 0) + 1
        by_platform[platform] = by_platform.get(platform, 0) + 1
    cache = _load_json(run_dir / "cache.json")
    expansions = 0
    exp_path = run_dir / "expansions.jsonl"
    if exp_path.is_file():
        expansions = sum(1 for line in exp_path.read_text(encoding="utf-8").splitlines() if line.strip())
    return {
        "updated_at": _iso(_utc_now()),
        "host_payload": payload,
        "host_input_chars": host_input_chars,
        "host_input_scope": "synthesis_request.json + claim_review_request.json + expansions.jsonl（同口径字符量，不是计费 token）",
        "estimated_tokens": {"method": "chars/4 粗略估算，仅作体量参照", "rough_tokens": host_input_chars // 4},
        "retrieval": {
            "requests_total": budget.get("used_total", len(ledger)),
            "remaining_total": budget.get("remaining_total"),
            "by_kind": by_kind, "by_platform": by_platform,
            "elapsed_s": budget.get("elapsed_s"),
            "cache_entries": len(cache) if isinstance(cache, dict) else None,
            "expansions": expansions,
            "note": "每次桥调用计 1 次受控调用；桥内部页面自发流量对 Python 不可见，不记为 0。",
        },
        "model_usage": {"observed": False,
                        "note": "AIR 为宿主模式，不调用模型 API；宿主模型的输入/输出 token 与费用在本机不可观测。"},
    }


def _write_usage(run_dir, *, stage=None, elapsed_s=None):
    run_dir = Path(run_dir)
    usage = _host_payload_usage(run_dir)
    path = run_dir / "usage.json"
    previous = _load_json(path) or {}
    if stage and elapsed_s is not None:
        stages = previous.get("stages") if isinstance(previous.get("stages"), dict) else {}
        stages[stage] = {"elapsed_s": round(float(elapsed_s), 3)}
        usage["stages"] = stages
    elif previous.get("stages"):
        usage["stages"] = previous["stages"]
    _write_json(path, usage)
    return usage


def expand(run_dir, evidence_id, *, quote=None, radius=None):
    """Expand one source on demand (A3): full source + wider excerpt around a quote."""
    run_dir = Path(run_dir)
    evidence_pack = _load_json(run_dir / "evidence.json")
    if not evidence_pack:
        raise ValueError(f"run directory is missing evidence.json: {run_dir}")
    result = expand_evidence(evidence_pack, evidence_id, quote=quote, radius=radius)
    if result is None:
        raise ValueError(f"unknown evidence_id: {evidence_id}")
    with (run_dir / "expansions.jsonl").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "at": _iso(_utc_now()), "evidence_id": evidence_id, "quote": quote or "",
            "radius": radius, "reason": (result.get("matched") or {}).get("reason"),
        }, ensure_ascii=False) + "\n")
    _write_usage(run_dir)
    result["run_dir"] = str(run_dir)
    return result


def usage(run_dir):
    """Return (and refresh) the measured payload/usage summary for a run."""
    run_dir = Path(run_dir)
    if not (run_dir / "evidence.json").is_file() and not (run_dir / "manifest.json").is_file():
        raise ValueError(f"not a research run directory: {run_dir}")
    return _write_usage(run_dir)


def answer(run_dir):
    """A2: return the chat-ready answer for a run directory."""
    run_dir = Path(run_dir)
    path = run_dir / "answer.md"
    if path.is_file():
        return {"run_dir": str(run_dir), "answer_path": str(path),
                "answer": path.read_text(encoding="utf-8")}
    plan = _load_json(run_dir / "plan.json")
    evidence_pack = _load_json(run_dir / "evidence.json")
    synthesis = _load_json(run_dir / "synthesis.json")
    if not plan or not evidence_pack or synthesis is None:
        raise ValueError(f"run directory has no answer.md and cannot be recomputed: {run_dir}")
    evidence_pack.setdefault("plan", plan)
    claim_review = _load_json(run_dir / "claim_review.json")
    validation = validate_synthesis(synthesis, evidence_pack, claim_review)
    rounds = []
    for name in ("round_1.json", "round_2.json"):
        rnd = _load_json(run_dir / "rounds" / name)
        if rnd is not None:
            rounds.append(rnd)
    acceptance = acceptance_status(evidence_pack, rounds, validation)
    from .answer import compose_chat_answer
    text = compose_chat_answer(query=plan.get("query_raw"), validation=validation,
                               acceptance=acceptance, evidence_pack=evidence_pack,
                               synthesis=synthesis, report_path=str(run_dir / "report.md"),
                               answer_path=str(path))
    path.write_text(text, encoding="utf-8")
    return {"run_dir": str(run_dir), "answer_path": str(path), "answer": text}


def _progress_printer(progress):
    if progress is not None:
        return progress

    def emit(message):
        print(message, file=sys.stderr, flush=True)

    return emit


def _window_info(now_utc, days):
    from datetime import timedelta
    if days is None:
        # A1: open-ended research (projects / methods) without an explicit time
        # request.  The window ends at run start and has no artificial 7-day cut.
        return {"days": None, "start_utc": _iso(datetime(1970, 1, 1, tzinfo=timezone.utc)),
                "end_utc": _iso(now_utc), "timezone": "UTC", "inclusive": True,
                "fixed_at_start": True, "open_ended": True}
    start = now_utc - timedelta(days=days)
    return {"days": days, "start_utc": _iso(start), "end_utc": _iso(now_utc),
            "timezone": "UTC", "inclusive": True, "fixed_at_start": True}


def _execute_query(collector, platform, q, window_start, window_end, *, round_no):
    """Run one search query under budget; return (query_record, raw_items)."""
    record = {"round": round_no, "platform": platform, "query": q["query"],
              "lang": q.get("lang"), "purpose": q.get("purpose"),
              "params": q.get("params") or {},
              "trigger": q.get("trigger"), "trigger_evidence_ids": q.get("trigger_evidence_ids") or [],
              "query_change": q.get("query_change") or "",
              "executed": False, "status": "skipped", "error": None, "candidates": 0,
              "in_window_created": 0, "pending_old_activity": 0, "out_of_window": 0,
              "undated": 0, "new_independent": 0, "duplicates_across_rounds": 0,
              "requests": 0, "cache_hit": False, "channel": None}
    if platform == "github":
        res = collector.search_github(q["query"], q.get("params") or {})
    elif platform == "x":
        res = collector.search_x(q["query"], q.get("params") or {})
    else:
        res = collector.search_reddit(q["query"], q.get("params") or {})
    record["executed"] = True
    record["requests"] = res.get("requests", 0)
    record["cache_hit"] = bool(res.get("cache_hit"))
    if not res.get("ok"):
        error = res.get("error") or {}
        record["error"] = error
        record["status"] = "budget_skipped" if error.get("error_class") == "BUDGET_EXHAUSTED" else "error"
        return record, []
    record["status"] = "ok"
    record["channel"] = res.get("channel")
    items = res.get("items") or []
    record["candidates"] = len(items)
    # Dedupe within the query by evidence id.
    unique = {}
    for item in items:
        unique.setdefault(item["evidence_id"], item)
    kept = list(unique.values())
    for item in kept:
        _apply_window(item, window_start, window_end)
        status = item["window_status"]
        if status == "created_in_window":
            record["in_window_created"] += 1
        elif status == "pending_old_activity":
            record["pending_old_activity"] += 1
        elif status == "undated":
            record["undated"] += 1
        else:
            record["out_of_window"] += 1
    return record, kept


def _normalize_x_threads(items, window_start, window_end):
    """Group X tweets by conversation root and flag unverified reply roots."""
    by_thread = {}
    for item in items:
        by_thread.setdefault(item["thread_id"], []).append(item)
    out = []
    uncertain = []
    for thread_id, members in by_thread.items():
        members.sort(key=lambda it: (0 if it.get("tweet_id") == it.get("conversation_id") else 1,
                                     str(it.get("evidence_id"))))
        primary = dict(members[0])
        root_observed = any(it.get("tweet_id") == it.get("conversation_id") for it in members)
        primary["tweet_ids"] = [it["tweet_id"] for it in members]
        primary["root_observed"] = root_observed
        if not root_observed and (primary.get("is_reply") or primary.get("in_reply_to_status_id")):
            primary["root_unverified"] = True
            uncertain.append({"evidence_id": primary["evidence_id"], "thread_id": thread_id,
                              "platform": "x", "url": primary.get("url"),
                              "title": primary.get("title"), "created_at": primary.get("created_at"),
                              "reason": "X 回复的会话根未在本次样本中出现，无法证实根帖，未计入排名",
                              "conversation_id": primary.get("conversation_id"),
                              "tweet_id": primary.get("tweet_id")})
            continue
        out.append(primary)
    return out, uncertain


def _apply_window(item, window_start, window_end):
    """Evaluate window rules and exclude bot-authored posts from discussion counts."""
    evaluation = evaluate_window(item, window_start, window_end)
    if evaluation.get("qualifies") and is_bot(item.get("author"), item.get("author_type") or ""):
        evaluation = {"window_status": "bot_authored", "qualifies": False, "basis": None,
                      "cited_comments": [], "reason": "bot_or_automation_authored_post"}
    item.update(evaluation)
    return item


def _select_deep_read_items(platform_items, platform, limit):
    return select_representatives(platform_items, limit)


def _deep_read_one(collector, item, platform, max_comments, window_start, window_end):
    if platform == "github":
        result = collector.deep_read_github(item, max_comments, window_start)
    elif platform == "x":
        result = collector.deep_read_x(item, max_comments)
    else:
        result = collector.deep_read_reddit(item, max_comments)
    updated = dict(item)
    if not result.get("ok"):
        error = result.get("error") or {}
        updated.update({"deep_read": False, "read_error": result.get("error"),
                        "comments_status": result.get("comments_status") or "not_attempted",
                        "comments": result.get("comments") or [], "body": ""})
        evaluation = evaluate_window(updated, window_start, window_end)
        updated.update(evaluation)
        updated["in_window"] = False
        if error.get("error_class") == "BUDGET_EXHAUSTED":
            updated["window_status"] = "budget_skipped"
        return updated, result.get("requests", 0)
    updated.update({
        "deep_read": True, "read_error": None,
        "title": result.get("title") or item.get("title"),
        "body": result.get("body") or "", "body_source": result.get("body_source"),
        "author": result.get("author") or item.get("author"),
        "created_at": result.get("created_at") or item.get("created_at"),
        "updated_at": result.get("updated_at") or item.get("updated_at"),
        "url": result.get("url") or item.get("url"),
        "comments": result.get("comments") or [],
        "comments_status": result.get("comments_status") or "skipped",
        "comments_error": result.get("comments_error"),
        "comments_meta": result.get("comments_meta") or {},
    })
    if result.get("score") is not None:
        engagement = dict(updated.get("engagement") or {})
        engagement.setdefault("score", result["score"])
        updated["engagement"] = engagement
    evaluation = evaluate_window(updated, window_start, window_end)
    updated.update(evaluation)
    updated["in_window"] = bool(evaluation.get("qualifies"))
    return updated, result.get("requests", 0)


def _coverage_from_state(plan, registry, rounds, deep_results):
    platforms = {}
    for platform in plan.get("sources") or []:
        items = [it for it in registry.values() if it.get("platform") == platform]
        queries = [q for rnd in rounds for q in (rnd.get("queries") or []) if q.get("platform") == platform]
        executed = [q for q in queries if q.get("executed")]
        search_errors = [q.get("error") for q in queries if q.get("status") == "error" and q.get("error")]
        in_created = sum(1 for it in items if it.get("window_status") == "created_in_window")
        in_new_reply = sum(1 for it in items if it.get("window_status") == "new_reply")
        pending = sum(1 for it in items if it.get("window_status") == "pending_old_activity")
        old_no = sum(1 for it in items if it.get("window_status") == "old_no_new_reply")
        future = sum(1 for it in items if it.get("window_status") == "future")
        undated = sum(1 for it in items if it.get("window_status") == "undated")
        deep = [it for it in deep_results if it.get("platform") == platform]
        deep_ok = [it for it in deep if it.get("deep_read")]
        verified_items = [it for it in deep_ok if it.get("in_window")]
        comments_ok = sum(1 for it in deep_ok if it.get("comments_status") == "ok")
        comments_empty = sum(1 for it in deep_ok if it.get("comments_status") == "empty")
        comments_failed = sum(1 for it in deep_ok if it.get("comments_status") == "failed")
        read_failed = [it for it in deep if not it.get("deep_read")]
        failure = None
        if search_errors and not items:
            failure = f"{search_errors[0].get('error_class')}: {search_errors[0].get('detail')}"
        elif search_errors:
            failure = f"部分查询失败 {search_errors[0].get('error_class')}"
        elif not items:
            failure = "窗内无可用候选"
        elif not verified_items:
            failure = "深读后无窗内可核验讨论"
        platforms[platform] = {
            "queries_executed": len(executed), "queries_failed": sum(1 for q in queries if q.get("status") == "error"),
            "candidates": sum(int(q.get("candidates") or 0) for q in queries),
            "unique_candidates": len(items),
            "in_window_created": in_created, "in_window_new_reply": in_new_reply,
            "pending_old_activity": pending, "old_no_new_reply": old_no,
            "future": future, "undated": undated,
            "unique_in_window": in_created + in_new_reply,
            "deep_read_attempted": len(deep), "deep_read_ok": len(deep_ok),
            "deep_read_failed": len(read_failed),
            "deep_read_in_window": len(verified_items),
            "comments_ok": comments_ok, "comments_empty": comments_empty, "comments_failed": comments_failed,
            "valid_sample_denominator": len(verified_items),
            "failure": failure, "gap": None,
        }
    totals = {"candidates": sum(v["candidates"] for v in platforms.values()),
              "unique_in_window": sum(v["unique_in_window"] for v in platforms.values()),
              "deep_read_in_window": sum(v["deep_read_in_window"] for v in platforms.values())}
    return {"platforms": platforms, "totals": totals}


def _compact_synthesis_request(plan, evidence_pack, run_dir=None):
    from .digest import digest_evidence, digest_pointer
    digest = digest_evidence(evidence_pack, run_dir) if run_dir is not None else {"items": {}}
    items = []
    for item in evidence_pack.get("items") or []:
        record = (digest.get("items") or {}).get(item["evidence_id"])
        pointer = digest_pointer(record)
        body = item.get("body") or ""
        entry = {
            "evidence_id": item["evidence_id"], "platform": item["platform"],
            "url": item.get("url"), "title": item.get("title"),
            "created_at": item.get("created_at"), "basis": item.get("basis"),
            "cited_comments": item.get("cited_comments") or [],
            "engagement": item.get("engagement") or {},
            "comments_status": item.get("comments_status"),
            "digest": pointer,
            "comments": [{"comment_id": c.get("comment_id"), "author": c.get("author"),
                          "created_at": c.get("created_at"), "url": c.get("url"),
                          "content": c.get("content"), "is_bot": c.get("is_bot")}
                         for c in item.get("comments") or []],
        }
        if pointer.get("mode") == "chunk_files":
            entry["body"] = ""
            entry["body_chars"] = len(body)
        else:
            entry["body"] = body
        items.append(entry)
    return {
        "schema": "air.research.synthesis.v2",
        "run_id": evidence_pack.get("run_id"),
        "query": plan.get("query_raw"), "window": evidence_pack.get("window"),
        "instructions": {
            "role": "宿主模型根据已深读证据提出候选主张与候选引用，不联网补料、不编造证据；候选不是最终结论，须经独立主张级复核。",
            "output": "写入 synthesis.json（schema=air.research.synthesis.v2）：{pain_points:[{claim_id, name, summary, blocked_at, impact, evidence:[{evidence_id, quote}], counterexamples:[{evidence_id, quote}], limitations, uncertain}], unclustered:[{evidence_id, quote, reason}], method_notes, coverage_gaps}。每条主张只写一个可验证结果；主题、原因、不同后果必须拆成不同条目，不能把多个结果拼进同一条的 name、summary 或 impact。evidence/counterexamples 都只是候选引用，最终角色由复核判定。",
            "quote_rule": "quote 必须是该 evidence_id 对应原文（body 或已读 comments；basis=new_reply 时必须是 cited_comments 里的窗内实质回复）的连续短引，不得改写。",
            "review_flow": "写 synthesis.json 后运行 air research --resume <run_dir> --synthesis <synthesis.json>，程序生成盲审输入 claim_review_request.json（仅主张、来源、原文、引文与上下文，不含排名/票数）；独立复核者写 claim_review.json（逐条 verdict + what_it_proves + what_it_cannot_prove，以及每条主张的 conclusion/impact 强度与依据）；再运行 air research --resume <run_dir> --claim-review <claim_review.json>。缺复核、复核过期或不可定位均不计票、不显示完整通过。",
            "counting_rule": "只有复核判定 direct_support、且原句直接支持该条同一明确结果的引用计票；counterexample/background_only/insufficient_evidence 不投票。只支持主题聚类、原因、另一后果或某项组成事实的引用，不得跨子结论累计为该主张的票。程序按 discussion_group 去重，同一讨论串在同一主张只计一次；平台覆盖只统计有直接支持材料的平台。仅 1 个独立讨论串为单一线索，不入主排行；结论或影响标为推断的降级标注。",
            "semantic_boundary": "程序不判断观点真伪、否定、同词异义、转述或无关真引；这些由复核者判断，可能有误，需保留理由供独立重审。",
            "threshold": "主排行需 ≥2 个独立讨论串或 ≥2 个不同平台证据；单一帖子/单一平台线索会被单列，不凑数。",
        },
        "evidence": items,
    }


def _render_reproduce_md(run_dir, plan, rounds, window, commands):
    lines = ["# 复现命令与逐轮输入输出", "", "## 运行参数", "", "```bash"]
    lines.extend(commands)
    lines.extend(["```", "", f"固定时间窗（UTC）：`{window['start_utc']}` 至 `{window['end_utc']}`（{window['days']} 天，含两端）。", ""])
    for rnd in rounds:
        lines.append(f"## 第 {rnd['round']} 轮")
        lines.append("")
        if rnd.get("decisions"):
            for platform, decision in rnd["decisions"].items():
                lines.append(f"- {platform} 补搜决策：触发={decision.get('trigger')}；触发证据 ID={', '.join(decision.get('trigger_evidence_ids') or []) or '无'}；变化={decision.get('query_change') or '—'}；停止原因={decision.get('stop_reason')}")
            lines.append("")
        lines.append("| 平台 | 实际发出的查询 | 语言 | 目的 | 状态 | 候选 | 窗内新帖 | 待核旧帖 | 窗外/缺日期 | 新增独立 | 跨轮重复 | 请求 | 缓存 | 错误 |")
        lines.append("| --- | --- | --- | --- | --- | ---: | ---: | ---: | --- | ---: | ---: | ---: | --- | --- |")
        for q in rnd.get("queries") or []:
            err = q.get("error") or {}
            err_text = f"{err.get('error_class')}: {err.get('detail')}" if err else "—"
            lines.append(f"| {q['platform']} | `{q['query']}` | {q.get('lang')} | {q.get('purpose')} | {q.get('status')} | "
                         f"{q.get('candidates', 0)} | {q.get('in_window_created', 0)} | {q.get('pending_old_activity', 0)} | "
                         f"{q.get('out_of_window', 0)}/{q.get('undated', 0)} | {q.get('new_independent', 0)} | "
                         f"{q.get('duplicates_across_rounds', 0)} | {q.get('requests', 0)} | {'是' if q.get('cache_hit') else '否'} | {_text_cell(err_text)} |")
        lines.append("")
    return "\n".join(lines)


def _text_cell(value):
    return redact_text(str(value or "")).replace("|", "\\|").replace("\n", " ")


def _validate_and_render(run_dir, synthesis_path=None, claim_review_path=None, progress=None):
    run_dir = Path(run_dir)
    validate_started = time.monotonic()
    emit = _progress_printer(progress)
    plan = _load_json(run_dir / "plan.json")
    evidence_pack = _load_json(run_dir / "evidence.json")
    coverage = _load_json(run_dir / "coverage.json")
    state = _load_json(run_dir / "state.json") or {}
    rounds = []
    for name in ("round_1.json", "round_2.json"):
        rnd = _load_json(run_dir / "rounds" / name)
        if rnd is not None:
            rounds.append(rnd)
    if not plan or not evidence_pack:
        raise ValueError(f"run directory is missing plan.json or evidence.json: {run_dir}")
    evidence_pack.setdefault("plan", plan)
    if coverage is not None:
        evidence_pack.setdefault("coverage", coverage)
    source_path = Path(synthesis_path) if synthesis_path else (run_dir / "synthesis.json")
    if not source_path.is_file():
        raise FileNotFoundError(f"synthesis file not found: {source_path}")
    synthesis = _load_json(source_path)
    if synthesis is None:
        raise ValueError(f"synthesis is not valid JSON: {source_path}")
    if source_path.resolve() != (run_dir / "synthesis.json").resolve():
        _write_json(run_dir / "synthesis.json", synthesis)
    review_source = Path(claim_review_path) if claim_review_path else (run_dir / "claim_review.json")
    claim_review = None
    if review_source.is_file():
        claim_review = _load_json(review_source)
        if claim_review is None:
            raise ValueError(f"claim review is not valid JSON: {review_source}")
        if review_source.resolve() != (run_dir / "claim_review.json").resolve():
            _write_json(run_dir / "claim_review.json", claim_review)
    validation = validate_synthesis(synthesis, evidence_pack, claim_review)
    _write_json(run_dir / "claim_review_request.json", validation["review_request"])
    acceptance = acceptance_status(evidence_pack, rounds, validation)
    report = render_report(run_id=evidence_pack.get("run_id") or state.get("run_id"),
                           plan=plan, evidence_pack=evidence_pack, rounds=rounds,
                           validation=validation, acceptance=acceptance, synthesis=synthesis)
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    from .answer import compose_chat_answer
    chat_answer = compose_chat_answer(query=plan.get("query_raw"), validation=validation,
                                      acceptance=acceptance, evidence_pack=evidence_pack,
                                      synthesis=synthesis,
                                      report_path=str(run_dir / "report.md"),
                                      answer_path=str(run_dir / "answer.md"))
    (run_dir / "answer.md").write_text(chat_answer, encoding="utf-8")
    _write_json(run_dir / "ranking.json", {
        "ranking": validation["ranking"], "single_clues": validation["single_clues"],
        "inferred_claims": validation["inferred_claims"],
        "insufficient_claims": validation["insufficient_claims"],
        "pending_claims": validation["pending_claims"],
        "rejected_pain_points": validation["rejected_pain_points"],
        "unclustered": validation["unclustered"], "pending_review": validation["pending_review"],
        "review_issues": validation["review_issues"], "citation_issues": validation["citation_issues"],
        "acceptance": acceptance,
    })
    _write_json(run_dir / "verification.json", {
        **validation["verification"], "acceptance": acceptance,
        "claim_review_request_path": str(run_dir / "claim_review_request.json"),
        "claim_review_path": str(run_dir / "claim_review.json") if claim_review is not None else None,
        "links_checked": _check_links(evidence_pack),
    })
    manifest = _load_json(run_dir / "manifest.json") or {}
    pending = bool(validation["pending_review"])
    manifest.update({"status": acceptance["status"], "acceptance": acceptance,
                     "report_path": str(run_dir / "report.md"),
                     "pending_review": pending,
                     "next_step": (f"待主张级复核：air research --resume {run_dir} --claim-review {run_dir / 'claim_review.json'} --json"
                                   if pending else "已校验并成稿；可运行 air research --validate <run_dir> 复核"),
                     "artifacts": _artifact_paths(run_dir)})
    _write_json(run_dir / "manifest.json", manifest)
    _write_usage(run_dir, stage="validate", elapsed_s=time.monotonic() - validate_started)
    emit(f"[research] 校验完成：{acceptance['status']}；入榜 {len(validation['ranking'])} 条，单一线索 {len(validation['single_clues'])} 条，推断 {len(validation['inferred_claims'])} 条，证据不足 {len(validation['insufficient_claims'])} 条，待复核 {len(validation['pending_claims'])} 条")
    return {"status": acceptance["status"], "run_id": manifest.get("run_id") or evidence_pack.get("run_id"),
            "run_dir": str(run_dir), "report_path": str(run_dir / "report.md"),
            "ranking_path": str(run_dir / "ranking.json"),
            "verification_path": str(run_dir / "verification.json"),
            "claim_review_request_path": str(run_dir / "claim_review_request.json"),
            "claim_review_path": str(run_dir / "claim_review.json") if claim_review is not None else None,
            "answer_path": str(run_dir / "answer.md"),
            "answer": chat_answer,
            "pending_review": pending,
            "ranking": [{"rank": p["rank"], "name": p["name"],
                         "independent_discussions": p["independent_discussions"],
                         "platforms": p["platforms"]} for p in validation["ranking"]],
            "single_clues": [p["name"] for p in validation["single_clues"]],
            "inferred_claims": [p["name"] for p in validation["inferred_claims"]],
            "insufficient_claims": [p["name"] for p in validation["insufficient_claims"]],
            "pending_claims": [p["name"] for p in validation["pending_claims"]],
            "gaps": acceptance["gaps"]}


def _check_links(evidence_pack):
    checked = []
    for item in evidence_pack.get("items") or []:
        url = str(item.get("url") or "")
        ok = bool(re.match(r"^https?://[^\s/]+/", url)) and redact_text(url) == url
        checked.append({"evidence_id": item.get("evidence_id"), "url": url,
                        "well_formed": ok, "platform": item.get("platform")})
    return {"total": len(checked), "well_formed": sum(1 for c in checked if c["well_formed"]),
            "items": checked}


def _artifact_paths(run_dir):
    names = ["manifest.json", "plan.json", "evidence.json", "coverage.json", "budget.json",
             "synthesis_request.json", "synthesis.json", "claim_review_request.json", "claim_review.json",
             "ranking.json", "verification.json", "digest.json", "usage.json", "evaluation.json",
             "raw_cache.json",
             "report.md", "answer.md", "reproduce.md", "state.json", "rounds/round_1.json", "rounds/round_2.json"]
    return {name: str(run_dir / name) for name in names if (run_dir / name).is_file()}


def _retrieve(plan, run_dir, window, limits, *, existing_budget=None, progress=None, commands=None):
    retrieve_started = time.monotonic()
    emit = _progress_printer(progress)
    run_id = plan["run_id"]
    window_start = parse_ts(window["start_utc"])
    window_end = parse_ts(window["end_utc"])
    cache = ResearchCache(run_dir / "cache.json")
    budget = Budget(limits, started_at=window["end_utc"], state=existing_budget)
    collector = Collector(budget, cache)

    # 1) Verify repository identities for matched products.
    catalog = {p["name"]: p for p in PRODUCT_CATALOG}
    verified = []
    for name in plan.get("products") or []:
        product = catalog.get(name)
        if not product:
            continue
        info = collector.verify_repo(name, product["repo"])
        info["subreddits"] = list(product.get("subreddits") or [])
        verified.append(info)
        emit(f"[research] 仓库核实 {name} {product['repo']} -> verified={info.get('verified')} has_issues={info.get('has_issues')} gap={info.get('gap')}")
    plan["products_verified"] = verified
    plan["product_gaps"] = [{"product": v["product"], "repo": v["repo"], "gap": v["gap"]}
                            for v in verified if v.get("gap")]

    # 2) Round 1.
    r1_queries = round1_queries(plan, window_start, verified)
    plan["round1_queries"] = r1_queries
    rounds = []
    registry = {}
    platform_order = {p: [] for p in plan["sources"]}
    round1_records = []
    round1_evidence = {}
    emit(f"[research] 第 1 轮开始：时间窗 {window['start_utc']} ~ {window['end_utc']}；平台 {','.join(plan['sources'])}")
    for platform in plan["sources"]:
        records = []
        raw_all = []
        for q in r1_queries.get(platform) or []:
            record, items = _execute_query(collector, platform, q, window_start, window_end, round_no=1)
            records.append(record)
            raw_all.extend(items)
            emit(f"[research] 第1轮 {platform} 查询「{q['query']}」-> {record['status']} 候选 {record['candidates']} 窗内新帖 {record['in_window_created']} 待核旧帖 {record['pending_old_activity']} 请求 {record['requests']} 剩余 {budget.remaining_total()}/{limits.max_total_requests}")
        round1_records.extend(records)
        # Merge per platform: dedupe by evidence id, then (for X) by thread.
        deduped = {}
        for item in raw_all:
            deduped.setdefault(item["evidence_id"], item)
        merged = list(deduped.values())
        if platform == "x":
            merged, uncertain_x = _normalize_x_threads(merged, window_start, window_end)
            plan.setdefault("uncertain_roots", []).extend(uncertain_x)
        for item in merged:
            _apply_window(item, window_start, window_end)
            item["queries_seen"] = [q["query"] for q in r1_queries.get(platform) or []]
            if item["evidence_id"] not in registry:
                registry[item["evidence_id"]] = item
                platform_order[platform].append(item["evidence_id"])
        round1_evidence[platform] = list(merged)
        for record in records:
            record["new_independent"] = sum(1 for it in merged if it.get("window_status") == "created_in_window")
    rounds.append({"round": 1, "queries": round1_records, "decisions": {}})

    # 3) Evidence-triggered supplement round.
    supplement_queries, decisions = plan_supplement(plan, round1_evidence, r1_queries, window_start,
                                                    verified_repos=verified)
    plan["supplement_decisions"] = decisions
    plan["round2_queries"] = supplement_queries
    round2_records = []
    round2_decisions = dict(decisions)
    emit(f"[research] 补搜决策：{ {k: (v.get('trigger'), v.get('stop_reason')) for k, v in decisions.items()} }")
    for platform in plan["sources"]:
        for q in supplement_queries.get(platform) or []:
            existing_ids = set(registry)
            existing_threads = {it.get("thread_id") for it in registry.values()}
            record, items = _execute_query(collector, platform, q, window_start, window_end, round_no=2)
            new_independent = 0
            dup_cross = 0
            kept_new = []
            for item in items:
                if item["evidence_id"] in existing_ids or (platform == "x" and item.get("thread_id") in existing_threads):
                    dup_cross += 1
                    continue
                _apply_window(item, window_start, window_end)
                item["queries_seen"] = [q["query"]]
                kept_new.append(item)
            if platform == "x":
                normalized, uncertain_x = _normalize_x_threads(kept_new, window_start, window_end)
                plan.setdefault("uncertain_roots", []).extend(uncertain_x)
                kept_new = normalized
            for item in kept_new:
                registry[item["evidence_id"]] = item
                platform_order[platform].append(item["evidence_id"])
            new_independent = sum(1 for it in kept_new if it.get("window_status") == "created_in_window")
            record["new_independent"] = new_independent
            record["duplicates_across_rounds"] = dup_cross
            round2_records.append(record)
            if record.get("status") in ("budget_skipped", "error"):
                round2_decisions.setdefault(platform, {})["stop_reason"] = record.get("status")
            emit(f"[research] 第2轮 {platform} 查询「{q['query']}」-> {record['status']} 新增独立 {new_independent} 跨轮重复 {dup_cross} 请求 {record['requests']} 剩余 {budget.remaining_total()}/{limits.max_total_requests}")
    rounds.append({"round": 2, "queries": round2_records, "decisions": round2_decisions})

    # 4) Deep reads (body + comments) for representatives per platform.
    deep_results = []
    emit(f"[research] 深读开始：每平台最多 {limits.max_reads_per_platform} 条，每帖最多 {limits.max_comments_per_post} 条评论，剩余请求 {budget.remaining_total()}")
    for platform in plan["sources"]:
        items = [registry[eid] for eid in platform_order[platform] if eid in registry]
        # pending old-activity items need deep read to confirm a new in-window reply;
        # out-of-window old items without window activity are not selected.
        candidates = [it for it in items if it.get("qualifies") is not False and not it.get("root_unverified")]
        selected = _select_deep_read_items(candidates, platform, limits.max_reads_per_platform)
        for item in selected:
            updated, requests = _deep_read_one(collector, item, platform, limits.max_comments_per_post,
                                               window_start, window_end)
            deep_results.append(updated)
            # Replace registry entry so evidence reflects deep-read facts.
            registry[updated["evidence_id"]] = updated
            emit(f"[research] 深读 {platform} {updated['evidence_id']} -> ok={updated.get('deep_read')} 入窗={updated.get('in_window')} 依据={updated.get('basis')} 评论={updated.get('comments_status')}({len(updated.get('comments') or [])}) 请求 {requests} 剩余 {budget.remaining_total()}")

    # 5) Assemble evidence pack & coverage.
    verified_items = []
    excluded = []
    undated = []
    for item in deep_results:
        if item.get("deep_read") and item.get("in_window"):
            verified_items.append(item)
        elif item.get("window_status") == "undated":
            undated.append({"evidence_id": item.get("evidence_id"), "platform": item.get("platform"),
                            "url": item.get("url"), "title": item.get("title")})
        else:
            excluded.append({"evidence_id": item.get("evidence_id"), "platform": item.get("platform"),
                             "url": item.get("url"), "window_status": item.get("window_status"),
                             "reason": item.get("reason"), "deep_read": bool(item.get("deep_read")),
                             "read_error": item.get("read_error")})
    # Also record out-of-window candidates that were never selected.
    selected_ids = {it.get("evidence_id") for it in deep_results}
    for item in registry.values():
        if item.get("evidence_id") in selected_ids:
            continue
        if item.get("window_status") == "undated":
            undated.append({"evidence_id": item.get("evidence_id"), "platform": item.get("platform"),
                            "url": item.get("url"), "title": item.get("title")})
        elif item.get("window_status") not in ("created_in_window", "new_reply"):
            excluded.append({"evidence_id": item.get("evidence_id"), "platform": item.get("platform"),
                             "url": item.get("url"), "window_status": item.get("window_status"),
                             "reason": item.get("reason"), "deep_read": False})
    groups, merge_records = assign_discussion_groups(verified_items)
    for item in verified_items:
        item["discussion_group"] = groups.get(item["evidence_id"], item["thread_id"])
        item["in_window"] = True
        item["deep_read"] = True
    coverage = _coverage_from_state(plan, registry, rounds, deep_results)
    for gap in plan.get("product_gaps") or []:
        coverage.setdefault("product_gaps", []).append(gap)
    coverage["cross_platform_merges"] = merge_records
    evidence_pack = {"run_id": run_id, "query": plan["query_raw"], "window": window,
                     "items": verified_items, "uncertain": plan.get("uncertain_roots") or [],
                     "undated": undated, "excluded": excluded,
                     "merge_records": merge_records,
                     "plan": plan, "coverage": coverage,
                     "sample_denominator": {p: coverage["platforms"][p]["valid_sample_denominator"]
                                            for p in plan["sources"]}}

    # 6) Persist artifacts.
    run_dir.mkdir(parents=True, exist_ok=True)
    _write_json(run_dir / "state.json", {"run_id": run_id, "query_raw": plan["query_raw"],
                                          "window": window, "limits": limits.__dict__, "plan": plan,
                                          "budget": budget.snapshot()})
    _write_json(run_dir / "plan.json", plan)
    _write_json(run_dir / "rounds" / "round_1.json", rounds[0])
    _write_json(run_dir / "rounds" / "round_2.json", rounds[1])
    _write_json(run_dir / "evidence.json", evidence_pack)
    _write_json(run_dir / "coverage.json", coverage)
    _write_json(run_dir / "budget.json", budget.snapshot())
    _write_json(run_dir / "synthesis_request.json", _compact_synthesis_request(plan, evidence_pack, run_dir=run_dir))
    if commands is not None:
        (run_dir / "reproduce.md").write_text(
            _render_reproduce_md(run_dir, plan, rounds, window, commands), encoding="utf-8")

    any_platform_ok = any(v["valid_sample_denominator"] > 0 for v in coverage["platforms"].values())
    search_failures = [q for rnd in rounds for q in rnd.get("queries") or [] if q.get("status") == "error"]
    all_sources_failed = (not any_platform_ok) and (not verified_items)
    manifest = {
        "run_id": run_id, "query": plan["query_raw"], "sources": plan["sources"],
        "days": plan["days"], "depth": plan["depth"], "window": window,
        "status": "failed" if all_sources_failed else "needs_host_synthesis",
        "counts": {"verified_deep_read_items": len(verified_items), "uncertain": len(plan.get("uncertain_roots") or []),
                   "undated": len(undated), "excluded": len(excluded),
                   "supplement_queries": sum(1 for q in rounds[1]["queries"] if q.get("executed")),
                   "search_failures": len(search_failures)},
        "errors": [{"platform": q["platform"], "query": q["query"], "error": q.get("error")}
                   for q in search_failures],
        "budget": {"used_total": budget.used_total, "remaining_total": budget.remaining_total(),
                   "limits": limits.__dict__},
        "artifacts": _artifact_paths(run_dir),
        "next_step": ("air research --resume <run_dir> --synthesis <synthesis.json>" if not all_sources_failed
                      else "所有请求来源均失败，无法交付简报；检查错误后重跑"),
    }
    _write_json(run_dir / "manifest.json", manifest)
    _write_usage(run_dir, stage="retrieve", elapsed_s=time.monotonic() - retrieve_started)
    return {"status": manifest["status"], "run_id": run_id, "run_dir": str(run_dir),
            "manifest_path": str(run_dir / "manifest.json"),
            "evidence_path": str(run_dir / "evidence.json"),
            "synthesis_request_path": str(run_dir / "synthesis_request.json"),
            "coverage_path": str(run_dir / "coverage.json"),
            "rounds": [str(run_dir / "rounds" / "round_1.json"), str(run_dir / "rounds" / "round_2.json")],
            "budget_path": str(run_dir / "budget.json"),
            "verified_deep_read_items": len(verified_items),
            "uncertain": len(plan.get("uncertain_roots") or []),
            "budget_remaining": budget.remaining_total(), "budget_used": budget.used_total,
            "counts": manifest["counts"],
            "next_step": manifest["next_step"]}


def _validate_discovery_run(run_dir, synthesis_path=None, *, progress=None):
    """Validate a project/method discovery run and render report + answer."""
    from .answer import compose_chat_answer
    from .projects import render_discovery_report, validate_discovery_synthesis
    run_dir = Path(run_dir)
    started = time.monotonic()
    emit = _progress_printer(progress)
    plan = _load_json(run_dir / "plan.json") or {}
    evidence_pack = _load_json(run_dir / "evidence.json")
    coverage = _load_json(run_dir / "coverage.json")
    if not plan or not evidence_pack:
        raise ValueError(f"run directory is missing plan.json or evidence.json: {run_dir}")
    evidence_pack.setdefault("plan", plan)
    if coverage is not None:
        evidence_pack["coverage"] = coverage
    else:
        coverage = evidence_pack.get("coverage") or {}
    source_path = Path(synthesis_path) if synthesis_path else (run_dir / "synthesis.json")
    if not source_path.is_file():
        manifest = _load_json(run_dir / "manifest.json") or {}
        return {"status": "needs_host_synthesis", "run_id": plan.get("run_id"), "run_dir": str(run_dir),
                "synthesis_request_path": str(run_dir / "synthesis_request.json"),
                "evidence_path": str(run_dir / "evidence.json"),
                "coverage_path": str(run_dir / "coverage.json"),
                "next_step": manifest.get("next_step") or "等待宿主写 synthesis.json 后再 --resume --synthesis"}
    synthesis = _load_json(source_path)
    if synthesis is None:
        raise ValueError(f"synthesis is not valid JSON: {source_path}")
    if source_path.resolve() != (run_dir / "synthesis.json").resolve():
        _write_json(run_dir / "synthesis.json", synthesis)
    # Rebuild a lightweight evaluation view from stored candidates when possible.
    evaluation = _load_json(run_dir / "evaluation.json") or {"recall": {}, "evaluations": []}
    validation = validate_discovery_synthesis(synthesis, evidence_pack, evaluation)
    if isinstance(synthesis.get("comparison_notes"), str):
        validation["comparison_notes"] = synthesis["comparison_notes"]
    validation["completion"] = validation.get("completion") or {}
    report = render_discovery_report(plan=plan, evidence_pack=evidence_pack, validation=validation,
                                     evaluation=evaluation, report_path=str(run_dir / "report.md"))
    (run_dir / "report.md").write_text(report, encoding="utf-8")
    _write_json(run_dir / "ranking.json", {
        "schema": "air.research.discovery_ranking.v1",
        "research_type": validation["research_type"],
        "recommendations": validation["recommendations"],
        "needs_verification": validation["needs_verification"],
        "insufficient": validation["insufficient"],
        "status_counts": validation["status_counts"],
        "completion": validation["completion"], "gaps": validation["gaps"],
    })
    _write_json(run_dir / "verification.json", {
        "schema": validation["schema"], "verification": validation["verification"],
        "citation_issues": validation["citation_issues"], "rejected": validation["rejected"],
        "requirements": validation["requirements"],
        "ownership_issues": validation.get("ownership_issues") or [],
        "cross_repo_clues": validation.get("cross_repo_clues") or [],
        "requirement_issues": validation["requirement_issues"],
        "duplicates_removed": validation["duplicates_removed"],
        "recall": validation["recall"], "completion": validation["completion"],
    })
    acceptance_view = dict(validation["completion"])
    acceptance_view["gaps"] = validation["gaps"]
    chat_answer = compose_chat_answer(query=plan.get("query_raw"), validation=validation,
                                      acceptance=acceptance_view, evidence_pack=evidence_pack,
                                      synthesis=synthesis, report_path=str(run_dir / "report.md"),
                                      answer_path=str(run_dir / "answer.md"))
    (run_dir / "answer.md").write_text(chat_answer, encoding="utf-8")
    manifest = _load_json(run_dir / "manifest.json") or {}
    manifest.update({"status": validation["completion"].get("status"), "acceptance": validation["completion"],
                     "report_path": str(run_dir / "report.md"), "answer_path": str(run_dir / "answer.md"),
                     "pending_review": False, "next_step": "已校验并成稿；可运行 air research --validate <run_dir> 复核",
                     "artifacts": _artifact_paths(run_dir)})
    _write_json(run_dir / "manifest.json", manifest)
    _write_usage(run_dir, stage="validate", elapsed_s=time.monotonic() - started)
    emit(f"[research] 校验完成：{manifest['status']}；推荐 {len(validation['recommendations'])} 条，待核实 {len(validation['needs_verification'])} 条，证据不足 {len(validation['insufficient'])} 条")
    return {"status": manifest["status"], "research_type": validation["research_type"],
            "run_id": manifest.get("run_id") or plan.get("run_id"), "run_dir": str(run_dir),
            "report_path": str(run_dir / "report.md"), "answer_path": str(run_dir / "answer.md"),
            "ranking_path": str(run_dir / "ranking.json"),
            "verification_path": str(run_dir / "verification.json"),
            "recommendations": [{"rank": r["rank"], "name": r["name"], "repo": r["repo"],
                                 "score": r.get("score")} for r in validation["recommendations"]],
            "needs_verification": [n.get("repo") or n.get("name") for n in validation["needs_verification"]],
            "insufficient": [n.get("repo") or n.get("name") for n in validation["insufficient"]],
            "gaps": validation["gaps"], "answer": chat_answer}


def _replan(run_dir, *, background=None, search_terms=None, sources=None, days=None, depth=None,
            language=None, exclusions=None, progress=None):
    """A1: revise a saved plan's intent/parameters and keep a revision trail."""
    run_dir = Path(run_dir)
    plan_path = run_dir / "plan.json"
    plan = _load_json(plan_path)
    if not plan or not plan.get("query_raw"):
        raise ValueError(f"run directory has no plan.json with query_raw: {run_dir}")
    raw = plan["query_raw"]
    previous_intent = plan.get("intent") or {}
    prior_background = (previous_intent.get("scene_evidence") or {}).get("background")
    prior_search_terms = plan.get("search_terms")
    if prior_search_terms is None:
        prior_search_terms = (previous_intent.get("explicit") or {}).get("search_terms")
    new_params = decompose(raw, sources=sources if sources is not None else plan.get("sources"),
                           days=days, depth=depth if depth is not None else plan.get("depth"),
                           background=background if background is not None else prior_background,
                           language=language, exclusions=exclusions,
                           search_terms=search_terms if search_terms is not None else prior_search_terms)
    now_utc = _utc_now()
    revisions = plan.get("intent_revisions") if isinstance(plan.get("intent_revisions"), list) else []
    revisions.append({"at": _iso(now_utc), "background": background,
                      "search_terms": new_params.get("search_terms") or [],
                      "previous_type": previous_intent.get("research_type"),
                      "new_type": new_params["research_type"],
                      "previous_sources": plan.get("sources"), "new_sources": new_params["sources"],
                      "previous_days": plan.get("days"), "new_days": new_params["days"]})
    window = _window_info(now_utc, new_params["days"])
    merged = {**new_params, "run_id": plan.get("run_id"), "window": window,
              "limits": plan.get("limits"), "intent_revisions": revisions,
              "replanned_at": _iso(now_utc)}
    if plan.get("history_dir"):
        merged["history_dir"] = plan.get("history_dir")
    # Keep retrieval artifacts only when sources/days/window did not change.
    compatible = (plan.get("sources") == new_params["sources"]
                  and plan.get("days") == new_params["days"]
                  and previous_intent.get("research_type") == new_params["research_type"])
    merged["replan_compatible_with_existing_retrieval"] = compatible
    if compatible:
        for key in ("products_verified", "product_gaps", "round1_queries", "supplement_queries"):
            if key in plan:
                merged[key] = plan[key]
    _write_json(plan_path, merged)
    return {"status": "plan_revised", "run_dir": str(run_dir),
            "research_type": merged["research_type"], "sources": merged["sources"],
            "days": merged["days"], "depth": merged["depth"], "window": window,
            "intent": merged["intent"], "revisions": len(revisions),
            "compatible_with_existing_retrieval": compatible,
            "next_step": ("可继续 air research --resume <run_dir>" if compatible
                         else "范围已变：建议用新 --output-dir 重新检索，或在无检索结果时直接 --resume")}


def run_research(query=None, *, sources=None, days=None, depth=None, output_dir=None,
                 run_id=None, resume=None, synthesis_path=None, claim_review_path=None, validate=None,
                 limits=None, progress=None, now=None, commands=None,
                 background=None, search_terms=None, language=None, exclusions=None,
                 plan_only=False, replan=None, discovery_backend=None, history_dir=None):
    """Run, resume or validate one bounded research job.

    Modes:
      * fresh: decompose ``query`` → retrieve → write evidence + synthesis request
      * ``--resume DIR [--synthesis FILE] [--claim-review FILE]``: reuse cached retrieval; validate when synthesis given
      * ``--validate DIR [--synthesis FILE] [--claim-review FILE]``: validate existing synthesis and re-render report
    """
    emit = _progress_printer(progress)
    if replan:
        return _replan(replan, background=background, search_terms=search_terms, sources=sources,
                       days=days, depth=depth, language=language, exclusions=exclusions,
                       progress=progress)
    if validate:
        run_dir = Path(validate)
        vplan = _load_json(run_dir / "plan.json") or {}
        if vplan.get("research_type") in ("projects", "methods"):
            return _validate_discovery_run(run_dir, synthesis_path, progress=progress)
        return _validate_and_render(validate, synthesis_path, claim_review_path=claim_review_path, progress=progress)
    if resume:
        run_dir = Path(resume)
        state = _load_json(run_dir / "state.json")
        plan = _load_json(run_dir / "plan.json") or (state or {}).get("plan")
        if not plan:
            raise ValueError(f"resume directory has no plan.json: {run_dir}")
        if plan.get("research_type") in ("projects", "methods"):
            return _validate_discovery_run(run_dir, synthesis_path, progress=progress)
        if claim_review_path or synthesis_path or (run_dir / "synthesis.json").is_file():
            return _validate_and_render(run_dir, synthesis_path, claim_review_path=claim_review_path, progress=progress)
        # Continue retrieval from the persisted plan/window/budget.
        window = plan.get("window") or (state or {}).get("window")
        limits_obj = limits or limits_for_depth(plan.get("depth", "standard"))
        return _retrieve(plan, run_dir, window, limits_obj,
                         existing_budget=(state or {}).get("budget"), progress=progress,
                         commands=commands)
    if not query:
        raise ValueError("research query must be non-empty")
    params = decompose(query, sources=sources, days=days, depth=depth, background=background,
                       language=language, exclusions=exclusions, search_terms=search_terms)
    now_utc = now or _utc_now()
    if now_utc.tzinfo is None:
        now_utc = now_utc.replace(tzinfo=timezone.utc)
    run_id = run_id or ("research-" + now_utc.strftime("%Y%m%d-%H%M%S"))
    run_dir = Path(output_dir) if output_dir else Path("runs") / run_id
    window = _window_info(now_utc, params["days"])
    limits_obj = limits_for_depth(params["depth"], overrides=limits)
    plan = {**params, "run_id": run_id, "window": window, "limits": limits_obj.__dict__}
    plan["reproduce_commands"] = [
        "air research " + json.dumps(params["query_raw"], ensure_ascii=False)
        + (f" --background {json.dumps(background, ensure_ascii=False)}" if background else "")
        + "".join(f" --search-terms {json.dumps(term, ensure_ascii=False)}"
                  for term in params.get("search_terms") or [])
        + f" --sources {','.join(params['sources'])}"
        + (f" --days {params['days']}" if params["days"] is not None else "")
        + f" --depth {params['depth']} --output-dir {run_dir} --json",
    ]
    if history_dir:
        plan["history_dir"] = str(history_dir)
        plan["reproduce_commands"][0] += f" --history {json.dumps(str(history_dir), ensure_ascii=False)}"
    if plan_only:
        intent = params.get("intent") or {}
        return {"status": "plan_only", "run_id": run_id, "run_dir": str(run_dir),
                "research_type": params["research_type"], "sources": params["sources"],
                "days": params["days"], "depth": params["depth"],
                "topic_raw": params["topic_raw"], "topic_en": params["topic_en"],
                "products": params["products"], "window": window,
                "intent": intent,
                "clarification": intent.get("clarification"),
                "plan": {k: v for k, v in params.items() if k not in ("intent",)},
                "next_step": "检查/修订意图后去掉 --plan-only 运行；可用 --replan <run_dir> 记录修订"}
    default_commands = commands
    if default_commands is None:
        source_arg = ",".join(params["sources"])
        default_commands = [
            f'air research "{params["query_raw"]}" --sources {source_arg} --days {params["days"]} --depth {params["depth"]} --output-dir {run_dir} --json',
            f"air research --resume {run_dir} --synthesis {run_dir / 'synthesis.json'} --json",
        ]
    emit(f"[research] 拆题完成：主题「{params['topic_raw']}」→ 英文检索词「{params['topic_en']}」；平台 {','.join(params['sources'])}；天数 {params['days']}；深度 {params['depth']}；产品 {','.join(params['products']) or '无'}")
    if params.get("research_type") in ("projects", "methods"):
        from .projects import LiveProjectBackend, run_project_discovery, write_discovery_outputs
        backend = discovery_backend if discovery_backend is not None else LiveProjectBackend(run_dir)
        result = run_project_discovery(plan, backend, run_dir, progress=emit,
                                       max_requests=(limits or {}).get("max_total_requests"),
                                       now=now_utc, history_dir=history_dir)
        write_discovery_outputs(plan, run_dir, result)
        _write_usage(run_dir, stage="retrieve", elapsed_s=result["budget"].get("elapsed_s") or 0.0)
        return {"status": "needs_host_synthesis", "research_type": params["research_type"],
                "run_id": run_id, "run_dir": str(run_dir),
                "synthesis_request_path": str(run_dir / "synthesis_request.json"),
                "evidence_path": str(run_dir / "evidence.json"),
                "coverage_path": str(run_dir / "coverage.json"),
                "budget_path": str(run_dir / "budget.json"),
                "history_diff_path": (str(run_dir / "history_diff.json")
                                      if (run_dir / "history_diff.json").is_file() else None),
                "counts": {"candidates": len(result["evaluations"]),
                           "recommended": len(result["recommended"]),
                           "needs_verification": len(result["needs_verification"]),
                           "insufficient": len(result["insufficient"])},
                "coverage_status": result["coverage"]["completion"]["status"],
                "gaps": result["coverage"]["gaps"],
                "next_step": f"宿主写 {run_dir / 'synthesis.json'} 后运行 air research --resume {run_dir} --synthesis {run_dir / 'synthesis.json'}"}
    return _retrieve(plan, run_dir, window, limits_obj, progress=progress, commands=default_commands)
