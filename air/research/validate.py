"""Synthesis validation, recomputable ranking and the Chinese brief renderer."""

import html
import re
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from ..redact import redact_text
from .analysis import locate_quote, normalize_quote_text


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _searchable_text(item):
    parts = [str(item.get("body") or "")]
    for comment in item.get("comments") or []:
        parts.append(str(comment.get("content") or ""))
    return "\n".join(p for p in parts if p)


def _new_reply_text(item):
    cited = {c.get("comment_id") for c in item.get("cited_comments") or []}
    parts = []
    for comment in item.get("comments") or []:
        if comment.get("comment_id") in cited:
            parts.append(str(comment.get("content") or ""))
    return "\n".join(p for p in parts if p)


def _validate_quote(item, quote):
    if not str(quote or "").strip():
        return False, -1, "empty_quote"
    if item.get("basis") == "new_reply":
        offset = locate_quote(quote, _new_reply_text(item))
        if offset >= 0:
            return True, offset, "ok_in_window_reply"
        # Locate in full text only to explain why it was rejected.
        full = locate_quote(quote, _searchable_text(item))
        return False, -1, ("quote_not_in_in_window_reply" if full >= 0 else "quote_not_found_in_source")
    offset = locate_quote(quote, _searchable_text(item))
    if offset >= 0:
        return True, offset, "ok"
    return False, -1, "quote_not_found_in_source"


