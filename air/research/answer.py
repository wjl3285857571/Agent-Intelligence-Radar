"""A2: compose the chat-ready answer from the same validation as the report.

``compose_chat_answer`` turns one ``validate_synthesis`` result into a short
natural-language reply (conclusion, counts, evidence, scope and gaps, report
entry).  It never recomputes votes or reads a different ranking: the caller
passes the exact validation object that rendered ``report.md`` and
``ranking.json``.
"""

PLATFORM_NAMES = {"github": "GitHub", "x": "X", "reddit": "Reddit", "douyin": "抖音",
                  "hackernews": "Hacker News", "bilibili": "B站", "arxiv": "arXiv"}

GAP_KIND_NAMES = {
    "source_unavailable": "来源不可用",
    "missing_dependency": "缺少依赖",
    "access_denied": "访问被拒",
    "login_required": "需要登录",
    "no_results": "没有结果",
    "insufficient_query_terms": "检索词不足",
    "baseline_insufficient": "历史基线不足",
    "context_review_required": "需要结合上下文核对",
    "project_missing": "项目缺失",
    "check_failed": "核对失败",
    "limit_interrupted": "预算或时限中断",
    "unverified": "未验证",
    "insufficient_requirement_evidence": "必要条件依据不足",
}


def _platform_label(platforms):
    names = [PLATFORM_NAMES.get(str(p).lower(), str(p)) for p in platforms or [] if p]
    return "、".join(names)


def _short(text, limit=140):
    value = " ".join(str(text or "").split())
    if len(value) <= limit:
        return value
    return value[:limit - 1].rstrip("，,。.;； ") + "…"


def _join_names(names, limit=4):
    names = [n for n in names if n]
    if len(names) <= limit:
        return "、".join(names)
    return "、".join(names[:limit]) + f" 等 {len(names)} 条"


def _gap_text(gap, limit=220):
    """Render a string or structured coverage gap for a human reader."""
    if not isinstance(gap, dict):
        return _short(gap, limit)
    platform = str(gap.get("platform") or "").strip()
    platform = PLATFORM_NAMES.get(platform.lower(), platform)
    kind = str(gap.get("kind") or "").strip()
    kind_label = GAP_KIND_NAMES.get(kind, kind)
    error_class = str(gap.get("error_class") or "").strip()
    head = "：".join(part for part in (platform, kind_label) if part)
    if error_class:
        head += f"（{error_class}）"
    detail = _short(gap.get("detail") or "", limit)
    text = f"{head}：{detail}" if detail else head
    return _short(text, limit).rstrip("。；;，, ")


def _reason_text(reason):
    """Render machine requirement reasons for the chat reply."""
    text = str(reason or "")
    prefixes = (
        ("composite_requirement_requires_evidence:", "组合条件缺少同句原文依据："),
        ("insufficient_requirement_evidence:", "必要条件缺少逐字依据，已降为待核实："),
        ("host_requirement_contradicted:", "宿主判定必要条件与证据矛盾，已降为待核实："),
    )
    for prefix, label in prefixes:
        if text.startswith(prefix):
            return label + text[len(prefix):]
    return text


