"""Offline contract tests for multi-source merge/dedupe, explainable ranking, and auto-pick."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from air.models import Candidate
from air.pipeline import discover_and_autopick
from air.ranking import merge_and_dedupe, merge_and_rank, pick_and_fetch, score_candidate


def _cand(
    *,
    platform: str,
    title: str,
    url: str,
    source_channel: str,
    published_at: str | None = None,
    metrics: dict | None = None,
    author: str = "",
    fetchability: str = "ok",
    query: str = "AI agent",
) -> Candidate:
    return Candidate(
        platform=platform,
        title=title,
        url=url,
        canonical_url="",
        author=author,
        published_at=published_at,
        metrics=metrics,
        fetchability=fetchability,
        source_channel=source_channel,
        discovered_at="2026-12-23T00:00:00Z",
        query=query,
    )


def test_merge_and_dedupe_fuses_sources_keeps_longest_snippet_and_prefers_native():
    c1 = _cand(
        platform="zhihu",
        title="人工智能智能体架构实践",
        url="https://zhihu.com/question/1001?utm_source=keenable",
        source_channel="keenable_search",
        metrics={"index_only": True, "snippet": "短摘录"},
    )
    c2 = _cand(
        platform="zhihu",
        title="人工智能智能体架构实践",
        url="https://www.zhihu.com/question/1001",
        source_channel="zhihu_open_api",
        author="作者甲",
        published_at="2026-12-22T08:00:00Z",
        metrics={"summary": "这是一段来自知乎官方开放平台的更长详细摘要内容，包含完整观点与背景说明。", "vote_up_count": 320},
    )

    merged, dupes = merge_and_dedupe([c1, c2])
    assert len(merged) == 1
    assert len(dupes) == 1
    rep = merged[0]
    assert rep.source_channel == "zhihu_open_api"
    assert rep.metrics["sources"] == ["keenable_search", "zhihu_open_api"]
    assert rep.metrics["source_count"] == 2
    assert "更长详细摘要" in rep.metrics["snippet"]
    assert rep.metrics["vote_up_count"] == 320
    assert rep.author == "作者甲"
    assert rep.published_at == "2026-12-22T08:00:00Z"


def test_merge_and_rank_produces_explainable_scores_and_orders_higher_quality_first():
    now = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
    strong = _cand(
        platform="hackernews",
        title="Building reliable AI agent memory pipelines",
        url="https://news.ycombinator.com/item?id=101",
        source_channel="hn_algolia",
        published_at=(now - timedelta(days=1)).isoformat().replace("+00:00", "Z"),
        metrics={"snippet": "A" * 320, "points": 450},
    )
    weak = _cand(
        platform="x",
        title="Random unrelated note",
        url="https://x.com/user/status/202",
        source_channel="x_public_search",
        published_at=(now - timedelta(days=400)).isoformat().replace("+00:00", "Z"),
        metrics={"index_only": True},
    )

    bundle = merge_and_rank([weak, strong], "AI agent memory", now=now)
    ranked = bundle["candidates"]
    assert len(ranked) == 2
    assert ranked[0].url == strong.url
    assert ranked[0].score > ranked[1].score
    assert len(ranked[0].score_reasons) == 5
    joined = " | ".join(ranked[0].score_reasons)
    for dim in ("relevance:", "snippet:", "freshness:", "source:", "engagement:"):
        assert dim in joined


def test_pick_and_fetch_enforces_diversity_advances_on_failure_and_keeps_excerpt():
    now = datetime(2026, 12, 23, 0, 0, 0, tzinfo=timezone.utc)
    cands = [
        # Top-scored item fails fetch -> should preserve excerpt_only and advance
        _cand(
            platform="zhihu", title="AI agent failure item", url="https://www.zhihu.com/question/1",
            source_channel="zhihu_open_api", published_at=now.isoformat(),
            metrics={"snippet": "知乎摘录保留不丢弃" * 40, "vote_up_count": 9000},
        ),
        # Second item: Xiaohongshu excerpt_only -> preserved in excerpt_fallbacks, skipped for full fetch
        _cand(
            platform="xiaohongshu", title="AI agent 小红书笔记", url="https://www.xiaohongshu.com/explore/abc",
            source_channel="xhs_browser", published_at=now.isoformat(),
            metrics={"snippet": "小红书发现层摘录" * 40, "excerpt_only": True, "likes": 5000},
        ),
        # Two HN items (max_per_platform=1 should defer the second HN item until after other platforms)
        _cand(
            platform="hackernews", title="AI agent HN #1", url="https://news.ycombinator.com/item?id=1",
            source_channel="hn_algolia", published_at=now.isoformat(),
            metrics={"snippet": "HN1" * 60, "points": 300},
        ),
        _cand(
            platform="hackernews", title="AI agent HN #2", url="https://news.ycombinator.com/item?id=2",
            source_channel="hn_algolia", published_at=now.isoformat(),
            metrics={"snippet": "HN2" * 60, "points": 250},
        ),
        # Bluesky item
        _cand(
            platform="bluesky", title="AI agent Bluesky #1", url="https://bsky.app/profile/a/post/1",
            source_channel="bsky_search", published_at=now.isoformat(),
            metrics={"snippet": "BSKY" * 50, "likes": 80},
        ),
        # Reddit item
        _cand(
            platform="reddit", title="AI agent Reddit #1", url="https://www.reddit.com/r/AI/comments/1/x/",
            source_channel="reddit_arctic_shift", published_at=now.isoformat(),
            metrics={"snippet": "REDDIT" * 40, "likes": 50},
        ),
    ]
    ranked = merge_and_rank(cands, "AI agent", now=now)["candidates"]

    def fake_fetcher(cand: Candidate):
        if cand.platform == "zhihu":
            raise RuntimeError("UPSTREAM_BROKEN: simulated fetch error")
        return {
            "title": cand.title,
            "channel": f"{cand.platform}_fetch",
            "text": f"Full body text for {cand.url}",
            "complete": True,
            "fetched_at": "2026-12-23T01:00:00Z",
        }

    result = pick_and_fetch(
        ranked, top=3, strategy="diversity", max_per_platform=1, fetcher=fake_fetcher,
    )
    assert len(result["picked"]) == 3
    picked_platforms = [item["platform"] for item in result["picked"]]
    assert len(set(picked_platforms)) == 3  # diversity kept 3 distinct platforms
    assert all(item["excerpt_only"] is False for item in result["picked"])

    # Both failed Zhihu and Xiaohongshu excerpt-only items are preserved, not discarded.
    fb_platforms = {item["platform"] for item in result["excerpt_fallbacks"]}
    assert "zhihu" in fb_platforms
    assert "xiaohongshu" in fb_platforms
    assert all(item["excerpt_only"] is True for item in result["excerpt_fallbacks"])

    # Pure score strategy picks both HN items first (ignoring platform cap).
    score_res = pick_and_fetch(
        ranked, top=3, strategy="score", max_per_platform=1, fetcher=fake_fetcher,
    )
    assert [item["platform"] for item in score_res["picked"]].count("hackernews") == 2


def test_discover_and_autopick_writes_scores_reasons_and_distill_metadata(monkeypatch, tmp_path):
    from air import pipeline

    c1 = _cand(
        platform="hackernews",
        title="AI Agent Engineering Guide",
        url="https://news.ycombinator.com/item?id=501",
        source_channel="hn_algolia",
        published_at="2026-12-22T12:00:00Z",
        metrics={"snippet": "Deep dive into AI agent reliability and testing." * 5, "points": 200},
    )
    c1_dup = _cand(
        platform="hackernews",
        title="AI Agent Engineering Guide",
        url="https://news.ycombinator.com/item?id=501&utm_source=test",
        source_channel="keenable_search",
        metrics={"snippet": "Short"},
    )

    monkeypatch.setattr(
        pipeline,
        "discover_all_candidates",
        lambda **kwargs: {
            "candidates": [c1, c1_dup],
            "duplicates": [],
            "quality_dropped": {},
            "errors": [],
            "platforms": {"hackernews": {"discovered": 2, "kept": 2}},
            "counters": {"discover_actions": {"search_hackernews": 1}},
        },
    )
    monkeypatch.setattr(
        pipeline,
        "_distill_document",
        lambda text, **kwargs: ("# Distilled Body\n\nSummary text", {
            "distill_input_chars": len(text),
            "truncated_for_distill": False,
        }),
    )

    report = discover_and_autopick(
        query="AI Agent",
        sources=["hackernews"],
        top=1,
        output_dir=tmp_path / "run1",
        run_id="test-autopick-1",
        distill=True,
        distill_model="test/model",
        fetcher=lambda cand: {
            "title": cand.title,
            "channel": "hn_firebase_item",
            "text": "Complete HN article and comments body.",
            "complete": True,
            "fetched_at": "2026-12-23T01:00:00Z",
        },
    )

    assert report["merge_stats"]["raw_candidates"] == 2
    assert report["merge_stats"]["merged_candidates"] == 1
    assert report["merge_stats"]["duplicates_merged"] == 1
    assert len(report["auto_pick"]["picked"]) == 1
    assert report["auto_pick"]["picked"][0]["score"] > 0
    assert report["auto_pick"]["picked"][0]["score_reasons"]
    assert len(report["archived"]) == 1

    manifest = json.loads((tmp_path / "run1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["merge_stats"]["duplicates_merged"] == 1
    assert manifest["selected_candidates"][0]["score"] == report["auto_pick"]["picked"][0]["score"]
    assert manifest["selected_candidates"][0]["score_reasons"]

    archived_text = (tmp_path / "run1" / report["archived"][0]).read_text(encoding="utf-8")
    assert "pick_score" in archived_text
    assert "pick_reasons" in archived_text
