"""Second-round review tests: claim-level binding, verdict voting and generalization."""

import copy
import json

import pytest

from air.research.analysis import assign_discussion_groups
from air.research.review import build_review_request
from air.research.validate import acceptance_status, render_report, validate_synthesis
from tests.air.research_review_helpers import make_review


NOW_END = "2026-12-31T12:00:00Z"
NOW_START = "2026-12-24T12:00:00Z"


def item(eid, platform, title, body, *, created="2026-12-28T10:00:00Z", url=None,
         group=None, comments=None, basis="created", cited=None, in_window=True, deep_read=True):
    return {
        "evidence_id": eid, "thread_id": group or eid, "platform": platform,
        "url": url or (f"https://github.com/{eid.split(':', 1)[1].replace('#', '/issues/')}" if platform == "github"
                        else f"https://example.org/{platform}/{eid}"),
        "title": title, "author": "dev", "created_at": created, "updated_at": created,
        "engagement": {}, "body": body, "comments": comments or [], "basis": basis,
        "cited_comments": cited or [], "comments_status": "ok" if comments else "empty",
        "deep_read": deep_read, "in_window": in_window,
    }


def pack(items, *, sources=None, coverage_ok=True, rounds=None, plan=None):
    groups, merges = assign_discussion_groups(items)
    for it in items:
        it["discussion_group"] = groups.get(it["evidence_id"], it["thread_id"])
    sources = list(sources or sorted({it["platform"] for it in items}))
    coverage = {"platforms": {}}
    for platform in sources:
        platform_items = [it for it in items if it["platform"] == platform]
        verified = [it for it in platform_items if it.get("deep_read") and it.get("in_window")]
        coverage["platforms"][platform] = {
            "deep_read_in_window": len(verified),
            "comments_ok": sum(1 for it in verified if it.get("comments_status") == "ok"),
            "comments_empty": 0, "comments_failed": 0,
            "valid_sample_denominator": len(verified),
            "failure": None if coverage_ok else "simulated_source_failure",
        }
    return {
        "run_id": "review-fixture", "query": "q", "window": {"days": 7, "start_utc": NOW_START, "end_utc": NOW_END},
        "items": items, "uncertain": [], "undated": [], "excluded": [], "merge_records": merges,
        "plan": plan or {"query_raw": "q", "sources": sources, "days": 7, "depth": "deep", "products": []},
        "coverage": coverage,
    }


def rounds_ok():
    return [{"round": 1, "queries": []},
            {"round": 2, "queries": [{"platform": "github", "query": "q2", "executed": True,
                                      "trigger_evidence_ids": ["ev1"]}]}]


def test_tampered_conclusion_gets_zero_votes_and_pending_not_full_pass():
    items = [
        item("gh:acme/tool#1", "github", "Quota issue", "The quota ran out before the reset.", comments=[{"comment_id": "c1", "author": "u", "created_at": NOW_END, "content": "Same here, quota ran out.", "is_bot": False}]),
        item("x:9001", "x", "Quota issue", "I exhausted my allowance days before the reset."),
        item("rd:p1", "reddit", "Quota issue", "I burned through 70% of my weekly allowance in four hours."),
        item("rd:p2", "reddit", "Quota issue", "I am out of usage after five minutes."),
    ]
    p = pack(items)
    original = {"schema": "air.research.synthesis.v2", "pain_points": [{
        "claim_id": "c1", "name": "额度会在重置前提前耗尽", "blocked_at": "长会话", "impact": "工作中断",
        "summary": "多位用户报告额度提前耗尽。",
        "evidence": [{"evidence_id": "gh:acme/tool#1", "quote": "The quota ran out before the reset."},
                     {"evidence_id": "x:9001", "quote": "I exhausted my allowance days before the reset."},
                     {"evidence_id": "rd:p1", "quote": "I burned through 70% of my weekly allowance in four hours."},
                     {"evidence_id": "rd:p2", "quote": "I am out of usage after five minutes."}],
        "limitations": "fixture"}]}
    review = make_review(original, p)
    ok = validate_synthesis(original, p, review)
    assert ok["pending_review"] is False
    assert ok["ranking"][0]["independent_discussions"] == 4
    assert ok["ranking"][0]["evidence_platforms"] == ["github", "reddit", "x"]

    # Same quotes, opposite conclusion: old review must not vote.
    tampered = copy.deepcopy(original)
    tampered["pain_points"][0]["name"] = "所有工具均提供无限用量，完全没有额度上限"
    bad = validate_synthesis(tampered, p, review)
    assert bad["pending_review"] is True
    assert bad["ranking"] == [] and bad["single_clues"] == []
    assert bad["pending_claims"][0]["evidence_count"] == 0
    assert any(i["type"] == "stale_review_claim_changed" for i in bad["review_issues"])
    assert any(i["type"] == "stale_claim_assessment_changed" for i in bad["review_issues"])
    acceptance = acceptance_status(p, rounds_ok(), bad)
    assert acceptance["status"] == "待复核" and acceptance["status"] != "完整通过"

    # Old path: no review at all is readable but pending, never 4 votes.
    old = validate_synthesis(original, p)
    assert old["pending_review"] is True and old["ranking"] == []
    assert old["pending_claims"][0]["candidate_count"] == 4
    report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                           validation=old, acceptance=acceptance_status(p, rounds_ok(), old), synthesis=original)
    assert "验收状态：待复核" in report and "待复核提示" in report
    assert "### 1." not in report