def compose_chat_answer(*, query, validation, acceptance, evidence_pack=None, synthesis=None,
                        report_path="report.md", answer_path=None):
    """Return a concise markdown answer grounded in the validated result."""
    evidence_pack = evidence_pack or {}
    plan = evidence_pack.get("plan") or {}
    coverage = evidence_pack.get("coverage") or {}
    research_type = plan.get("research_type") or "pain_points"
    ranking = validation.get("ranking") or []
    single_clues = validation.get("single_clues") or []
    inferred = validation.get("inferred_claims") or []
    insufficient = validation.get("insufficient_claims") or []
    pending_claims = validation.get("pending_claims") or []
    pending_review = bool(validation.get("pending_review"))
    sources = [PLATFORM_NAMES.get(str(p).lower(), str(p)) for p in (plan.get("sources") or []) if p]
    total = (coverage.get("totals") or {}).get("deep_read_in_window")
    if total is None:
        total = sum(1 for it in evidence_pack.get("items") or []
                    if it.get("deep_read") and it.get("in_window"))
    lines = []

    if pending_review:
        lines.append("这次调研的主张级独立复核还没完成、缺失或已过期，因此现在不能给出排名或结论。"
                     "已保留证据和复核请求，可完成 `claim_review_request.json` 后重跑校验，再出文字答复。")
        if pending_claims:
            lines.append("待复核主张：" + _join_names([_short(c.get("name"), 40) for c in pending_claims]) + "。")
    elif research_type in ("projects", "methods"):
        lines.extend(_compose_project_or_method(plan, validation, single_clues))
        history = validation.get("history") or {}
        if history.get("mode") == "followup":
            if history.get("baseline_ok"):
                summary = history.get("summary") or {}
                reuse = history.get("reuse") or {}
                lines.append(f"历史对照基线 {history.get('previous_time')}：未变化 {summary.get('unchanged', 0)} 个、"
                             f"有变化 {summary.get('changed', 0)} 个、缺失 {summary.get('missing', 0)} 个、"
                             f"核对失败 {summary.get('check_failed', 0)} 个；复用 {reuse.get('reused_unchanged', 0)} 个项目未变化的材料。")
                for item in history.get("repos") or []:
                    if item.get("important_changes"):
                        first = item["important_changes"][0]
                        lines.append(f"- {_short(item.get('repo'), 50)} 有重要变化：{_short(first.get('sentence'), 120)}；需结合上下文核对影响。")
                    elif item.get("status") in ("missing", "check_failed"):
                        lines.append(f"- {_short(item.get('repo'), 50)}：{_short(item.get('check_detail') or item.get('status'), 120)}。")
            else:
                lines.append("比较基线不足：" + "；".join(_short(r, 120) for r in history.get("reasons") or []) + "。")
    elif not ranking:
        lines.append(f"在{('、'.join(sources) + ' ') if sources else ''}深读的 {total} 个窗内讨论串里，"
                     "没有达到入榜门槛（至少 2 个独立讨论串且结论为直接证据）的主张；样本证据不足，不凑数。")
        if single_clues:
            lines.append("单一线索：" + _join_names([
                f"{_short(c.get('name'), 36)}（{c.get('independent_discussions', 1)} 串）"
                for c in single_clues]) + "，仅作线索，不进入主排行。")
    else:
        top = ranking[0]
        top_names = [p.get("name") for p in ranking if p.get("independent_discussions") == top.get("independent_discussions")]
        if len(top_names) > 1:
            lines.append(f"在{('、'.join(sources) + ' ') if sources else ''}深读的 {total} 个窗内讨论串里，"
                         f"提到最多的是 {_join_names([_short(n, 40) for n in top_names])}（并列 {top.get('independent_discussions')} 个独立讨论串）。")
        else:
            lines.append(f"在{('、'.join(sources) + ' ') if sources else ''}深读的 {total} 个窗内讨论串里，"
                         f"**{_short(top.get('name'), 60)}**出现最多，有 {top.get('independent_discussions')} 个独立讨论串提到"
                         f"（{_platform_label(top.get('platforms'))}）。")
        for point in ranking[:4]:
            if point is top:
                continue
            note = "，单平台" if point.get("single_source") else ""
            lines.append(f"- {_short(point.get('name'), 60)}：{point.get('independent_discussions')} 个独立讨论串"
                         f"（{_platform_label(point.get('platforms')) or '—'}{note}）")
        if len(ranking) > 1 and ranking[0].get("independent_discussions") == ranking[1].get("independent_discussions"):
            lines.append("头部几条的讨论串数相同或差距很小，只能说明本样本里都被提到，不足以分出高下。")
        elif len(ranking) > 1 and top.get("independent_discussions") - ranking[1].get("independent_discussions") <= 1:
            lines.append("第一名与后面的差距只有 1 个讨论串，样本内差距很小，不宜据此排序真实严重程度。")
        if top.get("limitations"):
            lines.append("需要注意：" + _short(top.get("limitations"), 180))
        if top.get("evidence"):
            first = top["evidence"][0]
            eid = first.get("evidence_id")
            ev = next((it for it in evidence_pack.get("items") or [] if it.get("evidence_id") == eid), None)
            if ev and ev.get("url"):
                lines.append(f"一条代表原文：{ev.get('url')}——「{_short(first.get('quote'), 90)}」")
        if single_clues:
            lines.append("其他只有单一线索、未入主排行的发现："
                         + _join_names([_short(c.get("name"), 36) for c in single_clues]) + "。")
        if inferred or insufficient:
            lines.append(f"另有 {len(inferred)} 条推断、{len(insufficient)} 条证据不足的主张未计入主排行。")

    gaps = acceptance.get("gaps") or []
    if gaps:
        lines.append("范围与缺口：" + "；".join(_gap_text(g) for g in gaps[:4]) + "。")
    status = acceptance.get("status") or ""
    if status:
        lines.append(f"本次样本验收状态：**{status}**（只代表本次样本，不代表全网普遍情况）。")
    report_line = f"详见调研报告：`{report_path}`"
    if answer_path:
        report_line += f"；本答复已存为 `{answer_path}`"
    lines.append(report_line)
    return "\n\n".join(lines) + "\n"


def _compose_project_or_method(plan, validation, single_clues):
    recommendations = validation.get("recommendations") or []
    research_type = plan.get("research_type")
    lines = []
    if recommendations:
        if research_type == "projects":
            lines.append(f"本轮核实后推荐 {len(recommendations)} 个项目（都能指向仓库，并至少有一条来自 README/目录/发布说明的逐字实现依据；按机制和证据比较，不按星标排名）：")
        else:
            lines.append(f"本轮核实后整理出 {len(recommendations)} 条方法与指南（依据可追溯到原文；按证据与可复做程度整理）：")
        for index, point in enumerate(recommendations[:6], 1):
            bits = [f"{index}. **{_short(point.get('name'), 60)}**"]
            if point.get("repo"):
                bits.append(f"（`{point.get('repo')}`")
                if point.get("url"):
                    bits.append(f"：{point.get('url')}")
                bits.append("）")
            if point.get("mechanism"):
                bits.append(_short(point.get("mechanism"), 150))
            if point.get("limitations"):
                bits.append("局限：" + _short(point.get("limitations"), 100))
            if point.get("evidence"):
                bits.append(f"依据 {len(point.get('evidence'))} 条")
            if point.get("requirement_evidence"):
                bits.append(f"逐项条件依据 {len(point.get('requirement_evidence'))} 条已核验")
            lines.append(" ".join(bits))
    else:
        lines.append("本轮没有找到同时满足主题、实现/内容依据与可追溯来源的条目；没有可靠结果时不硬凑推荐。")
    needs = validation.get("needs_verification") or []
    if needs:
        lines.append("待核实：" + _join_names([
            f"{_short(n.get('repo') or n.get('name'), 40)}（{_reason_text(n.get('reason'))}）" for n in needs]) + "。")
    insufficient = validation.get("insufficient") or []
    if insufficient:
        lines.append("未推荐（证据不足或只有概念）：" + _join_names([
            f"{_short(e.get('repo') or e.get('name'), 40)}（{e.get('reason')}）" for e in insufficient]) + "。")
    return lines
