"""Claim-level validation, recomputable ranking and the Chinese brief renderer.

Two different things are kept apart on purpose:

* the program verifies evidence identity, deep-read/window status, verbatim
  quote location, review binding hashes, duplicate votes and counting;
* a reviewer (host model or human) decides whether a quote directly supports a
  claim, is a counterexample, is only background or is insufficient.  The
  program never claims to have proved that semantic judgment.
"""

import html
import re
from datetime import datetime, timezone
from urllib.parse import quote, urlsplit

from ..redact import redact_text
from .analysis import normalize_quote_text, parse_ts
from .review import (COMMENT_WINDOW_REASONS, CONCLUSION_STRENGTHS, IMPACT_STRENGTHS, VERDICTS,
                     build_review_request,
                     claim_candidates, claim_hash, claim_id_for, context_hash,
                     locate_with_context, match_claim_assessment, match_review_record,
                     quote_hash, source_hash, validate_review_record)


def _now_iso():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _validate_unclustered(raw, by_id, window=None):
    result = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            continue
        eid = str(entry.get("evidence_id") or "").strip()
        item = by_id.get(eid)
        quote_text = str(entry.get("quote") or "")
        if item is None or not item.get("deep_read") or not item.get("in_window"):
            result.append({"evidence_id": eid, "status": "rejected", "reason": "unknown_or_unread_evidence",
                           "reason_note": str(entry.get("reason") or "")})
            continue
        ok, _location, _offset, _context, reason = locate_with_context(item, quote_text, window=window)
        result.append({"evidence_id": eid, "quote": normalize_quote_text(quote_text),
                       "url": item.get("url"), "platform": item.get("platform"),
                       "status": "valid" if ok else "rejected",
                       "reason": reason if not ok else "unclustered",
                       "reason_note": str(entry.get("reason") or "")})
    return result


def _pending_validation(synthesis, evidence_pack, review_request, unclustered):
    pending_claims = []
    for index, raw in enumerate(synthesis.get("pain_points") or []):
        if not isinstance(raw, dict):
            continue
        candidates = claim_candidates(raw)
        pending_claims.append({
            "claim_id": claim_id_for(raw, index), "name": str(raw.get("name") or "").strip(),
            "summary": str(raw.get("summary") or "").strip(),
            "blocked_at": str(raw.get("blocked_at") or "").strip(),
            "impact": str(raw.get("impact") or "").strip(),
            "limitations": str(raw.get("limitations") or "").strip(),
            "candidate_count": len(candidates),
            "candidates": [{"evidence_id": c["evidence_id"], "quote": c["quote"]} for c in candidates],
            "tier": "pending_review",
        })
    verification = {
        "checked_at": _now_iso(), "window": evidence_pack.get("window"), "rows": [],
        "rejected_pain_points": [], "pending_review": True, "review_issues": [
            {"type": "claim_review_missing",
             "detail": "缺少主张级复核记录 claim_review.json；候选不计票，状态为待复核"}],
        "citation_issues": [], "orphan_reviews": [],
        "semantic_judgment_source": None,
        "ranking_recomputed_by_program": False,
        "quote_rule": "短引去空白归一后必须是对应证据原文（正文/已读评论）的连续子串；评论必须独立通过固定时间窗校验（UTC 含两端，缺时间/窗外不计票）；旧帖新回复仍只允许落在窗内实质回复中",
        "review_binding_rule": "复核记录必须绑定确切主张（claim_hash）、证据 ID、引文（quote_hash）、来源内容（source_hash）与引用上下文（context_hash + location）；同一候选出现互相冲突的有效复核、或同一主张出现冲突的结论/影响强度时，冲突票不计且该主张标待复核；完全相同记录只计一次；仅 direct_support 计票",
    }
    return {
        "schema": "air.research.validation.v2", "ranking": [], "single_clues": [],
        "inferred_claims": [], "insufficient_claims": [], "pending_claims": pending_claims,
        "rejected_pain_points": [], "unclustered": unclustered, "all_claims": pending_claims,
        "pending_review": True, "review_issues": verification["review_issues"],
        "citation_issues": [], "orphan_reviews": [], "review_request": review_request,
        "verification": verification,
    }