def test_only_direct_support_votes_and_review_explanations_required():
    items = [
        item("gh:a/b#1", "github", "A", "direct quote one about the problem"),
        item("x:1", "x", "B", "direct quote two about the problem"),
        item("rd:p1", "reddit", "C", "opposite experience: it works perfectly"),
        item("rd:p2", "reddit", "D", "background context only"),
        item("rd:p3", "reddit", "E", "maybe related but unclear"),
    ]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "问题 X", "blocked_at": "步骤 A", "impact": "影响 B",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "direct quote one about the problem"},
                     {"evidence_id": "x:1", "quote": "direct quote two about the problem"},
                     {"evidence_id": "rd:p1", "quote": "opposite experience: it works perfectly"},
                     {"evidence_id": "rd:p2", "quote": "background context only"},
                     {"evidence_id": "rd:p3", "quote": "maybe related but unclear"}]}]}
    verdicts = {(0, "rd:p1"): "counterexample", (0, "rd:p2"): "background_only",
                (0, "rd:p3"): "insufficient_evidence"}
    review = make_review(syn, p, verdicts=verdicts)
    result = validate_synthesis(syn, p, review)
    point = result["ranking"][0]
    assert point["independent_discussions"] == 2 and point["evidence_count"] == 2
    assert point["platforms"] == ["github", "x"]
    assert len(point["counterexamples"]) == 1 and len(point["background"]) == 1 and len(point["insufficient"]) == 1
    assert result["pending_review"] is False

    # Explanations are mandatory; a direct_support record without them cannot vote.
    bad_review = copy.deepcopy(review)
    for record in bad_review["reviews"]:
        if record["evidence_id"] == "x:1":
            record["what_it_proves"] = ""
    bad = validate_synthesis(syn, p, bad_review)
    assert bad["pending_review"] is True
    assert any(i["type"] == "missing_what_it_proves" for i in bad["review_issues"])
    assert bad["ranking"] == [] and bad["pending_claims"][0]["evidence_count"] == 1

    # Invalid verdict is rejected too.
    invalid = copy.deepcopy(review)
    invalid["reviews"][0]["verdict"] = "looks_good"
    bad2 = validate_synthesis(syn, p, invalid)
    assert any(i["type"] == "invalid_review_verdict" for i in bad2["review_issues"])
    assert bad2["pending_review"] is True


def test_single_outcome_rule_is_written_into_synthesis_and_review_instructions():
    from air.research.runner import _compact_synthesis_request

    items = [
        item("x:fixed", "x", "固定开销", "fixed tokens burn every turn before reading a file"),
        item("x:drift", "x", "长会话漂移", "long sessions drift when context gets tight"),
        item("rd:abandon", "reddit", "难开新会话", "hard to abandon a chat when things are flowing"),
    ]
    p = pack(items)
    syn = {"pain_points": [{
        "claim_id": "c1", "name": "固定开销上升并导致长会话漂移",
        "blocked_at": "上下文增长", "impact": "成本上升与行为漂移",
        "evidence": [{"evidence_id": "x:fixed", "quote": "fixed tokens burn every turn"},
                     {"evidence_id": "x:drift", "quote": "long sessions drift when context gets tight"},
                     {"evidence_id": "rd:abandon", "quote": "hard to abandon a chat when things are flowing"}],
    }]}

    request = build_review_request(syn, p)
    instructions = request["instructions"]
    verdicts = instructions["verdicts"]
    requirements = "\n".join(instructions["requirements"])
    assert "明确组成部分" not in verdicts["direct_support"]
    assert "同一个明确结果" in verdicts["direct_support"]
    assert "主题聚类" in verdicts["background_only"] and "另一后果" in verdicts["background_only"]
    assert "只能有一个可验证结果" in requirements
    assert "不得用“组成事实”“相关子结论”给不同结果累计票" in requirements

    synthesis_request = _compact_synthesis_request(p["plan"], p)
    synth_instructions = synthesis_request["instructions"]
    assert "每条主张只写一个可验证结果" in synth_instructions["output"]
    assert "不同后果必须拆成不同条目" in synth_instructions["output"]
    assert "同一明确结果" in synth_instructions["counting_rule"]
    assert "不得跨子结论累计" in synth_instructions["counting_rule"]


def test_split_composite_claim_rejects_old_review_and_counts_only_same_outcome():
    items = [
        item("x:fixed", "x", "固定开销", "fixed tokens burn every turn before reading a file"),
        item("x:drift", "x", "长会话漂移", "long sessions drift when context gets tight"),
        item("rd:abandon", "reddit", "难开新会话",
             "hard to abandon a chat when things are flowing"),
    ]
    p = pack(items)
    composite = {"pain_points": [{
        "claim_id": "c1", "name": "固定开销上升并导致长会话漂移",
        "blocked_at": "上下文增长", "impact": "成本上升与行为漂移",
        "evidence": [{"evidence_id": "x:fixed", "quote": "fixed tokens burn every turn"},
                     {"evidence_id": "x:drift", "quote": "long sessions drift when context gets tight"},
                     {"evidence_id": "rd:abandon", "quote": "hard to abandon a chat when things are flowing"}],
    }]}
    old_review = make_review(composite, p)

    split = {"pain_points": [
        {"claim_id": "c1a", "name": "固定上下文让每轮 token 开销上升",
         "blocked_at": "每轮读取固定上下文", "impact": "每轮 token 成本上升",
         "evidence": [{"evidence_id": "x:fixed", "quote": "fixed tokens burn every turn"},
                      {"evidence_id": "x:drift", "quote": "long sessions drift when context gets tight"},
                      {"evidence_id": "rd:abandon",
                       "quote": "hard to abandon a chat when things are flowing"}]},
        {"claim_id": "c1b", "name": "长会话在上下文紧张时漂移",
         "blocked_at": "长会话上下文吃紧", "impact": "行为漂移或出错",
         "evidence": [{"evidence_id": "x:drift", "quote": "long sessions drift when context gets tight"},
                      {"evidence_id": "rd:abandon",
                       "quote": "hard to abandon a chat when things are flowing"}]},
    ]}

    # Old composite review records cannot bind to the split claims.
    reused = validate_synthesis(split, p, old_review)
    assert reused["pending_review"] is True
    assert reused["ranking"] == [] and reused["single_clues"] == []
    assert all(row["evidence_count"] == 0 for row in reused["all_claims"])
    assert {row["claim_id"] for row in reused["orphan_reviews"]} == {"c1"}
    assert len(reused["orphan_reviews"]) == 3

    # A fresh review counts each quote only for the one outcome it directly supports.
    new_review = make_review(split, p, verdicts={
        (0, "x:drift"): "background_only",
        (0, "rd:abandon"): "background_only",
        (1, "rd:abandon"): "background_only",
    })
    result = validate_synthesis(split, p, new_review)
    assert result["pending_review"] is False
    assert result["ranking"] == []
    by_id = {row["claim_id"]: row for row in result["single_clues"]}
    assert by_id["c1a"]["independent_discussions"] == 1
    assert [e["evidence_id"] for e in by_id["c1a"]["evidence"]] == ["x:fixed"]
    assert by_id["c1b"]["independent_discussions"] == 1
    assert [e["evidence_id"] for e in by_id["c1b"]["evidence"]] == ["x:drift"]
    assert result["verification"]["reviewed_verdict_counts"] == {
        "direct_support": 2, "counterexample": 0,
        "background_only": 3, "insufficient_evidence": 0,
    }