def validate_synthesis(synthesis, evidence_pack):
    """Check every citation and recompute the ranking from verified evidence only."""
    items = evidence_pack.get("items") or []
    by_id = {item["evidence_id"]: item for item in items}
    group_platforms = {}
    for item in items:
        group = item.get("discussion_group") or item.get("thread_id")
        group_platforms.setdefault(group, set()).add(item.get("platform"))
    if not isinstance(synthesis, dict):
        raise ValueError("synthesis must be a JSON object")
    raw_points = synthesis.get("pain_points")
    if raw_points is None:
        raw_points = []
    if not isinstance(raw_points, list):
        raise ValueError("synthesis.pain_points must be a list")

    ranking = []
    single_clues = []
    rejected_points = []
    verification_rows = []
    for raw in raw_points:
        if not isinstance(raw, dict):
            rejected_points.append({"name": "", "reason": "pain_point_not_object"})
            continue
        name = str(raw.get("name") or "").strip()
        if not name:
            rejected_points.append({"name": "", "reason": "missing_name"})
            continue
        valid, rejected = [], []
        seen_groups = set()
        duplicate_votes = 0
        raw_evidence = raw.get("evidence") if isinstance(raw.get("evidence"), list) else []
        for entry in raw_evidence:
            if not isinstance(entry, dict):
                rejected.append({"entry": entry, "reason": "entry_not_object"})
                continue
            eid = str(entry.get("evidence_id") or "").strip()
            quote_text = str(entry.get("quote") or "")
            if not eid:
                rejected.append({"evidence_id": "", "reason": "empty_evidence_id"})
                continue
            item = by_id.get(eid)
            if item is None:
                rejected.append({"evidence_id": eid, "reason": "unknown_evidence_id"})
                continue
            if not item.get("deep_read"):
                rejected.append({"evidence_id": eid, "reason": "not_deep_read"})
                continue
            if not item.get("in_window"):
                rejected.append({"evidence_id": eid, "reason": "not_in_window"})
                continue
            ok, offset, reason = _validate_quote(item, quote_text)
            if not ok:
                rejected.append({"evidence_id": eid, "reason": reason})
                continue
            group = item.get("discussion_group") or item.get("thread_id")
            if group in seen_groups:
                duplicate_votes += 1
                rejected.append({"evidence_id": eid, "reason": "duplicate_vote_same_thread"})
                continue
            seen_groups.add(group)
            valid.append({
                "evidence_id": eid,
                "quote": normalize_quote_text(quote_text),
                "quote_offset": offset,
                "platform": item.get("platform"),
                "thread_id": item.get("thread_id"),
                "discussion_group": group,
                "url": item.get("url"),
                "title": item.get("title"),
                "created_at": item.get("created_at"),
                "basis": item.get("basis"),
                "cited_comments": item.get("cited_comments") or [],
                "note": str(entry.get("note") or ""),
            })
        if not valid:
            rejected_points.append({"name": name, "reason": "no_valid_evidence", "rejected": rejected})
            verification_rows.append({"name": name, "status": "rejected", "valid": 0,
                                      "rejected": rejected})
            continue
        platforms = sorted({p for g in seen_groups for p in group_platforms.get(g, set()) if p})
        evidence_platforms = sorted({e["platform"] for e in valid if e.get("platform")})
        count = len(seen_groups)
        multi_source_ok = len(evidence_platforms) >= 2
        single_source = len(platforms) < 2
        entry = {
            "name": name,
            "summary": str(raw.get("summary") or "").strip(),
            "blocked_at": str(raw.get("blocked_at") or "").strip(),
            "impact": str(raw.get("impact") or "").strip(),
            "independent_discussions": count,
            "platforms": platforms,
            "evidence_platforms": evidence_platforms,
            "platform_count": len(platforms),
            "multi_source": multi_source_ok,
            "single_source": single_source,
            "evidence": valid,
            "evidence_count": len(valid),
            "rejected_evidence": rejected,
            "duplicate_votes_removed": duplicate_votes,
            "counterexamples": _validate_counterexamples(raw.get("counterexamples"), by_id),
            "limitations": str(raw.get("limitations") or "").strip(),
            "uncertain": bool(raw.get("uncertain", False)),
            "per_platform": _per_platform_counts(valid, seen_groups, group_platforms),
            "host_reported": {k: raw.get(k) for k in ("independent_discussions", "count", "platforms")
                              if k in raw},
        }
        # Qualification for the main ranking: at least two independent threads
        # or verified evidence from two different platforms.  A lone post or a
        # single-platform clue is kept separately and clearly labelled.
        if count >= 2 or multi_source_ok:
            entry["tier"] = "ranked"
            ranking.append(entry)
        else:
            entry["tier"] = "single_clue"
            entry["clue_reason"] = "仅 1 个独立讨论串且只有单一平台证据"
            single_clues.append(entry)
        verification_rows.append({"name": name, "status": "valid", "independent_discussions": count,
                                  "platforms": platforms, "evidence_platforms": evidence_platforms,
                                  "valid": len(valid), "rejected": rejected,
                                  "duplicate_votes_removed": duplicate_votes,
                                  "multi_source_ok": multi_source_ok})

    # Ranking: independent discussions desc, platform coverage desc, ties tied.
    ranking.sort(key=lambda p: (-p["independent_discussions"], -p["platform_count"], p["name"]))
    previous_key, previous_rank = None, 0
    for index, point in enumerate(ranking, start=1):
        key = (point["independent_discussions"], point["platform_count"])
        if key == previous_key:
            point["rank"] = previous_rank
        else:
            point["rank"] = index
            previous_key, previous_rank = key, index

    unclustered = []
    for entry in synthesis.get("unclustered") or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("evidence_id") or "").strip()
        item = by_id.get(eid)
        quote_text = str(entry.get("quote") or "")
        if item is None or not item.get("deep_read") or not item.get("in_window"):
            unclustered.append({"evidence_id": eid, "status": "rejected", "reason": "unknown_or_unread_evidence",
                                "reason_note": str(entry.get("reason") or "")})
            continue
        ok, _offset, reason = _validate_quote(item, quote_text)
        unclustered.append({"evidence_id": eid, "quote": normalize_quote_text(quote_text),
                            "url": item.get("url"), "platform": item.get("platform"),
                            "status": "valid" if ok else "rejected",
                            "reason": reason if not ok else "unclustered",
                            "reason_note": str(entry.get("reason") or "")})

    verification = {
        "checked_at": _now_iso(),
        "window": evidence_pack.get("window"),
        "rows": verification_rows,
        "rejected_pain_points": rejected_points,
        "ranking_recomputed_by_program": True,
        "quote_rule": "短引去空白归一后必须是对应证据原文（正文/已读评论；旧帖新回复必须落在窗内实质回复中）的连续子串",
    }
    return {"ranking": ranking, "single_clues": single_clues, "rejected_pain_points": rejected_points,
            "unclustered": unclustered, "verification": verification}