def validate_synthesis(synthesis, evidence_pack, claim_review=None):
    """Validate citations and claim-level review bindings, then recompute ranking.

    Without ``claim_review`` the old synthesis format stays readable, but no
    vote is counted: the result is explicitly ``pending_review``.
    """
    items = evidence_pack.get("items") or []
    by_id = {item["evidence_id"]: item for item in items}
    if not isinstance(synthesis, dict):
        raise ValueError("synthesis must be a JSON object")
    raw_points = synthesis.get("pain_points")
    if raw_points is None:
        raw_points = []
    if not isinstance(raw_points, list):
        raise ValueError("synthesis.pain_points must be a list")
    review_request = build_review_request(synthesis, evidence_pack)
    window = evidence_pack.get("window")
    unclustered = _validate_unclustered(synthesis.get("unclustered"), by_id, window=window)
    if claim_review is None:
        return _pending_validation(synthesis, evidence_pack, review_request, unclustered)
    if not isinstance(claim_review, dict):
        raise ValueError("claim_review must be a JSON object")
    reviews = claim_review.get("reviews") if isinstance(claim_review.get("reviews"), list) else []
    assessments = claim_review.get("claim_assessments") if isinstance(claim_review.get("claim_assessments"), list) else []

    buckets = {key: [] for key in ("ranked", "single_clue", "inferred", "insufficient", "pending_review")}
    all_claims = []
    rejected_pain_points = []
    verification_rows = []
    review_issues = []
    citation_issues = []
    orphan_reviews = []
    matched_review_ids = set()
    reviewed_verdict_counts = {v: 0 for v in VERDICTS}
    for index, raw in enumerate(raw_points):
        if not isinstance(raw, dict):
            rejected_pain_points.append({"claim_id": f"c{index + 1}", "name": "", "reason": "pain_point_not_object"})
            continue
        name = str(raw.get("name") or "").strip()
        cid = claim_id_for(raw, index)
        if not name:
            rejected_pain_points.append({"claim_id": cid, "name": "", "reason": "missing_name"})
            continue
        ch = claim_hash(raw)
        assessment, assessment_issue, assessment_detail = match_claim_assessment(
            assessments, claim_id=cid, claim_hash_value=ch)
        if assessment_issue:
            issue_entry = {"type": assessment_issue, "claim_id": cid, "claim": name}
            issue_entry.update(assessment_detail)
            review_issues.append(issue_entry)
        candidates = claim_candidates(raw)
        direct_entries, counter_entries, background_entries, insufficient_entries = [], [], [], []
        rejected_evidence, duplicate_removed = [], []
        seen_groups = set()
        claim_pending = bool(assessment_issue)
        for candidate in candidates:
            eid = candidate["evidence_id"]
            quote_text = candidate["quote"]
            if not eid:
                rejected_evidence.append({"evidence_id": "", "reason": "empty_evidence_id"})
                claim_pending = True
                continue
            item = by_id.get(eid)
            if item is None:
                rejected_evidence.append({"evidence_id": eid, "reason": "unknown_evidence_id"})
                citation_issues.append({"claim_id": cid, "evidence_id": eid, "reason": "unknown_evidence_id"})
                claim_pending = True
                continue
            if not item.get("deep_read"):
                rejected_evidence.append({"evidence_id": eid, "reason": "not_deep_read"})
                citation_issues.append({"claim_id": cid, "evidence_id": eid, "reason": "not_deep_read"})
                claim_pending = True
                continue
            if not item.get("in_window"):
                rejected_evidence.append({"evidence_id": eid, "reason": "not_in_window"})
                citation_issues.append({"claim_id": cid, "evidence_id": eid, "reason": "not_in_window"})
                claim_pending = True
                continue
            ok, location, offset, context, reason = locate_with_context(item, quote_text, window=window)
            if not ok:
                rejected_evidence.append({"evidence_id": eid, "reason": reason})
                citation_issues.append({"claim_id": cid, "evidence_id": eid, "reason": reason})
                if reason not in COMMENT_WINDOW_REASONS:
                    claim_pending = True
                continue
            qh, sh, ctxh = quote_hash(quote_text), source_hash(item), context_hash(context)
            record, issue, issue_detail = match_review_record(
                reviews, claim_id=cid, claim_hash_value=ch, evidence_id=eid,
                quote_hash_value=qh, source_hash_value=sh, context_hash_value=ctxh, location=location)
            if record is None:
                rejected_evidence.append({"evidence_id": eid, "reason": issue})
                issue_entry = {"type": issue, "claim_id": cid, "evidence_id": eid, "claim": name}
                issue_entry.update(issue_detail)
                review_issues.append(issue_entry)
                claim_pending = True
                continue
            record_issue = validate_review_record(record)
            if record_issue:
                rejected_evidence.append({"evidence_id": eid, "reason": record_issue})
                review_issues.append({"type": record_issue, "claim_id": cid, "evidence_id": eid, "claim": name})
                claim_pending = True
                continue
            matched_review_ids.add((cid, eid, qh, sh, ctxh, location))
            entry = {
                "evidence_id": eid, "quote": normalize_quote_text(quote_text), "quote_offset": offset,
                "location": location, "context": context,
                "platform": item.get("platform"), "thread_id": item.get("thread_id"),
                "discussion_group": item.get("discussion_group") or item.get("thread_id"),
                "url": item.get("url"), "title": item.get("title"), "created_at": item.get("created_at"),
                "basis": item.get("basis"), "cited_comments": item.get("cited_comments") or [],
                "verdict": record.get("verdict"),
                "what_it_proves": str(record.get("what_it_proves") or "").strip(),
                "what_it_cannot_prove": str(record.get("what_it_cannot_prove") or "").strip(),
                "rationale": str(record.get("rationale") or "").strip(),
                "reviewer": claim_review.get("reviewer"), "reviewed_at": claim_review.get("reviewed_at"),
            }
            verdict = entry["verdict"]
            reviewed_verdict_counts[verdict] = reviewed_verdict_counts.get(verdict, 0) + 1
            if verdict == "direct_support":
                group = entry["discussion_group"]
                if group in seen_groups:
                    duplicate_removed.append(entry)
                    rejected_evidence.append({"evidence_id": eid, "reason": "duplicate_vote_same_thread"})
                else:
                    seen_groups.add(group)
                    direct_entries.append(entry)
            elif verdict == "counterexample":
                counter_entries.append(entry)
            elif verdict == "background_only":
                background_entries.append(entry)
            elif verdict == "insufficient_evidence":
                insufficient_entries.append(entry)

        evidence_platforms = sorted({e["platform"] for e in direct_entries if e.get("platform")})
        per_platform = {}
        for e in direct_entries:
            platform = e.get("platform") or "unknown"
            per_platform[platform] = per_platform.get(platform, 0) + 1
        count = len(seen_groups)
        multi_source = len(evidence_platforms) >= 2
        single_source = len(evidence_platforms) < 2
        conclusion_strength = assessment.get("conclusion") if assessment else None
        impact_strength = assessment.get("impact") if assessment else None
        entry = {
            "claim_id": cid, "name": name,
            "summary": str(raw.get("summary") or "").strip(),
            "blocked_at": str(raw.get("blocked_at") or "").strip(),
            "impact": str(raw.get("impact") or "").strip(),
            "limitations": str(raw.get("limitations") or "").strip(),
            "independent_discussions": count, "platforms": evidence_platforms,
            "evidence_platforms": evidence_platforms, "platform_count": len(evidence_platforms),
            "multi_source": multi_source, "single_source": single_source,
            "evidence": direct_entries, "evidence_count": len(direct_entries),
            "counterexamples": counter_entries, "background": background_entries,
            "insufficient": insufficient_entries, "duplicate_votes": duplicate_removed,
            "rejected_evidence": rejected_evidence, "duplicate_votes_removed": len(duplicate_removed),
            "per_platform": per_platform, "conclusion_strength": conclusion_strength,
            "conclusion_basis": str(assessment.get("conclusion_basis") or "").strip() if assessment else "",
            "impact_strength": impact_strength,
            "impact_basis": str(assessment.get("impact_basis") or "").strip() if assessment else "",
            "pending": claim_pending,
            "host_reported": {k: raw.get(k) for k in ("independent_discussions", "count", "platforms")
                              if k in raw},
        }
        if claim_pending:
            tier = "pending_review"
        elif conclusion_strength == "inferred":
            tier = "inferred"
        elif conclusion_strength == "insufficient":
            tier = "insufficient"
        elif count >= 2:
            tier = "ranked"
        elif count == 1:
            tier = "single_clue"
        else:
            tier = "insufficient"
        entry["tier"] = tier
        buckets[tier].append(entry)
        all_claims.append(entry)
        verification_rows.append({
            "claim_id": cid, "name": name, "status": tier,
            "independent_discussions": count, "platforms": evidence_platforms,
            "evidence_platforms": evidence_platforms, "valid": len(direct_entries),
            "rejected": rejected_evidence, "duplicate_votes_removed": len(duplicate_removed),
            "multi_source_ok": multi_source, "single_source": single_source,
            "conclusion_strength": conclusion_strength, "impact_strength": impact_strength,
            "pending": claim_pending, "counterexamples": len(counter_entries),
            "background": len(background_entries), "insufficient": len(insufficient_entries),
        })

    # Orphan review records: reviews not matched to any current candidate.
    for record in reviews:
        if not isinstance(record, dict):
            continue
        key = (str(record.get("claim_id") or ""), str(record.get("evidence_id") or ""),
               str(record.get("quote_hash") or ""), str(record.get("source_hash") or ""),
               str(record.get("context_hash") or ""), str(record.get("location") or ""))
        if key not in matched_review_ids:
            orphan_reviews.append({"claim_id": key[0], "evidence_id": key[1], "location": key[5],
                                   "reason": "review_record_not_matched_to_current_candidate"})

    ranking = buckets["ranked"]
    ranking.sort(key=lambda p: (-p["independent_discussions"], -p["platform_count"], p["name"]))
    previous_key, previous_rank = None, 0
    for index, point in enumerate(ranking, start=1):
        key = (point["independent_discussions"], point["platform_count"])
        if key == previous_key:
            point["rank"] = previous_rank
        else:
            point["rank"] = index
            previous_key, previous_rank = key, index

    pending_review = bool(review_issues) or bool(buckets["pending_review"])
    verdict_counts = {v: 0 for v in VERDICTS}
    for claim in all_claims:
        verdict_counts["direct_support"] += len(claim["evidence"])
        verdict_counts["counterexample"] += len(claim["counterexamples"])
        verdict_counts["background_only"] += len(claim["background"])
        verdict_counts["insufficient_evidence"] += len(claim["insufficient"])
    verification = {
        "checked_at": _now_iso(), "window": evidence_pack.get("window"), "rows": verification_rows,
        "rejected_pain_points": rejected_pain_points, "pending_review": pending_review,
        "review_issues": review_issues, "citation_issues": citation_issues,
        "orphan_reviews": orphan_reviews,
        "semantic_judgment_source": "reviewer (host model or human) — not proven by program",
        "verdict_counts": verdict_counts,
        "reviewed_verdict_counts": reviewed_verdict_counts,
        "ranking_recomputed_by_program": True,
        "quote_rule": "短引去空白归一后必须是对应证据原文（正文/已读评论）的连续子串；评论必须独立通过固定时间窗校验（UTC 含两端，缺时间/窗外不计票）；旧帖新回复仍只允许落在窗内实质回复中",
        "review_binding_rule": "复核记录必须绑定确切主张（claim_hash）、证据 ID、引文（quote_hash）、来源内容（source_hash）与引用上下文（context_hash + location）；同一候选出现互相冲突的有效复核、或同一主张出现冲突的结论/影响强度时，冲突票不计且该主张标待复核；完全相同记录只计一次；仅 direct_support 计票",
        "program_cannot_judge": "程序不判断语义：否定、同词异义、转述、无关真引、观点真伪均依赖复核者判断；程序只校验绑定、原文定位、时间窗、去重与计数。",
    }
    return {
        "schema": "air.research.validation.v2", "ranking": ranking,
        "single_clues": buckets["single_clue"], "inferred_claims": buckets["inferred"],
        "insufficient_claims": buckets["insufficient"], "pending_claims": buckets["pending_review"],
        "rejected_pain_points": rejected_pain_points, "unclustered": unclustered,
        "all_claims": all_claims, "pending_review": pending_review,
        "review_issues": review_issues, "citation_issues": citation_issues,
        "orphan_reviews": orphan_reviews, "review_request": review_request,
        "verification": verification,
    }