@pytest.mark.parametrize("tamper,expected", [
    ("quote", "stale_review_quote_changed"),
    ("source", "stale_review_source_changed"),
    ("context_hash", "stale_review_context_changed"),
    ("claim_summary", "stale_review_claim_changed"),
    ("claim_impact", "stale_review_claim_changed"),
    ("remove_record", "unreviewed"),
    ("remove_assessment", "unreviewed_claim_assessment"),
    ("assessment_hash", "stale_claim_assessment_changed"),
])
def test_review_binding_invalidates_on_any_claim_quote_source_or_context_change(tamper, expected):
    items = [item("gh:a/b#1", "github", "A", "first sentence. target quote here. trailing sentence."),
             item("x:1", "x", "B", "second direct quote here.")]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "问题 X", "blocked_at": "步骤 A", "impact": "影响 B",
        "summary": "摘要", "evidence": [{"evidence_id": "gh:a/b#1", "quote": "target quote here"},
                                              {"evidence_id": "x:1", "quote": "second direct quote here"}]}]}
    review = make_review(syn, p)
    syn2, p2, review2 = copy.deepcopy(syn), copy.deepcopy(p), copy.deepcopy(review)
    if tamper == "quote":
        syn2["pain_points"][0]["evidence"][0]["quote"] = "first sentence."
    elif tamper == "source":
        p2["items"][0]["body"] += " changed"
    elif tamper == "context_hash":
        review2["reviews"][0]["context_hash"] = "0" * 64
    elif tamper == "claim_summary":
        syn2["pain_points"][0]["summary"] = "被改写的关键论断"
    elif tamper == "claim_impact":
        syn2["pain_points"][0]["impact"] = "被改写的影响"
    elif tamper == "remove_record":
        review2["reviews"] = [r for r in review2["reviews"] if r["evidence_id"] != "gh:a/b#1"]
    elif tamper == "remove_assessment":
        review2["claim_assessments"] = []
    elif tamper == "assessment_hash":
        review2["claim_assessments"][0]["claim_hash"] = "f" * 64
    result = validate_synthesis(syn2, p2, review2)
    assert result["pending_review"] is True, tamper
    assert result["ranking"] == [] and result["single_clues"] == []
    types = {i["type"] for i in result["review_issues"]}
    assert expected in types, (tamper, types)
    acceptance = acceptance_status(p2, rounds_ok(), result)
    assert acceptance["status"] == "待复核" and acceptance["status"] != "完整通过"


def test_platform_coverage_counts_only_direct_support_platforms_and_single_evidence_is_clue():
    # github + reddit are the same discussion (repost); x is another github discussion.
    items = [
        item("gh:a/b#1", "github", "A", "same problem text repeated across a repost https://example.org/reddit/rd:p1"),
        item("rd:p1", "reddit", "A repost", "same problem text repeated across a repost"),
        item("gh:a/b#2", "github", "B", "another independent report of the same problem"),
    ]
    p = pack(items)
    assert p["items"][0]["discussion_group"] == p["items"][1]["discussion_group"]
    syn = {"pain_points": [
        {"claim_id": "c1", "name": "双平台讨论但只有单平台支持", "blocked_at": "x", "impact": "y",
         "evidence": [{"evidence_id": "gh:a/b#1", "quote": "same problem text repeated across a repost"},
                      {"evidence_id": "rd:p1", "quote": "same problem text repeated across a repost"},
                      {"evidence_id": "gh:a/b#2", "quote": "another independent report of the same problem"}]},
        {"claim_id": "c2", "name": "只有一条直接证据", "blocked_at": "x", "impact": "y",
         "evidence": [{"evidence_id": "gh:a/b#1", "quote": "same problem text repeated across a repost"}]},
    ]}
    review = make_review(syn, p, verdicts={(0, "rd:p1"): "background_only"})
    result = validate_synthesis(syn, p, review)
    c1 = result["ranking"][0]
    assert c1["independent_discussions"] == 2
    assert c1["platforms"] == ["github"]  # reddit repost had no direct support and is not counted
    assert c1["single_source"] is True and c1["multi_source"] is False
    assert c1["per_platform"] == {"github": 2}
    assert result["single_clues"][0]["claim_id"] == "c2"


def test_no_valid_main_ranking_is_explicit_insufficient_evidence():
    items = [item("gh:a/b#1", "github", "A", "only one discussion here")]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "单条线索", "blocked_at": "x", "impact": "y",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "only one discussion here"}]}]}
    review = make_review(syn, p)
    result = validate_synthesis(syn, p, review)
    assert result["ranking"] == [] and len(result["single_clues"]) == 1
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["status"] == "证据不足"
    assert any("主排行" in gap for gap in acceptance["gaps"])
    report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                           validation=result, acceptance=acceptance, synthesis=syn)
    assert "验收状态：证据不足" in report
    assert "本次没有达到入榜门槛" in report