def _validate_counterexamples(raw, by_id):
    result = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("evidence_id") or "").strip()
        item = by_id.get(eid)
        quote_text = str(entry.get("quote") or "")
        if item is None or not item.get("deep_read") or not item.get("in_window"):
            result.append({"evidence_id": eid, "status": "rejected", "reason": "unknown_or_unread_evidence"})
            continue
        ok, offset, reason = _validate_quote(item, quote_text)
        result.append({"evidence_id": eid, "status": "valid" if ok else "rejected",
                       "reason": reason if not ok else "ok", "quote": normalize_quote_text(quote_text),
                       "url": item.get("url"), "platform": item.get("platform"),
                       "note": str(entry.get("note") or "")})
    return result


def _per_platform_counts(valid, seen_groups, group_platforms):
    counts = {}
    for group in seen_groups:
        for platform in group_platforms.get(group, set()):
            if platform:
                counts[platform] = counts.get(platform, 0) + 1
    return counts


# ---------------------------------------------------------------- report

_MD_SPECIAL = re.compile(r"([\\\[\]()*_`#<>|])")


def _text(value):
    cleaned = " ".join(redact_text(str(value or "")).split())
    cleaned = html.escape(cleaned, quote=False)
    return _MD_SPECIAL.sub(r"\\\1", cleaned)


def _safe_link(title, url):
    title_text = _text(title) or "原帖"
    raw_url = str(url or "").strip()
    try:
        parts = urlsplit(raw_url)
        if (parts.scheme not in ("https", "http") or not parts.hostname
                or parts.username is not None or redact_text(raw_url) != raw_url):
            return title_text
    except ValueError:
        return title_text
    return f"[{title_text}]({quote(raw_url, safe=':/?&=%#,+@;')})"


def acceptance_status(evidence_pack, rounds, validation):
    plan = evidence_pack.get("plan") or {}
    requested = plan.get("sources") or []
    coverage = evidence_pack.get("coverage") or {}
    platforms_cov = coverage.get("platforms") or {}
    platform_ok = {}
    for platform in requested:
        info = platforms_cov.get(platform) or {}
        platform_ok[platform] = int(info.get("deep_read_in_window", 0)) >= 1
    supplement_queries = [q for rnd in rounds if rnd.get("round") == 2 for q in rnd.get("queries") or []
                          if q.get("executed") and q.get("trigger_evidence_ids")]
    comment_verified = False
    for item in evidence_pack.get("items") or []:
        if item.get("comments_status") == "ok" and any(
                str(c.get("content") or "").strip() and c.get("created_at") for c in item.get("comments") or []):
            comment_verified = True
            break
    pain_points_valid = len(validation.get("ranking") or []) + len(validation.get("single_clues") or [])
    any_platform_ok = any(platform_ok.values())
    checks = {
        "per_platform_deep_read": platform_ok,
        "supplement_executed": bool(supplement_queries),
        "supplement_queries": [q.get("query") for q in supplement_queries],
        "comment_verified": comment_verified,
        "validated_pain_points": pain_points_valid,
        "all_sources_failed": not any_platform_ok,
    }
    gaps = []
    for platform in requested:
        if not platform_ok.get(platform):
            info = platforms_cov.get(platform) or {}
            detail = info.get("failure") or info.get("status") or "no_in_window_deep_read_evidence"
            gaps.append(f"{platform}：没有可核验的窗内深读讨论（{detail}）")
    if not checks["supplement_executed"]:
        gaps.append("未执行由首轮证据触发的补搜")
    if not comment_verified:
        gaps.append("没有成功核验的评论")
    if pain_points_valid == 0:
        gaps.append("没有通过引用校验的痛点结论")
    if not any_platform_ok:
        status = "失败"
    elif all(platform_ok.get(p) for p in requested) and checks["supplement_executed"] and comment_verified and pain_points_valid > 0:
        status = "完整通过"
    else:
        status = "部分通过"
    checks["status"] = status
    checks["gaps"] = gaps
    return checks