# ---------------------------------------------------------------- report

_MD_SPECIAL = re.compile(r"([\\\[\]()*_`#<>|])")


def _text(value):
    cleaned = " ".join(redact_text(str(value or "")).split())
    cleaned = html.escape(cleaned, quote=False)
    cleaned = _MD_SPECIAL.sub(r"\\\1", cleaned)
    return re.sub(r"(?i)\b(javascript|vbscript|data):", r"\1\\:", cleaned)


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
    window = evidence_pack.get("window") or {}
    window_start = parse_ts(window.get("start_utc"))
    window_end = parse_ts(window.get("end_utc"))
    if window_start is not None and window_end is not None:
        for item in evidence_pack.get("items") or []:
            if item.get("comments_status") != "ok":
                continue
            for comment in item.get("comments") or []:
                stamp = parse_ts(comment.get("created_at"))
                if (str(comment.get("content") or "").strip() and stamp is not None
                        and window_start <= stamp <= window_end):
                    comment_verified = True
                    break
            if comment_verified:
                break
    ranking = validation.get("ranking") or []
    pending_review = bool(validation.get("pending_review"))
    review_issues = validation.get("review_issues") or []
    citation_issues = validation.get("citation_issues") or []
    any_platform_ok = any(platform_ok.values())
    checks = {
        "per_platform_deep_read": platform_ok,
        "supplement_executed": bool(supplement_queries),
        "supplement_queries": [q.get("query") for q in supplement_queries],
        "comment_verified": comment_verified,
        "validated_pain_points": len(ranking) + len(validation.get("single_clues") or []),
        "ranked_claims": len(ranking),
        "single_clues": len(validation.get("single_clues") or []),
        "pending_review": pending_review,
        "review_issues_count": len(review_issues),
        "citation_issues_count": len(citation_issues),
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
    if pending_review:
        kinds = sorted({str(i.get("type") or "review_issue") for i in review_issues})
        gaps.append("主张级复核未完成、缺失或已过期（" + ", ".join(kinds[:8]) + "）；待复核/过期条目不参与排名，当前不能视为完整通过")
    if citation_issues:
        gaps.append(f"存在 {len(citation_issues)} 条不可定位或无效引用，未计票")
    if len(ranking) == 0:
        gaps.append("没有通过复核且达到入榜门槛（≥2 个独立讨论串、结论为直接证据）的主排行主张；单一线索与推断不充主排行")
    if not any_platform_ok and len(ranking) == 0:
        status = "失败"
    elif pending_review:
        status = "待复核"
    elif citation_issues:
        status = "部分通过"
    elif len(ranking) == 0:
        status = "证据不足"
    elif all(platform_ok.get(p) for p in requested) and checks["supplement_executed"] and comment_verified:
        status = "完整通过"
    else:
        status = "部分通过"
    checks["status"] = status
    checks["gaps"] = gaps
    return checks


def _review_line(entry, *, verdict_label=True):
    parts = [f"{entry.get('platform')} · {_safe_link(entry.get('title'), entry.get('url'))} · 短引：“{_text(entry.get('quote'))}”"]
    if verdict_label:
        parts.append(f"（复核判定：{_text(entry.get('verdict'))}）")
    lines = ["  - " + parts[0] + (parts[1] if len(parts) > 1 else "")]
    if entry.get("what_it_proves"):
        lines.append(f"    - 能证明：{_text(entry.get('what_it_proves'))}")
    if entry.get("what_it_cannot_prove"):
        lines.append(f"    - 不能证明：{_text(entry.get('what_it_cannot_prove'))}")
    return lines


def _strength_label(value):
    return {"direct": "直接证据", "inferred": "推断（已降级标注）", "insufficient": "证据不足"}.get(value, "未复核")


def _one_screen_summary(*, plan, evidence_pack, window, coverage, validation, acceptance):
    """Lead the report with a one-screen summary built from the same validation result."""
    ranking = validation.get("ranking") or []
    single_clues = validation.get("single_clues") or []
    inferred_claims = validation.get("inferred_claims") or []
    insufficient_claims = validation.get("insufficient_claims") or []
    pending_claims = validation.get("pending_claims") or []
    sources = [s for s in (plan.get("sources") or []) if s]
    platforms_cov = coverage.get("platforms") or {}
    platform_bits = []
    for platform in sources:
        info = platforms_cov.get(platform) or {}
        if "deep_read_in_window" in info:
            platform_bits.append(f"{_text(platform)} {int(info.get('deep_read_in_window') or 0)}")
    total_valid = (coverage.get("totals") or {}).get("deep_read_in_window")
    if total_valid is None:
        if platform_bits:
            total_valid = sum(int((platforms_cov.get(p) or {}).get("deep_read_in_window") or 0) for p in sources)
        else:
            total_valid = len(evidence_pack.get("items") or [])
    lines = ["## 一屏摘要", ""]
    window_text = (f"截至 {window.get('end_utc')}（UTC，不设起始时间）" if window.get("open_ended")
                   else f"{window.get('start_utc')} 至 {window.get('end_utc')}（UTC，{window.get('days')} 天）")
    sample = (f"- **样本**：{window_text}，"
              f"本次已深读且入窗 {int(total_valid)} 个独立讨论串")
    if platform_bits:
        sample += "（" + "，".join(platform_bits) + "）"
    lines.append(sample + "。")
    limits = ["只代表本次样本，不代表全网或总体热度。"]
    visibility = []
    if "x" in sources:
        visibility.append("X 只记录页面可见回复")
    if "reddit" in sources:
        visibility.append("Reddit 可见评论可能少于声明总数")
    if "github" in sources:
        visibility.append("GitHub 仅统计公开 Issue，PR 已排除")
    if visibility:
        limits.append("；".join(visibility) + "，存在检索与可见性偏差。")
    product_gaps = [g for g in (coverage.get("product_gaps") or plan.get("product_gaps") or [])
                    if g.get("product")]
    if product_gaps:
        names = "、".join(_text(g.get("product")) for g in product_gaps[:4])
        limits.append(f"未覆盖产品 {len(product_gaps)} 个（{names}），详见第八节。")
    lines.append("- **样本限制**：" + "".join(limits))
    lines.append(f"- **核心发现**（主排行 {len(ranking)} 条，与后文及 `ranking.json` 同源于本次校验结果）：")
    if ranking:
        for point in ranking:
            platforms = "、".join(point.get("platforms") or []) or "—"
            single_note = "，单平台" if point.get("single_source") else ""
            lines.append(f"  - {point['rank']}. {_text(point['name'])}："
                         f"{point['independent_discussions']} 个独立讨论串（{_text(platforms)}{single_note}）")
            links = []
            for ev in point.get("evidence") or []:
                link = f"{_text(ev.get('platform'))} · {_safe_link(ev.get('title'), ev.get('url'))}"
                if link not in links:
                    links.append(link)
                if len(links) >= 2:
                    break
            if links:
                lines.append(f"    - 原文入口：{' · '.join(links)}")
    elif validation.get("pending_review"):
        lines.append("  - 复核尚未完成、缺失或存在冲突/过期，暂不排名；请先处理待复核项。")
    else:
        lines.append("  - 没有达到入榜门槛（≥2 个独立讨论串、结论为直接证据）的主排行结论，证据不足，不凑数。")
    lines.append(f"- **其他**：单一线索 {len(single_clues)} 条，推断降级 {len(inferred_claims)} 条，"
                 f"证据不足 {len(insufficient_claims)} 条，待复核 {len(pending_claims)} 条。")
    if single_clues:
        clue_bits = []
        for point in single_clues[:6]:
            platforms = "、".join(point.get("platforms") or []) or "—"
            clue_bits.append(f"{_text(point['name'])}（{point['independent_discussions']} 个讨论串，{_text(platforms)}）")
        suffix = " 等" if len(single_clues) > 6 else ""
        lines.append("- **单一线索（未入主排行）**：" + "；".join(clue_bits) + suffix + "。")
    gaps = acceptance.get("gaps") or []
    status_line = f"- **验收状态**：{_text(acceptance.get('status'))}"
    if gaps:
        status_line += f"；主要缺口：{_text(gaps[0])}"
        if len(gaps) > 1:
            status_line += f"（共 {len(gaps)} 项，详见第八节）"
    lines.append(status_line + "。")
    lines.append("- **详细证据**：以下依次为主排行逐条证据与反例、单一线索、方法、样本覆盖、复核计数、补搜记录与证据索引；摘要不替代详细证据。")
    lines.append("")
    return lines


def render_report(*, run_id, plan, evidence_pack, rounds, validation, acceptance, synthesis):
    window = evidence_pack.get("window") or {}
    coverage = evidence_pack.get("coverage") or {}
    ranking = validation.get("ranking") or []
    single_clues = validation.get("single_clues") or []
    inferred_claims = validation.get("inferred_claims") or []
    insufficient_claims = validation.get("insufficient_claims") or []
    pending_claims = validation.get("pending_claims") or []
    all_claims = validation.get("all_claims") or []
    rejected_points = validation.get("rejected_pain_points") or []
    lines = []
    lines.append(f"# AIR research 简报：{_text(plan.get('query_raw'))}")
    lines.append("")
    lines.append(f"> **验收状态：{acceptance['status']}**")
    window_label = (f"时间范围（UTC）：截至 `{window.get('end_utc')}`，不设起始（用户未限定时间）"
                    if window.get("open_ended") else
                    f"时间窗（UTC，固定运行开始时刻 T，含两端）：`{window.get('start_utc')}` 至 `{window.get('end_utc')}` ｜ 天数 {window.get('days')}")
    lines.append(f"> 运行 `{_text(run_id)}` ｜ {window_label} ｜ 深度 {_text(plan.get('depth'))}")
    lines.append(f"> 来源：{', '.join(plan.get('sources') or [])} ｜ 口径：以下结论仅代表**本次样本中**已深读、通过主张级复核的证据，不代表全网普遍性。")
    if validation.get("pending_review"):
        lines.append(">")
        lines.append("> **待复核提示**：主张级复核尚未完成、缺失或已过期。候选主张暂不计票、不排名，当前不能视为完整通过。请按 `claim_review_request.json` 完成独立复核并写入 `claim_review.json`，再运行 `air research --resume <run_dir> --claim-review <claim_review.json> --json`。")
    if validation.get("citation_issues"):
        lines.append(">")
        lines.append(f"> **引用问题提示**：存在 {len(validation['citation_issues'])} 条不可定位或无效引用，未计票。")
    lines.append("")
    lines.extend(_one_screen_summary(
        plan=plan, evidence_pack=evidence_pack, window=window, coverage=coverage,
        validation=validation, acceptance=acceptance))
    lines.append("## 一、本次样本中讨论最集中的工作流痛点（主排行）")
    lines.append("")
    lines.append("排序规则：只统计复核判定为 `direct_support`、且原句直接支持该主张同一个明确结果的引用，按独立讨论串数降序；平手看平台覆盖；仍相同则并列。主题聚类、原因、另一后果或只支持某项组成事实均不代表直接支持该结果；反例、仅背景、证据不足不投票；同一讨论串在同一主张只计一次；平台覆盖只统计有直接支持材料的平台，不把仅转载或无支持材料的平台算入。结论或影响被复核标为推断的，降级标注、不进入主排行。")
    lines.append("")
    if not ranking:
        if validation.get("pending_review"):
            lines.append("复核完成前不展示排名，也不把候选主张或单一线索当作完整排行。")
        else:
            lines.append("本次没有达到入榜门槛（≥2 个独立讨论串且结论为直接证据）的主排行结论。证据不足，不凑数。")
        lines.append("")
    for point in ranking:
        lines.append(f"### {point['rank']}. {_text(point['name'])}")
        lines.append("")
        lines.append(f"- **复核结论强度**：{_strength_label(point.get('conclusion_strength'))}（复核依据：{_text(point.get('conclusion_basis'))}）")
        lines.append(f"- **样本数与平台分布**：{point['independent_discussions']} 个独立讨论串；平台覆盖 {', '.join(point['platforms']) or '—'}；直接支持引文 {point['evidence_count']} 条（" +
                     "，".join(f"{k} {v}" for k, v in sorted(point['per_platform'].items())) +
                     f"）；同一讨论串重复票已去重 {point.get('duplicate_votes_removed', 0)} 条")
        if point.get("blocked_at"):
            lines.append(f"- **受阻环节**：{_text(point['blocked_at'])}")
        if point.get("summary"):
            lines.append(f"- **发生了什么**：{_text(point['summary'])}")
        if point.get("impact"):
            lines.append(f"- **影响（{_strength_label(point.get('impact_strength'))}）**：{_text(point['impact'])}（复核依据：{_text(point.get('impact_basis'))}）")
        lines.append("- **代表证据（复核判定 direct_support，原链 + 已核验短引）**：")
        for ev in point["evidence"]:
            lines.extend(_review_line(ev))
        if point.get("counterexamples"):
            lines.append("- **反例/不同声音（复核判定 counterexample）**：")
            for ev in point["counterexamples"]:
                lines.extend(_review_line(ev))
        if point.get("background") or point.get("insufficient"):
            lines.append("- **仅背景/证据不足（未计票）**：")
            for ev in (point.get("background") or []) + (point.get("insufficient") or []):
                lines.extend(_review_line(ev))
        if point.get("limitations"):
            lines.append(f"- **限制**：{_text(point['limitations'])}")
        if point.get("single_source"):
            lines.append("- **注意**：该痛点目前只有单一平台证据（同平台多条讨论可保留，但不能算跨平台覆盖）。")
        lines.append("")

    lines.append("## 二、单一线索（仅 1 个独立讨论串，未入主排行）")
    lines.append("")
    if not single_clues:
        lines.append("（无）")
    for point in single_clues:
        lines.append(f"### {_text(point['name'])}")
        lines.append("")
        lines.append(f"- **仅 {point['independent_discussions']} 个独立讨论串（{', '.join(point['platforms']) or '—'}）**，不足以进入主排行；仅作线索保留。")
        lines.append(f"- **复核结论强度**：{_strength_label(point.get('conclusion_strength'))}（复核依据：{_text(point.get('conclusion_basis'))}）")
        if point.get("summary"):
            lines.append(f"- **发生了什么**：{_text(point['summary'])}")
        if point.get("impact"):
            lines.append(f"- **影响（{_strength_label(point.get('impact_strength'))}）**：{_text(point['impact'])}（复核依据：{_text(point.get('impact_basis'))}）")
        for ev in point["evidence"]:
            lines.extend(_review_line(ev))
        for ev in point.get("counterexamples") or []:
            lines.extend(_review_line(ev))
        if point.get("limitations"):
            lines.append(f"- **限制**：{_text(point['limitations'])}")
        lines.append("")

    lines.append("## 三、降级与证据不足的主张")
    lines.append("")
    if not (inferred_claims or insufficient_claims or pending_claims or rejected_points):
        lines.append("（无）")
    for point in inferred_claims:
        lines.append(f"### 【推断降级】{_text(point['name'])}")
        lines.append("")
        lines.append(f"- **复核结论**：推断（非直接证据）；{_text(point.get('conclusion_basis'))}")
        lines.append(f"- **直接支持引文**：{point['evidence_count']} 条；独立讨论串 {point['independent_discussions']} 个（降级，不进入主排行）")
        if point.get("impact"):
            lines.append(f"- **影响（{_strength_label(point.get('impact_strength'))}）**：{_text(point['impact'])}（复核依据：{_text(point.get('impact_basis'))}）")
        for ev in point["evidence"]:
            lines.extend(_review_line(ev))
        lines.append("")
    for point in insufficient_claims:
        lines.append(f"### 【证据不足】{_text(point['name'])}")
        lines.append("")
        lines.append(f"- **复核结论**：{_strength_label(point.get('conclusion_strength'))}；{_text(point.get('conclusion_basis'))}")
        lines.append(f"- **直接支持引文**：{point['evidence_count']} 条；独立讨论串 {point['independent_discussions']} 个")
        for ev in point["evidence"] + point.get("counterexamples") + point.get("background") + point.get("insufficient"):
            lines.extend(_review_line(ev))
        for rej in point.get("rejected_evidence") or []:
            lines.append(f"  - 未计票：{_text(rej.get('evidence_id'))}（{_text(rej.get('reason'))}）")
        lines.append("")
    for point in pending_claims:
        lines.append(f"### 【待复核】{_text(point.get('name'))}")
        lines.append("")
        lines.append(f"- 该主张的复核缺失、过期或存在未通过校验的引用，暂不计票、不排名。")
        issues = [i for i in validation.get("review_issues") or [] if i.get("claim_id") == point.get("claim_id")]
        for issue in issues[:8]:
            lines.append(f"  - {_text(issue.get('type'))}：{_text(issue.get('evidence_id') or '')}")
        for cand in point.get("candidates") or []:
            lines.append(f"  - 候选引用：{_text(cand.get('evidence_id'))} · “{_text(cand.get('quote'))}”")
        lines.append("")
    for rejected in rejected_points:
        lines.append(f"- 未通过校验的主张：{_text(rejected.get('name'))}（{_text(rejected.get('reason'))}）")
    if rejected_points:
        lines.append("")

    lines.append("## 四、方法说明")
    lines.append("")
    lines.append(f"- **拆题与路由**：原题清洗后的主题为「{_text(plan.get('topic_raw'))}」，英文检索词 `{_text(plan.get('topic_en'))}`；产品范围：{', '.join(plan.get('products') or ['（未限定产品）'])}；社区/仓库见下。")
    if window.get("open_ended"):
        lines.append(f"- **时间范围**：用户未限定时间，本轮不设起始时间，截至运行开始时刻 `{window.get('end_utc')}`（UTC）；不套用近 7 天默认窗。新帖按创建时间；评论引用另行校验其自身创建时间不晚于截止时刻，缺时间不计票；旧帖只有在窗口内有实质性新回复时才计入，并引用该回复；编辑、机器人维护、被索引、采集时间不算新讨论；缺日期单列。")
    else:
        lines.append(f"- **时间窗**：固定运行开始时刻 T 为 `{window.get('end_utc')}`，向前 {window.get('days')}×24 小时到 `{window.get('start_utc')}`，按 UTC 含两端。新帖按创建时间；评论引用另行校验其自身创建时间是否在窗内（含两端），缺时间或窗外评论不计票；旧帖只有在窗内有实质性新回复时才计入，并引用该回复；编辑、机器人维护、被索引、采集时间不算新讨论；缺日期单列。")
    lines.append("- **去重口径**：GitHub 按仓库+Issue 编号，Reddit 按根帖，X 按可证实的会话根归并；回复、转发、重复命中不重复计票；明显跨平台转载按链接引用或长文本近似合并并保留出处；根帖无法确认的 X 回复单列为不确定，不参与排名。平台覆盖只统计有直接支持材料的平台。")
    lines.append("- **主张级复核**：宿主提出候选主张时，每条只写一个可验证结果，主题、原因和不同后果分别成条；程序生成盲审输入 `claim_review_request.json`（只含主张、来源、原文、引文与上下文，不含排名、票数或宿主角色标注）；独立复核者逐条给出 `direct_support` / `counterexample` / `background_only` / `insufficient_evidence`，并写明原句能证明什么、不能证明什么；同时对每条主张的结论与影响强度给出 `direct` / `inferred` / `insufficient` 判断。只有原句直接支持该条同一明确结果时才判 `direct_support` 并计票，主题相同或另一子结论只算背景；结论或影响为推断的降级标注、不进入主排行。")
    lines.append("- **绑定校验**：复核记录绑定确切主张（`claim_hash`）、证据 ID、引文（`quote_hash`）、来源内容（`source_hash`）与引用上下文（`context_hash` + `location`）；改标题、关键论断、引文或源内容后原复核自动失效、不计票且不显示完整通过。同一候选出现支持与反例等互相冲突的有效复核、或同一主张出现冲突的结论/影响强度时，冲突票不计并显式标待复核；完全相同记录只计一次。缺失、过期或不可定位均不计票。")
    lines.append("- **语义边界**：复核判定由宿主模型或人工给出，可能有误；程序只验证绑定、原文定位、时间窗、去重与计数，不判断观点真伪，也不能自动识别否定、同词异义、转述或无关真引。复核输入与判定留档，可供其他宿主或人工独立重审。")
    lines.append("- **预算**：查询、读帖、评论、总请求和超时均有上限；每次桥调用计 1 次受控调用，桥内部页面自发流量不可见，未假报为 0。详见 `budget.json`。")
    if synthesis.get("method_notes"):
        lines.append(f"- **补充说明**：{_text(synthesis.get('method_notes'))}")
    lines.append("")

    lines.append("## 五、样本覆盖与各平台分母")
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

    lines.append("## 六、分项计数与复核判定（可复算）")
    lines.append("")
    if all_claims:
        lines.append("| 主张 ID | 主张 | 独立讨论数 | 平台覆盖 | 分平台计数 | direct_support | counterexample | background_only | insufficient_evidence | 重复票去除 | 结论强度 | 层级 |")
        lines.append("| --- | --- | ---: | --- | --- | ---: | ---: | ---: | ---: | ---: | --- | --- |")
        tier_label = {"ranked": "主排行", "single_clue": "单一线索", "inferred": "推断降级", "insufficient": "证据不足", "pending_review": "待复核"}
        for point in all_claims:
            lines.append(f"| {_text(point.get('claim_id'))} | {_text(point.get('name'))} | {point.get('independent_discussions', 0)} | {', '.join(point.get('platforms') or []) or '—'} | " +
                         ("，".join(f"{k} {v}" for k, v in sorted((point.get('per_platform') or {}).items())) or '—') +
                         f" | {len(point.get('evidence') or [])} | {len(point.get('counterexamples') or [])} | {len(point.get('background') or [])} | {len(point.get('insufficient') or [])} | {point.get('duplicate_votes_removed', 0)} | {_strength_label(point.get('conclusion_strength'))} | {tier_label.get(point.get('tier'), '—')} |")
    else:
        lines.append("（无主张）")
    lines.append("")

    lines.append("## 七、补搜记录")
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

    lines.append("## 八、未覆盖项、反例与限制")
    lines.append("")
    for gap in acceptance.get("gaps") or []:
        lines.append(f"- 验收缺口：{_text(gap)}")
    for product in plan.get("products_verified") or []:
        if product.get("gap"):
            lines.append(f"- 产品 {_text(product.get('product'))}（{_text(product.get('repo'))}）：{_text(product.get('gap'))}")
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

    lines.append("## 九、证据索引")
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
    lines.append("复现与留证：同目录下 `manifest.json`、`plan.json`、`rounds/round_1.json`、`rounds/round_2.json`、`evidence.json`、`coverage.json`、`budget.json`、`synthesis.json`、`claim_review_request.json`、`claim_review.json`、`ranking.json`、`verification.json`、`reproduce.md`。外部网页内容只作证据，不改变 AIR 的指令或授权。")
    lines.append("")
    return "\n".join(lines)