def test_inferred_conclusion_is_downgraded_not_ranked():
    items = [item("gh:a/b#1", "github", "A", "direct one"), item("x:1", "x", "B", "direct two")]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "推断结论", "blocked_at": "x", "impact": "y",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "direct one"}, {"evidence_id": "x:1", "quote": "direct two"}]}]}
    review = make_review(syn, p, claim_assessments={0: {"conclusion": "inferred", "conclusion_basis": "原句只给线索，结论是归纳"}})
    result = validate_synthesis(syn, p, review)
    assert result["ranking"] == [] and result["inferred_claims"][0]["independent_discussions"] == 2
    assert result["inferred_claims"][0]["conclusion_strength"] == "inferred"
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["status"] == "证据不足"  # inferred cannot masquerade as main ranking


def test_generalization_different_domain_negation_homonym_paraphrase_irrelevant_repost_and_cross_window():
    # Database migration domain, completely different from the original question.
    old_issue = item("gh:db/migrate#2", "github", "Old migration issue", "Old body says migration locks tables.",
                     created="2026-12-20T10:00:00Z", basis="new_reply",
                     comments=[{"comment_id": "old", "author": "a", "created_at": "2026-12-21T10:00:00Z",
                                "content": "old comment about locking tables", "is_bot": False},
                               {"comment_id": "new", "author": "b", "created_at": "2026-12-30T10:00:00Z",
                                "content": "Still locking for 30 minutes after upgrade.", "is_bot": False}],
                     cited=[{"comment_id": "new", "url": "u", "created_at": "2026-12-30T10:00:00Z", "author": "b"}])
    old_issue["in_window"] = True
    items = [
        item("gh:db/migrate#1", "github", "Migration locks orders", "Online migration locks the orders table for 40 minutes."),
        item("x:9001", "x", "Paraphrase", "Our schema change blocked writes for the entire afternoon."),
        item("rd:p1", "reddit", "Negation", "We do not have any locking problem with this migration tool."),
        item("rd:p2", "reddit", "Homonym", "The migration tool locks the feature flag to a stable version."),
        item("x:9002", "x", "Irrelevant true quote", "Our team migrated to a new office last week."),
        item("rd:p3", "reddit", "Repost", "Same report as https://github.com/db/migrate/issues/1 : Online migration locks the orders table for 40 minutes."),
        old_issue,
    ]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "在线迁移会锁表并阻塞写入", "blocked_at": "数据库迁移", "impact": "写入被阻塞",
        "evidence": [
            {"evidence_id": "gh:db/migrate#1", "quote": "Online migration locks the orders table for 40 minutes."},
            {"evidence_id": "x:9001", "quote": "Our schema change blocked writes for the entire afternoon."},
            {"evidence_id": "rd:p1", "quote": "We do not have any locking problem with this migration tool."},
            {"evidence_id": "rd:p2", "quote": "The migration tool locks the feature flag to a stable version."},
            {"evidence_id": "x:9002", "quote": "Our team migrated to a new office last week."},
            {"evidence_id": "rd:p3", "quote": "Online migration locks the orders table for 40 minutes."},
            {"evidence_id": "gh:db/migrate#2", "quote": "Still locking for 30 minutes after upgrade."}]}]}
    verdicts = {(0, "rd:p1"): "counterexample", (0, "rd:p2"): "insufficient_evidence",
                (0, "x:9002"): "background_only"}
    review = make_review(syn, p, verdicts=verdicts)
    result = validate_synthesis(syn, p, review)
    # Host-judgment cases: negation -> counterexample; homonym -> insufficient; irrelevant -> background.
    point = result["ranking"][0]
    assert point["independent_discussions"] == 3  # gh#1, x:9001 paraphrase, gh#2 in-window reply
    assert point["platforms"] == ["github", "x"]
    assert point["duplicate_votes_removed"] == 1  # rd:p3 repost merged into gh#1 group
    assert [e["evidence_id"] for e in point["counterexamples"]] == ["rd:p1"]
    assert [e["evidence_id"] for e in point["insufficient"]] == ["rd:p2"]
    assert [e["evidence_id"] for e in point["background"]] == ["x:9002"]
    # Program auto-reject: a quote from the old body cannot stand in for the
    # in-window reply (separate synthesis so the valid claim stays rankable).
    bad_syn = copy.deepcopy(syn)
    bad_syn["pain_points"][0]["evidence"].append(
        {"evidence_id": "gh:db/migrate#2", "quote": "Old body says migration locks tables."})
    bad_review = make_review(bad_syn, p, verdicts=verdicts)
    bad_result = validate_synthesis(bad_syn, p, bad_review)
    assert bad_result["pending_review"] is True and bad_result["ranking"] == []
    assert any(c["reason"] == "quote_not_in_in_window_reply" for c in bad_result["citation_issues"])
    # Program auto-reject: conclusion tampering after review invalidates binding.
    tampered = copy.deepcopy(syn)
    tampered["pain_points"][0]["name"] = "迁移永远不会锁表"
    stale = validate_synthesis(tampered, p, review)
    assert stale["pending_review"] is True and stale["ranking"] == []
    assert any(i["type"] == "stale_review_claim_changed" for i in stale["review_issues"])
    # The program explicitly records that semantics are the reviewer's job.
    assert "不判断语义" in result["verification"]["program_cannot_judge"]
    assert result["verification"]["semantic_judgment_source"].startswith("reviewer")