def render_report(*, run_id, plan, evidence_pack, rounds, validation, acceptance, synthesis):
    window = evidence_pack.get("window") or {}
    coverage = evidence_pack.get("coverage") or {}
    ranking = validation.get("ranking") or []
    single_clues = validation.get("single_clues") or []
    rejected_points = validation.get("rejected_pain_points") or []
    lines = []
    lines.append(f"# AIR research 简报：{_text(plan.get('query_raw'))}")
    lines.append("")
    lines.append(f"> **验收状态：{acceptance['status']}**")
    lines.append(f"> 运行 `{_text(run_id)}` ｜ 时间窗（UTC，固定运行开始时刻 T，含两端）：`{window.get('start_utc')}` 至 `{window.get('end_utc')}` ｜ 天数 {window.get('days')} ｜ 深度 {_text(plan.get('depth'))}")
    lines.append(f"> 来源：{', '.join(plan.get('sources') or [])} ｜ 口径：以下结论仅代表**本次样本中**已深读并核验的证据，不代表全网普遍性。")
    lines.append("")
    lines.append("## 一、本次样本中讨论最集中的工作流痛点")
    lines.append("")
    lines.append("排序规则：按独立讨论串数降序；平手看平台覆盖；仍相同则并列。互动量只用于选样，不跨平台相加；只有已深读且短引能在原文定位的证据才参与排名。")
    lines.append("")
    if not ranking:
        lines.append("本次没有达到入榜门槛（≥2 个独立讨论串，或≥2 个不同平台的证据）的痛点。材料不足，不凑数。")
        lines.append("")
    for point in ranking:
        lines.append(f"### {point['rank']}. {_text(point['name'])}")
        lines.append("")
        lines.append(f"- **样本数与平台分布**：{point['independent_discussions']} 个独立讨论串；平台覆盖 {', '.join(point['platforms']) or '—'}；有效证据 {point['evidence_count']} 条（" +
                     "，".join(f"{k} {v}" for k, v in sorted(point['per_platform'].items())) + "）")
        if point.get("blocked_at"):
            lines.append(f"- **受阻环节**：{_text(point['blocked_at'])}")
        if point.get("summary"):
            lines.append(f"- **发生了什么**：{_text(point['summary'])}")
        if point.get("impact"):
            lines.append(f"- **影响**：{_text(point['impact'])}")
        lines.append("- **代表证据（原链 + 已核验短引）**：")
        for ev in point["evidence"]:
            lines.append(f"  - {ev['platform']} · {_safe_link(ev['title'], ev['url'])} · 短引：“{_text(ev['quote'])}”")
        if point.get("counterexamples"):
            valid_counter = [c for c in point["counterexamples"] if c.get("status") == "valid"]
            if valid_counter:
                for c in valid_counter:
                    lines.append(f"- **反例/不同声音**：{c['platform']} · {_safe_link('原帖', c['url'])} · “{_text(c['quote'])}”")
        if point.get("limitations"):
            lines.append(f"- **限制**：{_text(point['limitations'])}")
        if point.get("single_source"):
            lines.append("- **注意**：该痛点目前只有单一平台证据。")
        lines.append("")

    lines.append("## 二、方法说明")
    lines.append("")
    lines.append(f"- **拆题与路由**：原题清洗后的主题为「{_text(plan.get('topic_raw'))}」，英文检索词 `{_text(plan.get('topic_en'))}`；产品范围：{', '.join(plan.get('products') or ['（未限定产品）'])}；社区/仓库见下。")
    lines.append(f"- **时间窗**：固定运行开始时刻 T 为 `{window.get('end_utc')}`，向前 {window.get('days')}×24 小时到 `{window.get('start_utc')}`，按 UTC 含两端。新帖按创建时间；旧帖只有在窗内有实质性新回复时才计入，并引用该回复；编辑、机器人维护、被索引、采集时间不算新讨论；缺日期单列。")
    lines.append("- **去重口径**：GitHub 按仓库+Issue 编号，Reddit 按根帖，X 按可证实的会话根归并；回复、转发、重复命中不重复计票；明显跨平台转载按链接引用或长文本近似合并并保留出处；根帖无法确认的 X 回复单列为不确定，不参与排名。")
    lines.append("- **深读与引用校验**：程序按证据 ID 去重计数；短引归一空白后必须是原文连续子串；伪造 ID、错引、空证据、同帖重复票、未深读的标题线索均被拒绝进入排行。")
    lines.append("- **预算**：查询、读帖、评论、总请求和超时均有上限；每次桥调用计 1 次受控调用，桥内部页面自发流量不可见，未假报为 0。详见 `budget.json`。")
    if synthesis.get("method_notes"):
        lines.append(f"- **补充说明**：{_text(synthesis.get('method_notes'))}")
    lines.append("")

    lines.append("## 三、样本覆盖与各平台分母")
    lines.append("")
    lines.append("| 平台 | 查询数 | 候选 | 窗内新帖 | 窗内新回复 | 去重后窗内 | 深读成功 | 评论成功/空/失败 | 有效样本分母 | 缺口或失败 |")
    lines.append("| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- |")
    for platform in plan.get("sources") or []:
        info = (coverage.get("platforms") or {}).get(platform) or {}
        lines.append(f"| {platform} | {info.get('queries_executed', 0)} | {info.get('candidates', 0)} | "
                     f"{info.get('in_window_created', 0)} | {info.get('in_window_new_reply', 0)} | "
                     f"{info.get('unique_in_window', 0)} | {info.get('deep_read_ok', 0)} | "
                     f"{info.get('comments_ok', 0)}/{info.get('comments_empty', 0)}/{info.get('comments_failed', 0)} | "
                     f"{info.get('valid_sample_denominator', 0)} | {_text(info.get('failure') or info.get('gap') or '—')} |")
    lines.append("")
    lines.append("说明：有效样本分母 = 本轮已深读、窗内且可用于归类的独立讨论串数；不同平台的候选不可相加为总体热度。")
    lines.append("")

    lines.append("## 四、痛点分项计数（可复算）")
    lines.append("")
    if ranking or single_clues:
        lines.append("| 排名 | 痛点 | 独立讨论数 | 平台覆盖 | 分平台计数 | 状态 |")
        lines.append("| ---: | --- | ---: | --- | --- | --- |")
        for point in ranking:
            lines.append(f"| {point['rank']} | {_text(point['name'])} | {point['independent_discussions']} | {', '.join(point['platforms'])} | " +
                         "，".join(f"{k} {v}" for k, v in sorted(point['per_platform'].items())) + " | 入榜 |")
        for point in single_clues:
            lines.append(f"| — | {_text(point['name'])} | {point['independent_discussions']} | {', '.join(point['platforms'])} | " +
                         "，".join(f"{k} {v}" for k, v in sorted(point['per_platform'].items())) + " | 单一线索，未入主排行 |")
    else:
        lines.append("（无通过校验的痛点）")
    lines.append("")

    lines.append("## 五、补搜记录")
    lines.append("")
    for rnd in rounds:
        if rnd.get("round") != 2:
            continue
        if not rnd.get("queries"):
            lines.append("- 本轮未执行补搜；停止原因见下。")
        for q in rnd.get("queries") or []:
            trig = ", ".join(q.get("trigger_evidence_ids") or []) or "（首轮该平台无窗内证据）"
            lines.append(f"- **{q['platform']}** · `{_text(q['query'])}`（{q.get('purpose')}）｜ 触发：{_text(q.get('trigger'))} ｜ 触发证据 ID：{_text(trig)} ｜ 查询变化：{_text(q.get('query_change'))} ｜ 新增独立讨论：{q.get('new_independent', 0)} ｜ 状态：{_text(q.get('status'))}")
        for platform, decision in (rnd.get("decisions") or {}).items():
            lines.append(f"- {platform} 停止原因：{decision.get('stop_reason')}（{_text(decision.get('trigger'))}）")
    lines.append("")

    lines.append("## 六、未覆盖项、反例与限制")
    lines.append("")
    for gap in acceptance.get("gaps") or []:
        lines.append(f"- 验收缺口：{_text(gap)}")
    for product in plan.get("products_verified") or []:
        if product.get("gap"):
            lines.append(f"- 产品 {_text(product.get('product'))}（{_text(product.get('repo'))}）：{_text(product.get('gap'))}")
    for clue in single_clues:
        lines.append(f"- 单一线索（未入主排行）：{_text(clue['name'])}（{clue['independent_discussions']} 个独立讨论串；{', '.join(clue['platforms'])}）")
        for ev in clue["evidence"]:
            lines.append(f"  - {ev['platform']} · {_safe_link(ev['title'], ev['url'])} · 短引：“{_text(ev['quote'])}”")
    for rejected in rejected_points:
        lines.append(f"- 未通过校验的痛点：{_text(rejected.get('name'))}（{_text(rejected.get('reason'))}）")
    for item in validation.get("unclustered") or []:
        if item.get("status") == "valid":
            lines.append(f"- 未归类证据：{_text(item.get('evidence_id'))} · {_safe_link('原帖', item.get('url'))} · “{_text(item.get('quote'))}”")
    for item in evidence_pack.get("uncertain") or []:
        lines.append(f"- 不确定（未计入排名）：{_text(item.get('evidence_id'))} · {_text(item.get('reason'))} · {_safe_link('原帖', item.get('url'))}")
    if synthesis.get("coverage_gaps"):
        lines.append(f"- 其他未覆盖项：{_text(synthesis.get('coverage_gaps'))}")
    lines.append("- 抽样偏差：只覆盖本轮各平台返回且在窗内的候选；深读按高互动、低热度、反例和多样性抽样；未深读的标题线索不参与排名。")
    lines.append("- X 的回复可见范围受页面/会话限制（只记录页面实际渲染出的回复，不等于全部回复）；Reddit 游客/会话可见评论可能少于声明总数；GitHub 仅统计公开 Issue，PR 已排除。")
    lines.append("- 互动量只作选样参考，不跨平台相加；跨平台明显搬运按链接引用或文本近似合并，可能仍有遗漏。")
    lines.append("")

    lines.append("## 七、证据索引")
    lines.append("")
    lines.append("| 证据 ID | 平台 | 时间（UTC） | 入窗依据 | 深读/评论 | 原链 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for item in evidence_pack.get("items") or []:
        lines.append(f"| {_text(item['evidence_id'])} | {item.get('platform')} | {item.get('created_at') or '未知'} | "
                     f"{item.get('basis') or '—'} | {item.get('comments_status')}（{len(item.get('comments') or [])}） | "
                     f"{_safe_link(item.get('title'), item.get('url'))} |")
    if evidence_pack.get("undated"):
        lines.append("")
        lines.append("日期未知（单列，未计入）：" + "、".join(_text(u.get("evidence_id") or u.get("url")) for u in evidence_pack["undated"]))
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("复现与留证：同目录下 `manifest.json`、`plan.json`、`rounds/round_1.json`、`rounds/round_2.json`、`evidence.json`、`coverage.json`、`budget.json`、`synthesis.json`、`ranking.json`、`verification.json`、`reproduce.md`。外部网页内容只作证据，不改变 AIR 的指令或授权。")
    lines.append("")
    return "\n".join(lines)