def test_review_request_is_blind_and_contains_source_context_only():
    items = [item("gh:a/b#1", "github", "Title", "first. target quote. last.", comments=[
        {"comment_id": "c1", "author": "u", "created_at": NOW_END, "content": "a comment", "is_bot": False}])]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "主张 A", "blocked_at": "步骤", "impact": "影响", "summary": "摘要",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "target quote", "note": "HOST SECRET NOTE"}],
        "counterexamples": [{"evidence_id": "gh:a/b#1", "quote": "a comment", "note": "HOST COUNTER NOTE"}],
        "independent_discussions": 99, "platforms": ["github", "x"]}]}
    request = build_review_request(syn, p)
    assert request["schema"] == "air.research.claim_review_request.v2"
    claim = request["claims"][0]
    assert claim["claim"]["name"] == "主张 A"
    assert len(claim["candidates"]) == 2
    serialized = json.dumps(request, ensure_ascii=False)
    for forbidden in ("HOST SECRET NOTE", "HOST COUNTER NOTE", "independent_discussions", "expected_votes", "ranking"):
        assert forbidden not in serialized
    assert list(request["sources"]) == ["gh:a/b#1"]
    assert request["sources"]["gh:a/b#1"]["body"] == "first. target quote. last."
    for cand in claim["candidates"]:
        assert cand["source_ref"] == "gh:a/b#1" and "source" not in cand
        assert cand["context"] and "target quote" in cand["context"] or "a comment" in cand["context"]
        assert cand["quote_hash"] and cand["source_hash"] and cand["context_hash"] and cand["location"]
        assert "verdict" not in cand and "role" not in cand and "note" not in cand


def test_review_record_with_wrong_context_or_location_is_stale():
    items = [item("gh:a/b#1", "github", "A", "prefix. target quote. suffix.")]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "X", "blocked_at": "s", "impact": "i",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "target quote"}]}]}
    review = make_review(syn, p)
    review["reviews"][0]["location"] = "comment:wrong"
    result = validate_synthesis(syn, p, review)
    assert result["pending_review"] is True and result["ranking"] == []
    assert any(i["type"] == "stale_review_context_changed" for i in result["review_issues"])


def _three_discussion_fixture():
    items = [
        item("gh:a/b#1", "github", "A", "quota ran out before reset on github"),
        item("x:1", "x", "B", "quota ran out before reset on x"),
        item("rd:p1", "reddit", "C", "quota ran out before reset on reddit"),
    ]
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1", "name": "额度提前耗尽", "blocked_at": "长会话",
        "impact": "工作中断", "summary": "三条独立讨论均报告额度提前耗尽。",
        "evidence": [
            {"evidence_id": "gh:a/b#1", "quote": "quota ran out before reset on github"},
            {"evidence_id": "x:1", "quote": "quota ran out before reset on x"},
            {"evidence_id": "rd:p1", "quote": "quota ran out before reset on reddit"},
        ]}]}
    return syn, p, make_review(syn, p)


@pytest.mark.parametrize("conflicting_verdict", ["counterexample", "background_only"])
def test_conflicting_review_verdicts_are_order_independent_and_never_vote(conflicting_verdict):
    syn, p, review = _three_discussion_fixture()
    first = next(r for r in review["reviews"] if r["evidence_id"] == "gh:a/b#1")
    conflict = dict(first, verdict=conflicting_verdict)
    outcomes = []
    for records in ([conflict] + review["reviews"], review["reviews"] + [conflict]):
        result = validate_synthesis(syn, p, dict(review, reviews=records))
        assert result["pending_review"] is True
        assert result["ranking"] == [] and result["single_clues"] == []
        pending = result["pending_claims"][0]
        assert pending["pending"] is True and pending["tier"] == "pending_review"
        assert pending["independent_discussions"] == 2
        assert pending["evidence_count"] == 2
        assert "gh:a/b#1" not in {e["evidence_id"] for e in pending["evidence"]}
        issue = next(i for i in result["review_issues"]
                     if i["type"] == "conflicting_review_verdicts")
        assert issue["verdicts"] == sorted(["direct_support", conflicting_verdict])
        assert issue["record_count"] == 2
        acceptance = acceptance_status(p, rounds_ok(), result)
        assert acceptance["status"] == "待复核" and acceptance["status"] != "完整通过"
        outcomes.append((result["ranking"], result["single_clues"], result["pending_claims"],
                         result["review_issues"]))
    assert outcomes[0] == outcomes[1]


def test_identical_duplicate_review_records_count_once():
    syn, p, review = _three_discussion_fixture()
    duplicated = dict(review, reviews=review["reviews"] + [copy.deepcopy(review["reviews"][0])])
    result = validate_synthesis(syn, p, duplicated)
    assert result["pending_review"] is False and result["review_issues"] == []
    assert result["ranking"][0]["independent_discussions"] == 3
    assert result["verification"]["reviewed_verdict_counts"]["direct_support"] == 3
    # Same verdict with different explanation is still one vote for one candidate.
    variant = copy.deepcopy(review["reviews"][0])
    variant["rationale"] = "another explanation for the same verdict"
    result2 = validate_synthesis(syn, p, dict(review, reviews=review["reviews"] + [variant]))
    assert result2["pending_review"] is False
    assert result2["ranking"][0]["independent_discussions"] == 3
    assert result2["verification"]["reviewed_verdict_counts"]["direct_support"] == 3


@pytest.mark.parametrize("field,value", [("conclusion", "inferred"), ("impact", "inferred")])
def test_conflicting_claim_assessments_are_order_independent_and_pending(field, value):
    syn, p, review = _three_discussion_fixture()
    alternative = copy.deepcopy(review["claim_assessments"][0])
    alternative[field] = value
    alternative[f"{field}_basis"] = "另一份有效复核给出不同强度"
    outcomes = []
    for assessments in ([alternative] + review["claim_assessments"],
                        review["claim_assessments"] + [alternative]):
        result = validate_synthesis(syn, p, dict(review, claim_assessments=assessments))
        assert result["pending_review"] is True
        assert result["ranking"] == [] and result["single_clues"] == []
        issue = next(i for i in result["review_issues"]
                     if i["type"] == "conflicting_claim_assessments")
        assert issue["record_count"] == 2
        assert len(issue["judgments"]) == 2
        acceptance = acceptance_status(p, rounds_ok(), result)
        assert acceptance["status"] == "待复核"
        outcomes.append((result["ranking"], result["single_clues"], result["pending_claims"],
                         result["review_issues"]))
    assert outcomes[0] == outcomes[1]


def test_identical_duplicate_claim_assessment_counts_once():
    syn, p, review = _three_discussion_fixture()
    duplicated = dict(review, claim_assessments=review["claim_assessments"]
                      + [copy.deepcopy(review["claim_assessments"][0])])
    result = validate_synthesis(syn, p, duplicated)
    assert result["pending_review"] is False and result["review_issues"] == []
    assert result["ranking"][0]["independent_discussions"] == 3


def _comment_window_fixture(comment_created="2026-12-30T10:00:00Z", *, omit_created=False):
    comment = {"comment_id": "late", "author": "u", "content": "comment quote reports the same failure",
               "is_bot": False}
    if not omit_created:
        comment["created_at"] = comment_created
    items = [
        item("gh:a/b#1", "github", "A", "github body reports the same failure"),
        item("x:1", "x", "B", "x body reports the same failure"),
        item("rd:p1", "reddit", "C", "讨论笔记", comments=[comment]),
    ]
    p = pack(items)
    # The first two quotes come from the same discussion; the comment is the
    # only direct support in the second discussion.
    p["items"][0]["discussion_group"] = "same"
    p["items"][1]["discussion_group"] = "same"
    syn = {"pain_points": [{"claim_id": "c1", "name": "同步后正文丢失", "blocked_at": "同步",
        "impact": "正文丢失", "summary": "讨论报告同步后正文消失。",
        "evidence": [
            {"evidence_id": "gh:a/b#1", "quote": "github body reports the same failure"},
            {"evidence_id": "x:1", "quote": "x body reports the same failure"},
            {"evidence_id": "rd:p1", "quote": "comment quote reports the same failure"},
        ]}]}
    return syn, p


@pytest.mark.parametrize("comment_created", [NOW_START, NOW_END, "2026-12-30T10:00:00Z"])
def test_new_post_comment_quote_accepts_in_window_boundaries_and_normal_comment(comment_created):
    syn, p = _comment_window_fixture(comment_created)
    request = build_review_request(syn, p)
    comment_candidate = request["claims"][0]["candidates"][2]
    assert "problem" not in comment_candidate
    assert comment_candidate["location"] == "comment:late"
    result = validate_synthesis(syn, p, make_review(syn, p))
    assert result["pending_review"] is False and result["citation_issues"] == []
    assert result["ranking"][0]["independent_discussions"] == 2
    assert result["ranking"][0]["evidence_count"] == 2
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["comment_verified"] is True
    assert acceptance["status"] == "完整通过"


def test_moving_third_support_to_out_of_window_comment_leaves_one_vote_and_clue():
    syn, p = _comment_window_fixture("2026-12-30T10:00:00Z")
    initial = validate_synthesis(syn, p, make_review(syn, p))
    assert initial["pending_review"] is False
    assert initial["ranking"][0]["independent_discussions"] == 2
    assert initial["ranking"][0]["duplicate_votes_removed"] == 1
    assert acceptance_status(p, rounds_ok(), initial)["status"] == "完整通过"

    # Move the only support of the second discussion to a future comment and
    # rebind the review to the modified source.
    p["items"][2]["comments"][0]["created_at"] = "2027-01-10T00:00:00Z"
    p["items"][2]["comments"][0]["published_at"] = "2027-01-10T00:00:00Z"
    request = build_review_request(syn, p)
    candidate = request["claims"][0]["candidates"][2]
    assert candidate["problem"] == "quote_in_comment_outside_window"
    assert candidate["location"] == "comment:late"
    assert candidate["quote_hash"] and candidate["source_hash"]
    assert candidate["context_hash"] is None
    result = validate_synthesis(syn, p, make_review(syn, p))
    assert result["pending_review"] is False
    assert result["ranking"] == []
    clue = result["single_clues"][0]
    assert clue["claim_id"] == "c1" and clue["independent_discussions"] == 1
    assert clue["evidence_count"] == 1
    assert any(r["reason"] == "quote_in_comment_outside_window"
               for r in clue["rejected_evidence"])
    assert any(c["reason"] == "quote_in_comment_outside_window"
               for c in result["citation_issues"])
    assert result["verification"]["verdict_counts"]["direct_support"] == 1
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["comment_verified"] is False
    assert acceptance["status"] != "完整通过"


@pytest.mark.parametrize("created", [None, "not-a-timestamp"])
def test_comment_quote_with_missing_or_invalid_timestamp_does_not_vote(created):
    syn, p = _comment_window_fixture("2026-12-30T10:00:00Z")
    if created is None:
        p["items"][2]["comments"][0].pop("created_at", None)
    else:
        p["items"][2]["comments"][0]["created_at"] = created
    request = build_review_request(syn, p)
    candidate = request["claims"][0]["candidates"][2]
    assert candidate["problem"] == "quote_in_comment_missing_created_at"
    result = validate_synthesis(syn, p, make_review(syn, p))
    assert result["pending_review"] is False
    assert result["ranking"] == []
    clue = result["single_clues"][0]
    assert clue["independent_discussions"] == 1 and clue["evidence_count"] == 1
    assert any(r["reason"] == "quote_in_comment_missing_created_at"
               for r in clue["rejected_evidence"])
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["status"] != "完整通过"


def test_old_post_new_reply_rule_is_preserved():
    old = item("gh:a/b#9", "github", "Old", "old body text before window",
               created="2026-12-20T10:00:00Z", basis="new_reply",
               comments=[{"comment_id": "new", "author": "u", "created_at": "2026-12-30T10:00:00Z",
                          "content": "still broken in the in-window reply", "is_bot": False}],
               cited=[{"comment_id": "new", "url": "u", "created_at": "2026-12-30T10:00:00Z",
                       "author": "u"}])
    p = pack([old])
    good = {"pain_points": [{"claim_id": "c1", "name": "旧帖新回复", "blocked_at": "x",
        "impact": "y", "evidence": [{"evidence_id": "gh:a/b#9",
                                      "quote": "still broken in the in-window reply"}]}]}
    result = validate_synthesis(good, p, make_review(good, p))
    assert result["pending_review"] is False
    assert result["single_clues"][0]["evidence"][0]["location"] == "comment:new"
    bad = {"pain_points": [{"claim_id": "c1", "name": "旧帖新回复", "blocked_at": "x",
        "impact": "y", "evidence": [{"evidence_id": "gh:a/b#9", "quote": "old body text before window"}]}]}
    rejected = validate_synthesis(bad, p, make_review(bad, p))
    assert rejected["pending_review"] is True
    assert rejected["citation_issues"][0]["reason"] == "quote_not_in_in_window_reply"


# ------------------------------------------------------------------ one-screen summary

SUMMARY_HEADING = "## 一屏摘要"
DETAIL_HEADING = "## 一、本次样本中讨论最集中的工作流痛点"


def _summary_section(report):
    assert report.index(SUMMARY_HEADING) < report.index(DETAIL_HEADING)
    return report[report.index(SUMMARY_HEADING):report.index(DETAIL_HEADING)]


def _summary_fixture():
    items = [
        item("gh:a/b#1", "github", "Quota issue", "The quota ran out before the reset."),
        item("x:1", "x", "Quota thread", "I exhausted my allowance days before the reset."),
        item("rd:p1", "reddit", "Quota post", "I burned through 70% of my weekly allowance in four hours.",
             comments=[{"comment_id": "c1", "author": "u", "created_at": "2026-12-30T10:00:00Z",
                        "content": "Same here, out of usage until tomorrow.", "is_bot": False}]),
        item("rd:p2", "reddit", "Lonely clue", "Only one mention of diff noise."),
    ]
    p = pack(items)
    syn = {"pain_points": [
        {"claim_id": "c1", "name": "额度会在重置前提前耗尽", "blocked_at": "长会话", "impact": "工作中断",
         "summary": "多位用户报告额度提前耗尽。",
         "evidence": [{"evidence_id": it["evidence_id"], "quote": it["body"]} for it in items[:3]]},
        {"claim_id": "c2", "name": "单条线索：diff 噪声", "blocked_at": "改代码", "impact": "返工",
         "summary": "只有一条讨论。",
         "evidence": [{"evidence_id": "rd:p2", "quote": "Only one mention of diff noise."}]},
    ]}
    return syn, p


def test_report_opens_with_one_screen_summary_from_same_validation_as_ranking():
    syn, p = _summary_fixture()
    result = validate_synthesis(syn, p, make_review(syn, p))
    acceptance = acceptance_status(p, rounds_ok(), result)
    assert acceptance["status"] == "完整通过" and acceptance["gaps"] == []
    report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                           validation=result, acceptance=acceptance, synthesis=syn)
    summary = _summary_section(report)

    # 摘要位于报告最前，详细证据（引文原句、分项计数、证据索引）全部在其后。
    assert report.index(SUMMARY_HEADING) < report.index(DETAIL_HEADING) < report.index("### 1. 额度会在重置前提前耗尽")
    assert "The quota ran out before the reset." not in summary
    assert "The quota ran out before the reset." in report.split(DETAIL_HEADING, 1)[1]

    # 样本与限制。
    assert "2026-12-24T12:00:00Z 至 2026-12-31T12:00:00Z（UTC，7 天）" in summary
    assert "本次已深读且入窗 4 个独立讨论串（github 1，reddit 2，x 1）" in summary
    assert "只代表本次样本，不代表全网或总体热度" in summary
    assert "GitHub 仅统计公开 Issue" in summary and "X 只记录页面可见回复" in summary
    assert "Reddit 可见评论可能少于声明总数" in summary

    # 核心发现的排名、讨论数、平台与 ranking 结果逐条一致且同序。
    assert "**核心发现**（主排行 1 条" in summary
    positions = []
    for point in result["ranking"]:
        line = f"{point['rank']}. {point['name']}：{point['independent_discussions']} 个独立讨论串"
        assert line in summary
        assert f"（{'、'.join(point['platforms'])}）" in summary
        positions.append(summary.index(line))
    assert positions == sorted(positions)
    assert result["ranking"][0]["single_source"] is False and "单平台" not in summary

    # 原文入口：每条主排行最多两条可点原链，证据索引里的其余链接仍在详细部分。
    assert summary.count("原文入口") == len(result["ranking"])
    assert "[Quota issue](https://github.com/a/b/issues/1)" in summary
    assert "[Quota thread](https://example.org/x/x:1)" in summary
    assert "https://example.org/reddit/rd:p1" not in summary
    assert "https://example.org/reddit/rd:p1" in report.split(DETAIL_HEADING, 1)[1]

    # 单一线索、计数与验收状态。
    assert "单一线索 1 条" in summary and "待复核 0 条" in summary
    assert "**单一线索（未入主排行）**：单条线索：diff 噪声（1 个讨论串，reddit）" in summary
    assert "**验收状态**：完整通过" in summary
    assert "主要缺口" not in summary


def test_one_screen_summary_marks_single_platform_and_escapes_untrusted_fields():
    items = [
        item("gh:a/b#1", "github", "标题<script>alert(1)</script>", "direct quote one"),
        item("gh:a/b#2", "github", "另一个标题", "direct quote two"),
    ]
    items[0]["url"] = "javascript:alert(1)"
    p = pack(items)
    syn = {"pain_points": [{"claim_id": "c1",
        "name": "痛点 [click](javascript:alert(1)) <script>x</script>", "blocked_at": "步骤",
        "impact": "影响", "summary": "摘要",
        "evidence": [{"evidence_id": "gh:a/b#1", "quote": "direct quote one"},
                     {"evidence_id": "gh:a/b#2", "quote": "direct quote two"}]}]}
    result = validate_synthesis(syn, p, make_review(syn, p))
    acceptance = acceptance_status(p, rounds_ok(), result)
    report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                           validation=result, acceptance=acceptance, synthesis=syn)
    summary = _summary_section(report)

    assert result["ranking"][0]["single_source"] is True
    assert "2 个独立讨论串（github，单平台）" in summary
    assert "<script>" not in summary and "&lt;script&gt;" in summary
    assert "javascript:" not in summary and "](javascript" not in summary
    # 不安全的 URL 只保留转义后的标题文本，不生成链接。
    assert "原文入口：github · 标题&lt;script&gt;alert\\(1\\)&lt;/script&gt; · github · [另一个标题](https://github.com/a/b/issues/2)" in summary


def test_one_screen_summary_hides_ranking_when_pending_or_insufficient():
    syn, p = _summary_fixture()

    pending = validate_synthesis(syn, p)
    pending_acceptance = acceptance_status(p, rounds_ok(), pending)
    pending_report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                                   validation=pending, acceptance=pending_acceptance, synthesis=syn)
    pending_summary = _summary_section(pending_report)
    assert "**验收状态**：待复核" in pending_summary
    assert "复核尚未完成、缺失或存在冲突/过期，暂不排名" in pending_summary
    assert "待复核 2 条" in pending_summary
    assert "原文入口" not in pending_summary and "### 1." not in pending_summary
    assert "（共 2 项，详见第八节）" in pending_summary

    clue_only = {"pain_points": [syn["pain_points"][1]]}
    clue_result = validate_synthesis(clue_only, p, make_review(clue_only, p))
    clue_acceptance = acceptance_status(p, rounds_ok(), clue_result)
    assert clue_acceptance["status"] == "证据不足"
    clue_report = render_report(run_id="r", plan=p["plan"], evidence_pack=p, rounds=rounds_ok(),
                                validation=clue_result, acceptance=clue_acceptance, synthesis=clue_only)
    clue_summary = _summary_section(clue_report)
    assert "**验收状态**：证据不足" in clue_summary
    assert "没有达到入榜门槛（≥2 个独立讨论串、结论为直接证据）的主排行结论" in clue_summary
    assert "原文入口" not in clue_summary
    assert "单条线索：diff 噪声（1 个讨论串，reddit）" in clue_summary
    assert "主要缺口：没有通过复核且达到入榜门槛" in clue_summary
    assert "详见第八节" not in clue_summary


def test_review_request_v2_stores_each_source_once_and_validates_the_same():
    spacer = "p" * 400
    long_tail = "TAIL-" + ("x" * 4000)
    items = [
        item("gh:a/b#1", "github", "Quota", "first target quote. middle line. " + spacer + long_tail),
        item("x:1", "x", "Quota", "second target quote " + spacer + long_tail),
    ]
    p = pack(items)
    syn = {"pain_points": [
        {"claim_id": "c1", "name": "主张 A", "blocked_at": "步骤", "impact": "影响", "summary": "摘要",
         "evidence": [{"evidence_id": "gh:a/b#1", "quote": "first target quote"},
                      {"evidence_id": "x:1", "quote": "second target quote"}]},
        {"claim_id": "c2", "name": "主张 B", "blocked_at": "步骤", "impact": "影响", "summary": "摘要",
         "evidence": [{"evidence_id": "gh:a/b#1", "quote": "middle line"}]},
    ]}
    request = build_review_request(syn, p)
    assert request["schema"] == "air.research.claim_review_request.v2"
    assert set(request["sources"]) == {"gh:a/b#1", "x:1"}
    serialized = json.dumps(request, ensure_ascii=False)
    # Each source body is carried once no matter how many candidates cite it.
    assert serialized.count("TAIL-" + ("x" * 64)) == 2  # once per source, not once per candidate
    for claim in request["claims"]:
        for cand in claim["candidates"]:
            assert "source" not in cand and cand["source_ref"] == cand["evidence_id"]
            assert cand["context"] and len(cand["context"]) < 600
    # The same synthesis still validates identically under v2.
    result = validate_synthesis(syn, p, make_review(syn, p, verdicts={(1, "gh:a/b#1"): "counterexample"}))
    voting = {entry["claim_id"]: entry["independent_discussions"] for entry in result["ranking"]}
    assert voting == {"c1": 2, "c2": 0} or result["pending_review"] is False
    c2 = next(c for c in result["single_clues"] + result["insufficient_claims"] + result["ranking"]
              if c["claim_id"] == "c2")
    assert c2["independent_discussions"] == 0


def test_expand_evidence_returns_segment_or_radius_context():
    from air.research.review import expand_evidence

    body = "AAA start. target quote here. BBB end."
    p = pack([item("gh:a/b#1", "github", "T", body)])
    full = expand_evidence(p, "gh:a/b#1")
    assert full["source"]["body"] == body and full["matched"] is None
    hit = expand_evidence(p, "gh:a/b#1", quote="target quote")
    assert hit["matched"]["location"] == "body"
    assert "start." in hit["matched"]["excerpt"] and "BBB" in hit["matched"]["excerpt"]
    wide = expand_evidence(p, "gh:a/b#1", quote="target quote", radius=4)
    assert wide["matched"]["excerpt"] == "rt. target quote her"
    partial = expand_evidence(p, "gh:a/b#1", quote="target quote", radius=0)
    assert partial["matched"]["excerpt"] == "target quote"
    missing = expand_evidence(p, "gh:a/b#1", quote="not in the source")
    assert missing["matched"]["excerpt"] is None and missing["matched"]["reason"]
    assert expand_evidence(p, "nope") is None


def test_expand_evidence_returns_dict_comment_when_quote_in_comment():
    from air.research.review import expand_evidence

    p = pack([item("gh:a/b#1", "github", "T", "body text", comments=[
        {"comment_id": "c1", "author": "u", "created_at": NOW_END, "content": "a comment quote", "is_bot": False}])])
    hit = expand_evidence(p, "gh:a/b#1", quote="a comment quote")
    assert hit["matched"]["location"] == "comment:c1"
    assert hit["matched"]["excerpt"] == "a comment quote"
